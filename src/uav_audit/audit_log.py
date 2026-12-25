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


def scrub_object(obj: Any) -> Any:
    """Recursively redact API keys and sensitive header/key fields from JSON-like objects."""
    if isinstance(obj, str):
        return scrub_secrets(obj)
    if isinstance(obj, dict):
        return {
            k: "[REDACTED_API_KEY]"
            if "api_key" in str(k).lower() or "x-gemini" in str(k).lower()
            else scrub_object(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [scrub_object(item) for item in obj]
    return obj


_scrub_obj = scrub_object


def append_audit_event(
    event: dict[str, Any],
    *,
    log_path: Path | None = None,
) -> Path:
    """Append a single scrubbed JSON line to logs/audit_log.jsonl under a process lock."""
    target = log_path if log_path is not None else DEFAULT_LOG_PATH
    payload = dict(event)
    payload.setdefault("timestamp_utc", datetime.now(UTC).isoformat())
    safe_payload = scrub_object(payload)
    line = json.dumps(safe_payload, ensure_ascii=False)

    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
    return target


def read_audit_events(*, log_path: Path | None = None) -> list[dict[str, Any]]:
    """Read all valid JSONL audit events from disk under the process lock."""
    target = log_path if log_path is not None else DEFAULT_LOG_PATH
    events: list[dict[str, Any]] = []
    with _LOCK:
        if not target.is_file():
            return events
        raw_lines = target.read_text(encoding="utf-8").splitlines()
    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def count_audit_events(*, log_path: Path | None = None) -> int:
    """Return the number of non-empty lines currently stored in the JSONL audit log."""
    target = log_path if log_path is not None else DEFAULT_LOG_PATH
    with _LOCK:
        if not target.is_file():
            return 0
        return sum(1 for line in target.read_text(encoding="utf-8").splitlines() if line.strip())

