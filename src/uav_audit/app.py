"""FastAPI application entrypoint for coding101-uav-audit (default port 8766)."""

from __future__ import annotations

import argparse
import logging
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from uav_audit import __version__
from uav_audit.audit_agent import run_red_team_audit
from uav_audit.audit_log import scrub_secrets
from uav_audit.engine import DEFAULT_BASELINE_PATH, evaluate_spec, load_baseline_spec
from uav_audit.isolation import assert_isolated_environment
from uav_audit.report import render_html_report
from uav_audit.schemas import ProposedPatch
from uav_audit.session import AuditSession

STATIC_DIR: Path = Path(__file__).resolve().parent / "static"


class _SecretScrubLogFilter(logging.Filter):
    """Scrub Google API keys from any log record (msg, args, exceptions) before emission."""

    @staticmethod
    def _scrub_arg(value: Any) -> Any:
        if isinstance(value, str):
            return scrub_secrets(value)
        if isinstance(value, BaseException):
            return scrub_secrets(str(value))
        return value

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_secrets(record.msg)
        elif isinstance(record.msg, BaseException):
            record.msg = scrub_secrets(str(record.msg))

        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(self._scrub_arg(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: self._scrub_arg(v) for k, v in record.args.items()}
            else:
                record.args = self._scrub_arg(record.args)

        if isinstance(record.exc_text, str):
            record.exc_text = scrub_secrets(record.exc_text)

        if record.exc_info and isinstance(record.exc_info, tuple) and len(record.exc_info) == 3:
            exc_type, exc_val, exc_tb = record.exc_info
            if exc_type is not None:
                formatted = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
                record.exc_text = scrub_secrets(formatted).rstrip("\n")
                record.exc_info = None

        return True


def _install_log_scrubbers() -> None:
    scrub_filter = _SecretScrubLogFilter()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, _SecretScrubLogFilter) for f in logger.filters):
            logger.addFilter(scrub_filter)


def _reject_key_query_params(request: Request) -> JSONResponse | None:
    """Reject any API key/token passed in URL query string to prevent access-log leaks."""
    for qk in request.query_params:
        lowered = qk.lower()
        if "key" in lowered or "token" in lowered:
            return JSONResponse(
                status_code=400,
                content={"detail": "API keys must only be passed via HTTP Header X-Gemini-Api-Key."},
            )
    return None


class AuditRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["live_gemini", "offline_replay"] = "live_gemini"


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str = Field(..., min_length=2, max_length=40)
    action: Literal["APPROVE", "REJECT"]
    engineer_reason: str = Field(..., min_length=5, max_length=400)
    proposed_patch: ProposedPatch | None = None

    @field_validator("engineer_reason")
    @classmethod
    def _validate_engineer_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("工程理由至少須填寫 5 個非空白字元（不得為空白）。")
        if len(cleaned) > 400:
            raise ValueError("工程理由長度不可超過 400 字元。")
        return cleaned

    @model_validator(mode="after")
    def _validate_patch_presence(self) -> DecisionRequest:
        if self.action == "APPROVE" and self.proposed_patch is None:
            raise ValueError("核准套用（APPROVE）必須提供 proposed_patch。")
        return self


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    assert_isolated_environment()
    _install_log_scrubbers()
    yield


def create_app(
    *,
    log_path: Path | None = None,
    baseline_path: Path | None = None,
) -> FastAPI:
    assert_isolated_environment()
    _install_log_scrubbers()

    session = AuditSession(baseline_path=baseline_path, log_path=log_path)

    app = FastAPI(
        title="coding101-uav-audit",
        version=__version__,
        lifespan=_lifespan,
    )
    app.state.session = session

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR), check_dir=False), name="static")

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

    @app.get("/", response_model=None)
    def index() -> Response:
        index_html = STATIC_DIR / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, media_type="text/html; charset=utf-8")
        return HTMLResponse(
            content=(
                "<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>"
                "<title>coding101-uav-audit</title></head>"
                "<body><h1>coding101-uav-audit 紅隊工程稽核台</h1>"
                "<p>前端頁面準備中（index.html 尚未就緒）。</p></body></html>"
            ),
            status_code=200,
            media_type="text/html; charset=utf-8",
        )

    @app.get("/api/health")
    def health() -> JSONResponse:
        assert_isolated_environment()
        target_baseline = baseline_path if baseline_path is not None else DEFAULT_BASELINE_PATH
        spec = load_baseline_spec(target_baseline)
        summary = evaluate_spec(spec, caliber="bom")
        payload: dict[str, Any] = {
            "status": "ok",
            "service": "coding101-uav-audit",
            "version": __version__,
            "port_default": 8766,
            "isolated": True,
            "baseline": target_baseline.name,
            "baseline_open_fails": len(summary["redlines"]["open_fails"]),
            "baseline_sf_spar": round(summary["kpis"]["sf_spar"], 4),
        }
        return JSONResponse(payload)

    @app.get("/api/state")
    def get_state() -> JSONResponse:
        assert_isolated_environment()
        return JSONResponse(session.get_state())

    @app.post("/api/audit")
    def run_audit(
        request: Request,
        body: AuditRunRequest,
        x_gemini_api_key: str | None = Header(default=None, alias="X-Gemini-Api-Key"),
    ) -> JSONResponse:
        assert_isolated_environment()
        rejected = _reject_key_query_params(request)
        if rejected is not None:
            return rejected

        spec = session.get_current_spec()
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

    @app.post("/api/decision")
    def submit_decision(
        request: Request,
        body: DecisionRequest,
    ) -> JSONResponse:
        assert_isolated_environment()
        rejected = _reject_key_query_params(request)
        if rejected is not None:
            return rejected

        try:
            outcome = session.record_decision(
                card_id=body.card_id,
                action=body.action,
                engineer_reason=body.engineer_reason,
                proposed_patch=body.proposed_patch,
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=422,
                content={
                    "detail": [
                        {
                            "loc": ["body", "proposed_patch"],
                            "msg": scrub_secrets(str(exc)),
                            "type": "value_error",
                        }
                    ]
                },
            )
        return JSONResponse(status_code=200, content=outcome)

    @app.post("/api/revert")
    def revert_state() -> JSONResponse:
        assert_isolated_environment()
        state = session.revert()
        return JSONResponse(status_code=200, content={"reverted": True, "state": state})

    @app.get("/api/report/html")
    def get_report_html() -> HTMLResponse:
        assert_isolated_environment()
        html_content = render_html_report(session.get_state())
        return HTMLResponse(
            content=html_content,
            status_code=200,
            media_type="text/html; charset=utf-8",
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
