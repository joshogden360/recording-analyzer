"""Local HTTP API for the UI. Standard library only; binds to 127.0.0.1 by default. See API.md.

Browsers may call it only from the origins in VA_CORS_ORIGINS (the local dev servers and the desktop app
by default):
the server reads local files and spends API credit, so other web pages must not be able to drive it.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from pydantic import ValidationError

from . import __version__, config
from .jobs import JobStore, Runner
from .models import DEFAULT_DEPTH, PRESETS, PRICES, price_for
from .plan import estimate
from .probe import ProbeError, guess_device, probe
from .schema import Result
from .settings import FOCUS, Settings, resolve

MAX_UPLOAD = 2 * 1024 ** 3      # the Gemini Files API limit
MAX_JSON = 1 << 20
# The UI's dev servers, and the Recording Analyzer desktop app once built: Tauri 2 serves its pages from
# http://tauri.localhost (https:// with useHttpsScheme) on Windows and tauri://localhost on macOS and Linux.
# In development (pnpm desktop) the app shows the dev server, so it arrives as localhost:3417 (3000 and 5173 are kept for other UIs).
DEFAULT_ORIGINS = ("http://localhost:3417,http://127.0.0.1:3417,http://localhost:3000,http://127.0.0.1:3000,"
                   "http://localhost:5173,http://127.0.0.1:5173,"
                   "http://tauri.localhost,https://tauri.localhost,tauri://localhost")
EVIDENCE_RE = re.compile(r"^[A-Za-z0-9_-]+\.jpg$")

ROUTES = [
    ("GET", r"/api/health", "h_health"),
    ("GET", r"/api/options", "h_options"),
    ("GET", r"/api/schema", "h_schema"),
    ("POST", r"/api/uploads", "h_upload"),
    ("POST", r"/api/probe", "h_probe"),
    ("POST", r"/api/estimate", "h_estimate"),
    ("GET", r"/api/jobs", "h_jobs"),
    ("POST", r"/api/jobs", "h_create_job"),
    ("GET", r"/api/jobs/(?P<job_id>[\w-]+)", "h_job"),
    ("GET", r"/api/jobs/(?P<job_id>[\w-]+)/result", "h_result"),
    ("GET", r"/api/jobs/(?P<job_id>[\w-]+)/report\.md", "h_report"),
    ("GET", r"/api/jobs/(?P<job_id>[\w-]+)/video", "h_video"),
    ("GET", r"/api/jobs/(?P<job_id>[\w-]+)/evidence/(?P<name>[^/]+)", "h_evidence"),
    ("POST", r"/api/jobs/(?P<job_id>[\w-]+)/cancel", "h_cancel"),
    ("POST", r"/api/jobs/(?P<job_id>[\w-]+)/retry", "h_retry"),
]


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def allowed_origins() -> list[str]:
    raw = os.environ.get("VA_CORS_ORIGINS", DEFAULT_ORIGINS)
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def origin_allowed(origin: str) -> bool:
    """Exact origins, or patterns with one * standing for a single DNS label (https://*.example.app)."""
    for pattern in allowed_origins():
        if "*" in pattern:
            regex = "^" + re.escape(pattern).replace(r"\*", "[a-z0-9-]+") + "$"
            if re.match(regex, origin):
                return True
        elif origin == pattern:
            return True
    return False


def options_payload() -> dict:
    return {
        "depths": [{"id": k, "label": p.label, "about": p.about, "model": p.model, "verify": p.verify}
                   for k, p in PRESETS.items()],
        "default_depth": DEFAULT_DEPTH,
        "devices": [{"id": "auto", "label": "Auto-detect"}, {"id": "mobile", "label": "Mobile"},
                    {"id": "tablet", "label": "Tablet"}, {"id": "desktop", "label": "Desktop"}],
        "focus": [{"id": k, "label": label, "about": about} for k, (label, about) in FOCUS.items()],
        "models": [{"id": m, "usd_per_m_in": price_for(m).inp, "usd_per_m_out": price_for(m).out}
                   for m in PRICES],
        "defaults": Settings().model_dump(),
        "limits": {"max_upload_bytes": MAX_UPLOAD, "context_max_chars": 4000, "fps_max": 10},
    }


def suggestions(info: dict) -> dict:
    """What the UI can show right after a video arrives: the device guess and each depth's cost."""
    out = {"device": guess_device(info["width"], info["height"]), "estimates": {}}
    for depth in PRESETS:
        out["estimates"][depth] = estimate(resolve(Settings(depth=depth), info), info["size_bytes"],
                                           has_audio=info["has_audio"])
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = f"video-analysis/{__version__}"
    protocol_version = "HTTP/1.1"
    store: JobStore
    runner: Runner

    # ---- plumbing -----------------------------------------------------------------------------

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_OPTIONS(self):
        self._body_read = False
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if not origin_allowed(origin):
            self._send_json(403, {"error": f"origin {origin or '(none)'} is not in VA_CORS_ORIGINS"})
            return
        self.send_response(204)
        self._cors(origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename, Range")
        self.send_header("Access-Control-Max-Age", "600")
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_request(self, code="-", size="-"):
        if self.command != "GET" or str(code) >= "400":
            super().log_request(code, size)

    def _caller(self) -> str:
        origin = self.headers.get("Origin")
        if origin:
            return origin.rstrip("/")
        referer = urlparse(self.headers.get("Referer") or "")
        return f"{referer.scheme}://{referer.netloc}" if referer.netloc else ""

    def _blocked(self) -> bool:
        caller = self._caller()
        if caller and (origin_allowed(caller) or caller == f"http://{self.headers.get('Host', '')}"):
            return False
        if self.headers.get("Origin"):
            return True
        return self.headers.get("Sec-Fetch-Site", "") in ("cross-site", "same-site")

    def _cors(self, origin: str | None = None) -> None:
        origin = origin or self._caller()
        if origin and origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Expose-Headers", "Content-Range, Accept-Ranges, Content-Length")

    def _dispatch(self, method: str) -> None:
        self._body_read = False
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if self._blocked():
                raise ApiError(403, "this origin is not allowed; add it to VA_CORS_ORIGINS")
            for m, pattern, name in ROUTES:
                match = re.fullmatch(pattern, path)
                if m == method and match:
                    getattr(self, name)(**match.groupdict())
                    return
            raise ApiError(404, "not found")
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except ValidationError as exc:
            self._send_json(422, {"error": "invalid settings",
                                  "details": json.loads(exc.json(include_url=False))})
        except (KeyError, FileNotFoundError) as exc:
            self._send_json(404, {"error": f"not found: {exc}"})
        except PermissionError as exc:
            self._send_json(403, {"error": str(exc)})
        except (ValueError, ProbeError) as exc:
            self._send_json(400, {"error": str(exc)})
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as exc:
            traceback.print_exc()
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _discard_body(self) -> None:
        """Read an unread request body. Closing a socket with unread input makes Windows send a reset,
        and the client then loses the error response."""
        if self._body_read:
            return
        self._body_read = True
        length = int(self.headers.get("Content-Length") or 0)
        if 0 < length <= (8 << 20):
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _send_json(self, status: int, data) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if status >= 400:
            self._discard_body()
            self.close_connection = True   # never let an unread body leak into the next request
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str) -> None:
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        wanted = self.headers.get("Range")
        if wanted:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", wanted.strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self._cors()
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(1 << 20, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _json(self) -> dict:
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise ApiError(415, "send JSON with Content-Type: application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_JSON:
            raise ApiError(413, "request body too large")
        self._body_read = True
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise ApiError(400, "the body is not valid JSON")
        if not isinstance(body, dict):
            raise ApiError(400, "the body must be a JSON object")
        return body

    def _job(self, job_id: str) -> dict:
        job = self.store.get(job_id)
        if job is None:
            raise ApiError(404, f"no job {job_id}")
        return job

    # ---- endpoints ----------------------------------------------------------------------------

    def h_health(self):
        self._send_json(200, {"ok": True, "version": __version__, "gemini_key": bool(config.api_key()),
                              "data_dir": str(self.store.root)})

    def h_options(self):
        self._send_json(200, options_payload())

    def h_schema(self):
        self._send_json(200, {"result": Result.model_json_schema(), "settings": Settings.model_json_schema()})

    def h_upload(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ApiError(411, "send the video as the request body, with a Content-Length")
        if length > MAX_UPLOAD:
            raise ApiError(413, "videos can be up to 2 GB")
        name = unquote(self.headers.get("X-Filename") or "video.mp4")
        self._body_read = True
        try:
            record, info = self.store.save_upload(self.rfile, length, name)
        except ProbeError as exc:
            raise ApiError(415, f"not a video ffmpeg can read: {exc}")
        self._send_json(201, {**record, "probe": info, "suggested": suggestions(info)})

    def h_probe(self):
        source = self.store.resolve_source(self._json().get("source") or {})
        info = probe(source["path"])
        self._send_json(200, {"source": source, "probe": info, "suggested": suggestions(info)})

    def h_estimate(self):
        body = self._json()
        source = self.store.resolve_source(body.get("source") or {})
        info = probe(source["path"])
        r = resolve(Settings(**(body.get("settings") or {})), info)
        self._send_json(200, estimate(r, info["size_bytes"], has_audio=info["has_audio"]))

    def h_jobs(self):
        self._send_json(200, {"jobs": self.store.list()})

    def h_create_job(self):
        body = self._json()
        source = self.store.resolve_source(body.get("source") or {})
        settings = Settings(**(body.get("settings") or {}))
        resolve(settings, probe(source["path"]))   # a bad range fails now, not in the background
        job = self.store.create(source, settings.model_dump(exclude_none=True))
        self.runner.submit(job["id"])
        self._send_json(202, job)

    def h_job(self, job_id):
        self._send_json(200, self._job(job_id))

    def h_result(self, job_id):
        self._job(job_id)
        path = self.store.job_dir(job_id) / "result.json"
        if not path.exists():
            raise ApiError(409, "the job has no result yet")
        self._send_file(path, "application/json; charset=utf-8")

    def h_report(self, job_id):
        self._job(job_id)
        path = self.store.job_dir(job_id) / "report.md"
        if not path.exists():
            raise ApiError(409, "the job has no report yet")
        self._send_file(path, "text/markdown; charset=utf-8")

    def h_video(self, job_id):
        path = Path(self._job(job_id)["source"]["path"])
        if not path.is_file():
            raise ApiError(410, "the source video is gone")
        self._send_file(path, mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    def h_evidence(self, job_id, name):
        self._job(job_id)
        if not EVIDENCE_RE.match(name):
            raise ApiError(404, "not found")
        path = self.store.job_dir(job_id) / "evidence" / name
        if not path.is_file():
            raise ApiError(404, "not found")
        self._send_file(path, "image/jpeg")

    def h_cancel(self, job_id):
        self._job(job_id)
        if not self.runner.cancel(job_id):
            raise ApiError(409, "the job is not running")
        self._send_json(202, self.store.get(job_id))

    def h_retry(self, job_id):
        self._job(job_id)
        job = self.runner.retry(job_id)
        if job is None:
            raise ApiError(409, "only failed, canceled or interrupted jobs can be retried")
        self._send_json(202, job)


def make_server(host: str = "127.0.0.1", port: int = 8765, store: JobStore | None = None,
                runner: Runner | None = None) -> ThreadingHTTPServer:
    store = store or JobStore()
    runner = runner or Runner(store)
    handler = type("BoundHandler", (Handler,), {"store": store, "runner": runner})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd
