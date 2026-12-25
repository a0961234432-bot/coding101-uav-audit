"""FastAPI application entrypoint for coding101-uav-audit (default port 8766)."""

from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from uav_audit import __version__
from uav_audit.engine import DEFAULT_BASELINE_PATH, evaluate_spec, load_baseline_spec
from uav_audit.isolation import assert_isolated_environment


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    assert_isolated_environment()
    yield


def create_app() -> FastAPI:
    assert_isolated_environment()
    app = FastAPI(
        title="coding101-uav-audit",
        version=__version__,
        lifespan=_lifespan,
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

    return app


app = create_app()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run coding101-uav-audit FastAPI server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8766, help="Bind port (default 8766)")
    args = parser.parse_args(argv)
    assert_isolated_environment()
    uvicorn.run("uav_audit.app:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
