"""Gemini calls: upload a video once, retry what is worth retrying, log every call's tokens and cost.

Anything with the same three methods (upload, video_part, generate) and a `calls` list can stand
in for GeminiLLM; the tests use a fake one.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .errors import Cancelled, LLMError
from .models import cost_usd

MEDIA_RESOLUTION = {"low": "MEDIA_RESOLUTION_LOW", "medium": "MEDIA_RESOLUTION_MEDIUM",
                    "high": "MEDIA_RESOLUTION_HIGH"}
MAX_ATTEMPTS = 5
MAX_OUTPUT_TOKENS = 65536


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_json(text: str | None):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def sha256_file(path: Path, block: int = 8 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(block):
            digest.update(chunk)
    return digest.hexdigest()


def _finish_reason(resp) -> str:
    try:
        reason = resp.candidates[0].finish_reason
    except (AttributeError, IndexError, TypeError):
        return ""
    return getattr(reason, "name", str(reason or ""))


def _sleep(seconds: float, cancel) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        time.sleep(min(1.0, deadline - time.time()))


class GeminiLLM:
    _upload_lock = threading.Lock()   # one upload at a time per process; the cache file is shared

    def __init__(self, api_key: str, calls_log: Path | None = None):
        if not api_key:
            raise LLMError("No Gemini API key. Set GEMINI_API_KEY or add it to ~/.env.local.")
        from google import genai
        from google.genai import types
        self.types = types
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=20 * 60 * 1000))
        self.calls_log = calls_log
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    # ---- files -----------------------------------------------------------------------------

    def upload(self, path: Path, mime_type: str, cancel=None) -> dict:
        """Upload (or reuse an upload of the same bytes) and wait until Gemini can read it."""
        digest = sha256_file(path)
        cache_path = config.DATA_DIR / "gemini_files.json"
        with GeminiLLM._upload_lock:
            cache = _read_json(cache_path)
            hit = cache.get(digest)
            if hit:
                try:
                    f = self.client.files.get(name=hit["name"])
                    if f.state.name == "ACTIVE":
                        return {"name": f.name, "uri": f.uri, "mime_type": f.mime_type, "reused": True,
                                "seconds": 0.0}
                except Exception:  # expired after 48 h, or deleted
                    pass
            t0 = time.time()
            f = self.client.files.upload(
                file=str(path), config=self.types.UploadFileConfig(mime_type=mime_type, display_name=path.name))
            while f.state.name == "PROCESSING":
                _sleep(3, cancel)
                f = self.client.files.get(name=f.name)
            if f.state.name != "ACTIVE":
                raise LLMError(f"Gemini could not process {path.name} (state {f.state.name})")
            seconds = round(time.time() - t0, 1)
            cache[digest] = {"name": f.name, "uri": f.uri, "mime_type": f.mime_type, "file": path.name,
                             "bytes": path.stat().st_size, "uploaded_at": _now(), "seconds": seconds}
            _write_json(cache_path, cache)
            return {"name": f.name, "uri": f.uri, "mime_type": f.mime_type, "reused": False, "seconds": seconds}

    def delete(self, file_ref: dict) -> None:
        try:
            self.client.files.delete(name=file_ref["name"])
        except Exception:
            pass
        with GeminiLLM._upload_lock:
            cache_path = config.DATA_DIR / "gemini_files.json"
            cache = {k: v for k, v in _read_json(cache_path).items() if v.get("name") != file_ref["name"]}
            _write_json(cache_path, cache)

    def video_part(self, file_ref: dict, start: float, end: float, fps: float):
        t = self.types
        return t.Part(
            file_data=t.FileData(file_uri=file_ref["uri"], mime_type=file_ref["mime_type"]),
            video_metadata=t.VideoMetadata(start_offset=f"{start:.0f}s", end_offset=f"{end:.0f}s", fps=fps),
        )

    def image_part(self, path: Path):
        return self.types.Part.from_bytes(data=Path(path).read_bytes(), mime_type="image/jpeg")

    # ---- generation ------------------------------------------------------------------------

    def generate(self, model: str, contents: list, *, schema: dict | None, label: str, stage: str,
                 max_output_tokens: int = 32768, media_resolution: str = "high",
                 thinking_level: str | None = None, cancel=None) -> tuple[dict, dict]:
        """One JSON reply. Retries rate limits, server errors and unparseable replies."""
        t = self.types
        options = {"response_mime_type": "application/json", "max_output_tokens": max_output_tokens,
                   "media_resolution": getattr(t.MediaResolution, MEDIA_RESOLUTION[media_resolution])}
        if schema is not None:
            options["response_json_schema"] = schema
        if thinking_level:
            options["thinking_config"] = t.ThinkingConfig(thinking_level=thinking_level.upper())
        last_error = ""
        thinks_little = (thinking_level or "").lower() in ("low", "minimal")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            t0 = time.time()
            try:
                resp = self.client.models.generate_content(
                    model=model, contents=contents, config=t.GenerateContentConfig(**options))
            except Exception as exc:
                code = getattr(exc, "code", None)
                last_error = f"{type(exc).__name__}: {str(exc)[:300]}"
                self._record(label, stage, model, time.time() - t0, None, attempt, error=last_error)
                if isinstance(code, int) and 400 <= code < 500 and code not in (408, 429):
                    raise LLMError(f"{label}: {last_error}") from exc   # a bad request stays bad
                _sleep(min(120, 15 * attempt), cancel)
                continue
            record = self._record(label, stage, model, time.time() - t0, resp, attempt)
            try:
                text = resp.text
            except Exception:  # no candidates: blocked or empty
                text = None
            try:
                return parse_json(text), record
            except (ValueError, TypeError) as exc:
                finish = record["finish"]
                last_error = f"unparseable reply (finish {finish or 'unknown'}): {str(exc)[:120]}"
                if finish == "MAX_TOKENS":
                    if options["max_output_tokens"] < MAX_OUTPUT_TOKENS:
                        options["max_output_tokens"] = min(MAX_OUTPUT_TOKENS, options["max_output_tokens"] * 2)
                    elif not thinks_little:
                        # At the ceiling already: thinking less leaves room for the answer.
                        options["thinking_config"] = t.ThinkingConfig(thinking_level="LOW")
                        thinks_little = True
                    else:
                        raise LLMError(f"{label}: the reply does not fit in {MAX_OUTPUT_TOKENS} output tokens")
        raise LLMError(f"{label}: gave up after {MAX_ATTEMPTS} attempts ({last_error})")

    def _record(self, label, stage, model, seconds, resp, attempt, error="") -> dict:
        usage = getattr(resp, "usage_metadata", None) if resp is not None else None
        tokens_in = (usage.prompt_token_count or 0) if usage else 0
        thinking = (usage.thoughts_token_count or 0) if usage else 0
        tokens_out = ((usage.candidates_token_count or 0) + thinking) if usage else 0
        by_modality = {}
        for detail in (getattr(usage, "prompt_tokens_details", None) or []) if usage else []:
            name = getattr(detail.modality, "name", str(detail.modality))
            by_modality[name] = by_modality.get(name, 0) + (detail.token_count or 0)
        cost = cost_usd(model, tokens_in, tokens_out) if usage else 0.0
        record = {"ts": _now(), "label": label, "stage": stage, "model": model, "attempt": attempt,
                  "seconds": round(seconds, 1), "tokens_in": tokens_in, "tokens_out": tokens_out,
                  "tokens_thinking": thinking, "tokens_by_modality": by_modality,
                  "cost_usd": round(cost, 5) if cost is not None else None,
                  "finish": _finish_reason(resp) if resp is not None else "", "error": error}
        with self._lock:
            self.calls.append(record)
            if self.calls_log is not None:
                self.calls_log.parent.mkdir(parents=True, exist_ok=True)
                with open(self.calls_log, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
