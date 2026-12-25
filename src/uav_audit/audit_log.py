"""Thread-safe append-only JSONL audit log with secret scrubbing."""

from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_LOG_PATH: Path = Path(__file__).resolve().parent.parent.parent / "logs" / "audit_log.jsonl"

_LOCK = threading.Lock()
_SECRET_PATTERN = re.compile(r"AIzaSy[0-9A-Za-z_-]{6,}")


def scrub_secrets(text: str) -> str:
    """Redact any Google API key pattern from arbitrary strings."""
    return _SECRET_PATTERN.sub("[REDACTED_API_KEY]", text)


def _scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub_secrets(obj)
    if isinstance(obj, dict):
        return {
            k: "[REDACTED_API_KEY]" if "api_key" in str(k).lower() or "x-gemini" in str(k).lower() else _scrub_obj(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_scrub_obj(item) for item in obj]
    return obj


def append_audit_event(
    event: dict[str, Any],
    *,
    log_path: Path | None = None,
) -> Path:
    """Append a single scrubbed JSON line to logs/audit_log.jsonl under a process lock."""
    target = log_path if log_path is not None else DEFAULT_LOG_PATH
    payload = dict(event)
    payload.setdefault("timestamp_utc", datetime.now(UTC).isoformat())
    safe_payload = _scrub_obj(payload)
    line = json.dumps(safe_payload, ensure_ascii=False)

    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
    return target
