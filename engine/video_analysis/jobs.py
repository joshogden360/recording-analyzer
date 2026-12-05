"""Jobs shared by the HTTP API and the CLI: one folder per job under DATA_DIR/jobs."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import config
from .errors import Cancelled
from .pipeline import analyze
from .probe import ProbeError, probe
from .settings import Settings

ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
ACTIVE = ("queued", "running")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def safe_name(name: str) -> str:
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip(" .")
    return (name or "video.mp4")[:120]


def allowed_roots() -> list[Path]:
    """Folders a job may read local files from (VA_ALLOWED_ROOTS, separated by os.pathsep). By default the
    home folder, and the folder where the Recording Analyzer desktop app and its MCP server (recan-mcp) save
    device recordings, which on macOS is outside home."""
    raw = os.environ.get("VA_ALLOWED_ROOTS")
    roots = ([Path(p) for p in raw.split(os.pathsep) if p.strip()] if raw
             else [Path.home(), Path(tempfile.gettempdir()) / "recording-analyzer"])
    return [r.resolve() for r in roots]


def summarize(result: dict) -> dict:
    return {"issues": len(result["issues"]), "dismissed": len(result["dismissed"]), "counts": result["counts"],
            "device": result["device"]["type"], "duration_s": result["video"]["duration_s"],
            "model": result["usage"]["model"], "cost_usd": result["usage"]["cost_usd"],
            "seconds": result["usage"]["seconds"], "warnings": len(result["warnings"])}


class JobStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or config.DATA_DIR)
        self.jobs_dir = self.root / "jobs"
        self.uploads_dir = self.root / "uploads"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        for path in sorted(self.jobs_dir.glob("*/job.json")):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if job.get("status") in ACTIVE:
                job.update(status="interrupted", finished_at=job.get("finished_at") or now_iso(),
                           message="Stopped when the server did. Retry to resume; finished steps are reused.")
            self._jobs[job["id"]] = job

    # ---- jobs ---------------------------------------------------------------------------------

    def job_dir(self, job_id: str) -> Path:
        if not ID_RE.match(job_id):
            raise KeyError(job_id)
        return self.jobs_dir / job_id

    def create(self, source: dict, settings: dict) -> dict:
        job_id = new_id()
        job = {"id": job_id, "status": "queued", "stage": "queued", "progress": 0.0,
               "message": "Waiting to start", "created_at": now_iso(), "started_at": None,
               "finished_at": None, "source": source, "settings": settings, "error": None, "summary": None}
        self.job_dir(job_id).mkdir(parents=True)
        with self._lock:
            self._jobs[job_id] = job
            self._save(job)
        return dict(job)

    def update(self, job_id: str, **fields) -> dict:
        with self._lock:
            job = self._jobs[job_id]
            job.update(fields)
            self._save(job)
            return dict(job)

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def list(self) -> list[dict]:
        with self._lock:
            return sorted((dict(j) for j in self._jobs.values()), key=lambda j: j["created_at"], reverse=True)

    def _save(self, job: dict) -> None:
        path = self.job_dir(job["id"]) / "job.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding="utf-8")
        for _ in range(20):  # Windows refuses to replace a file another thread has open
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.05)
        os.replace(tmp, path)

    # ---- sources ------------------------------------------------------------------------------

    def save_upload(self, stream, length: int, filename: str) -> tuple[dict, dict]:
        upload_id = new_id()
        folder = self.uploads_dir / upload_id
        folder.mkdir(parents=True)
        path = folder / safe_name(filename)
        remaining = length
        with open(path, "wb") as f:
            while remaining > 0:
                chunk = stream.read(min(1 << 20, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining:
            shutil.rmtree(folder, ignore_errors=True)
            raise ValueError("the upload ended early")
        try:
            info = probe(path)
        except ProbeError:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        record = {"upload_id": upload_id, "filename": path.name, "path": str(path), "size_bytes": length,
                  "created_at": now_iso()}
        (folder / "upload.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
        return record, info

    def resolve_source(self, source: dict, check_roots: bool = True) -> dict:
        """{"upload_id"} | {"path"} | {"job_id"} -> where the video is."""
        if source.get("upload_id"):
            upload_id = str(source["upload_id"])
            if not ID_RE.match(upload_id):
                raise KeyError(upload_id)
            record = json.loads((self.uploads_dir / upload_id / "upload.json").read_text(encoding="utf-8"))
            path, extra = Path(record["path"]), {"upload_id": upload_id}
        elif source.get("job_id"):
            job = self.get(str(source["job_id"]))
            if job is None:
                raise KeyError(source["job_id"])
            path, extra = Path(job["source"]["path"]), {"from_job": job["id"]}
        elif source.get("path"):
            path, extra = Path(str(source["path"])).expanduser().resolve(), {}
            if check_roots and not any(path.is_relative_to(root) for root in allowed_roots()):
                raise PermissionError(f"{path} is outside the folders this server may read (VA_ALLOWED_ROOTS)")
        else:
            raise ValueError("source needs upload_id, path or job_id")
        if not path.is_file():
            raise FileNotFoundError(str(path))
        kind = "upload" if "upload_id" in extra else "job" if "from_job" in extra else "path"
        return {"kind": kind, "path": str(path), "name": path.name, **extra}


class Runner:
    """Runs jobs on a small thread pool; each job can be canceled between steps."""

    def __init__(self, store: JobStore, max_parallel: int = 2, llm_factory: Callable | None = None):
        self.store = store
        self.pool = ThreadPoolExecutor(max_workers=max_parallel, thread_name_prefix="va-job")
        self.cancels: dict[str, threading.Event] = {}
        self.llm_factory = llm_factory   # tests pass a fake model here

    def submit(self, job_id: str) -> None:
        event = threading.Event()
        self.cancels[job_id] = event
        self.pool.submit(self.run, job_id, event)

    def cancel(self, job_id: str) -> bool:
        job = self.store.get(job_id)
        if job is None or job["status"] not in ACTIVE:
            return False
        if job_id in self.cancels:
            self.cancels[job_id].set()
        if job["status"] == "queued":
            self.store.update(job_id, status="canceled", finished_at=now_iso(), message="Canceled")
        else:
            self.store.update(job_id, message="Canceling after the current step")
        return True

    def retry(self, job_id: str) -> dict | None:
        job = self.store.get(job_id)
        if job is None or job["status"] in ACTIVE or job["status"] == "done":
            return None
        job = self.store.update(job_id, status="queued", stage="queued", progress=0.0, error=None,
                                finished_at=None, message="Waiting to start (finished steps are reused)")
        self.submit(job_id)
        return job

    def run(self, job_id: str, cancel: threading.Event | None = None,
            echo: Callable[[str, float, str], None] | None = None) -> dict:
        cancel = cancel or threading.Event()
        job = self.store.get(job_id)
        if job["status"] == "canceled" or cancel.is_set():
            return job
        self.store.update(job_id, status="running", started_at=now_iso(), stage="probe", message="Starting")
        out = self.store.job_dir(job_id)

        def progress(stage: str, pct: float, message: str) -> None:
            self.store.update(job_id, stage=stage, progress=pct, message=message)
            if echo:
                echo(stage, pct, message)

        try:
            llm = self.llm_factory(out) if self.llm_factory else None
            result = analyze(job["source"]["path"], Settings(**job["settings"]), out, llm=llm,
                             on_progress=progress, cancel=cancel, job_id=job_id)
        except Cancelled:
            return self.store.update(job_id, status="canceled", finished_at=now_iso(), message="Canceled")
        except Exception as exc:
            (out / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            return self.store.update(job_id, status="failed", finished_at=now_iso(), message="Failed",
                                     error=f"{type(exc).__name__}: {exc}")
        finally:
            self.cancels.pop(job_id, None)
        n = len(result["issues"])
        return self.store.update(job_id, status="done", stage="done", progress=1.0, finished_at=now_iso(),
                                 message=f"Found {n} issue{'s' if n != 1 else ''}", summary=summarize(result))
