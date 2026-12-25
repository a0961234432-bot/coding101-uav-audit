"""Slice 0 Gate tests: T-01 baseline physics, VORTRA_DATA_DIR isolation, and :8766 /api/health."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from uav_audit.app import create_app
from uav_audit.engine import evaluate_spec, load_baseline_spec
from uav_audit.isolation import IsolationViolationError, assert_isolated_environment


def test_t01_isolation_blocks_vortra_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VORTRA_DATA_DIR", "/tmp/forbidden_external_data")
    with pytest.raises(IsolationViolationError):
        assert_isolated_environment()
    with pytest.raises(IsolationViolationError):
        load_baseline_spec()


def test_t01_baseline_triggers_expected_redlines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    spec = load_baseline_spec()
    result = evaluate_spec(spec, caliber="bom")

    assert result["caliber"] == "bom"
    assert result["kpis"]["sf_spar"] < 2.0
    open_fails = result["redlines"]["open_fails"]
    assert 2 <= len(open_fails) <= 3, f"Expected 2-3 open fails, got {len(open_fails)}: {open_fails}"
    assert result["redlines"]["hard_passed"] is False


def test_slice0_health_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    client = TestClient(create_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "coding101-uav-audit"
    assert data["port_default"] == 8766
    assert data["isolated"] is True
    assert data["baseline_sf_spar"] < 2.0
    assert 2 <= data["baseline_open_fails"] <= 3
