"""Environment isolation guards to prevent external proprietary data leakage."""

from __future__ import annotations

import os


class IsolationViolationError(RuntimeError):
    """Raised when forbidden external data environment variables are set."""


def assert_isolated_environment() -> None:
    """Fail-closed if VORTRA_DATA_DIR is set in the process environment."""
    raw = os.environ.get("VORTRA_DATA_DIR")
    if raw is not None and raw.strip() != "":
        raise IsolationViolationError(
            "VORTRA_DATA_DIR must be unset/empty for coding101-uav-audit to guarantee IP isolation."
        )
