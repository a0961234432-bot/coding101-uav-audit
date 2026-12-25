"""FastAPI application entrypoint for coding101-uav-audit (default port 8766)."""

from __future__ import annotations

import argparse
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from uav_audit import __version__
from uav_audit.audit_agent import run_red_team_audit
from uav_audit.audit_log import scrub_secrets
from uav_audit.engine import DEFAULT_BASELINE_PATH, evaluate_spec, load_baseline_spec
from uav_audit.isolation import assert_isolated_environment


class _SecretScrubLogFilter(logging.Filter):
    """Scrub Google API keys from any log record before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    scrub_secrets(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: scrub_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def _install_log_scrubbers() -> None:
    scrub_filter = _SecretScrubLogFilter()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, _SecretScrubLogFilter) for f in logger.filters):
            logger.addFilter(scrub_filter)


class AuditRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["live_gemini", "offline_replay"] = "live_gemini"


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    assert_isolated_environment()
    _install_log_scrubbers()
    yield


def create_app(*, log_path: Path | None = None) -> FastAPI:
    assert_isolated_environment()
    _install_log_scrubbers()

    app = FastAPI(
        title="coding101-uav-audit",
        version=__version__,
        lifespan=_lifespan,
    )

    @app.exception_handler(RequestValidationError)
    async def _validation_exception_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        # Never echo raw `input` values (prevents accidental API key leakage on 422).
        safe_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": scrub_secrets(str(err.get("msg", "validation error"))),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": safe_errors})

    @app.exception_handler(Exception)
    async def _generic_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error (sanitized)."},
        )

    @app.get("/api/health")
    def health() -> JSONResponse:
        assert_isolated_environment()
        spec = load_baseline_spec()
        summary = evaluate_spec(spec, caliber="bom")
        payload: dict[str, Any] = {
            "status": "ok",
            "service": "coding101-uav-audit",
            "version": __version__,
            "port_default": 8766,
            "isolated": True,
            "baseline": DEFAULT_BASELINE_PATH.name,
            "baseline_open_fails": len(summary["redlines"]["open_fails"]),
            "baseline_sf_spar": round(summary["kpis"]["sf_spar"], 4),
        }
        return JSONResponse(payload)

    @app.post("/api/audit")
    def run_audit(
        request: Request,
        body: AuditRunRequest,
        x_gemini_api_key: str | None = Header(default=None, alias="X-Gemini-Api-Key"),
    ) -> JSONResponse:
        assert_isolated_environment()
        # Reject any API key passed in URL query string to prevent uvicorn access log leaks.
        for qk in request.query_params:
            if "key" in qk.lower() or "token" in qk.lower():
                return JSONResponse(
                    status_code=400,
                    content={"detail": "API keys must only be passed via HTTP Header X-Gemini-Api-Key."},
                )

        spec = load_baseline_spec()
        result = run_red_team_audit(
            spec,
            requested_mode=body.mode,
            api_key=x_gemini_api_key,
            log_path=log_path,
        )
        return JSONResponse(
            {
                "report": result.report.model_dump(mode="json"),
                "elapsed_ms": round(result.elapsed_ms, 2),
                "fallback_reason": result.fallback_reason,
                "validation_error": result.validation_error,
                "attempts": result.attempts,
            }
        )

    return app


app = create_app()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run coding101-uav-audit FastAPI server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8766, help="Bind port (default 8766)")
    args = parser.parse_args(argv)
    assert_isolated_environment()
    _install_log_scrubbers()
    uvicorn.run("uav_audit.app:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
