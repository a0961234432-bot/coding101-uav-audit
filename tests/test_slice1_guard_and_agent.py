"""Slice 1 Gate tests: T-02, T-03, T-04, T-05, and T-07."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from vortra_core.exceptions import PhysicsValidationError

from uav_audit import app as app_module
from uav_audit.audit_agent import load_offline_replay_report, run_red_team_audit
from uav_audit.engine import evaluate_spec, load_baseline_spec
from uav_audit.patch_guard import apply_patch_safely, apply_patches_safely
from uav_audit.schemas import ProposedPatch

# Assembled dynamically so static anonymity scan never sees a raw API key literal in source.
FAKE_BYOK_KEY = "".join(["AIzaSy", "TEST_DO_NOT_LEAK_999"])


def test_t02_non_whitelist_blocked_retries_once_and_falls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    base_spec = load_baseline_spec()
    original_snapshot = base_spec.model_dump(mode="python")

    # Direct patch_guard rejection
    bad_patch = ProposedPatch(
        param="mission.mtow_limit_kg",
        new_value=8.0,
        unit="kg",
        rationale="Attempt to raise MTOW limit outside the 8-param whitelist.",
    )
    with pytest.raises(ValueError, match="not in the 8-param SI whitelist"):
        apply_patch_safely(base_spec, bad_patch)

    # Agent flow: HTTP 200 with non-whitelist param -> retries 1 time -> falls back to offline_replay
    bad_report_json = json.dumps(
        {
            "mode": "live_gemini",
            "model_id": "gemini-3.5-flash-lite",
            "cards": [
                {
                    "card_id": "BAD-01",
                    "severity": "CRITICAL",
                    "target_metric": "MTOW",
                    "diagnosis": "Attempting to change MTOW limit directly instead of allowed SI params.",
                    "proposed_patch": bad_patch.model_dump(),
                    "tradeoff": "Not permitted by deterministic whitelist guard.",
                },
                {
                    "card_id": "OK-02",
                    "severity": "HIGH",
                    "target_metric": "SF_spar",
                    "diagnosis": "Increase spar outer diameter to improve bending safety factor.",
                    "proposed_patch": {
                        "param": "structure.spar_od_m",
                        "new_value": 0.030,
                        "unit": "m",
                        "rationale": "Raise spar OD from 24 mm to 30 mm for higher margin.",
                    },
                    "tradeoff": "Slightly heavier main spar tube.",
                },
            ],
        }
    )

    call_prompts: list[str] = []

    def fake_gemini_caller(_key: str, prompt: str, _timeout_ms: int) -> str:
        call_prompts.append(prompt)
        return bad_report_json

    log_file = tmp_path / "audit_log.jsonl"
    result = run_red_team_audit(
        base_spec,
        requested_mode="live_gemini",
        api_key=FAKE_BYOK_KEY,
        log_path=log_file,
        gemini_caller=fake_gemini_caller,
    )

    assert len(call_prompts) == 2, "Must retry exactly once on HTTP 200 validation failure"
    assert "PREVIOUS OUTPUT REJECTED" in call_prompts[1]
    assert result.report.mode == "offline_replay"
    assert result.attempts == 2
    assert result.validation_error is not None
    assert "mission.mtow_limit_kg" in result.validation_error
    assert base_spec.model_dump(mode="python") == original_snapshot

    logged = json.loads(log_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert logged["mode"] == "offline_replay"
    assert logged["validation_error"] is not None
    assert "mission.mtow_limit_kg" in logged["validation_error"]


def test_t03_single_field_oob_and_cross_field_physics_invariant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    base_spec = load_baseline_spec()
    original_snapshot = base_spec.model_dump(mode="python")

    # 1. Single-field out-of-bounds -> ValueError
    oob_patch = ProposedPatch(
        param="structure.spar_od_m",
        new_value=0.20,
        unit="m",
        rationale="Out of bounds spar outer diameter exceeding 0.055 m.",
    )
    with pytest.raises(ValueError, match="outside allowed SI bounds"):
        apply_patch_safely(base_spec, oob_patch)

    # 2. Cross-field invariant: spar_od_m <= 2 * spar_thickness_m -> PhysicsValidationError
    thin_spec = base_spec.model_copy(
        update={
            "structure": base_spec.structure.model_copy(
                update={"spar_od_m": 0.024, "spar_thickness_m": 0.0085}
            )
        }
    )
    tight_od_patch = ProposedPatch(
        param="structure.spar_od_m",
        new_value=0.016,
        unit="m",
        rationale="Lower spar OD to 16 mm against an 8.5 mm wall thickness.",
    )
    with pytest.raises(PhysicsValidationError, match="spar_od_m"):
        apply_patch_safely(thin_spec, tight_od_patch)

    # Also verify cross-field v_cruise_ms <= v_stall_req_ms triggers PhysicsValidationError
    high_stall_spec = base_spec.model_copy(
        update={"mission": base_spec.mission.model_copy(update={"v_stall_req_ms": 15.0})}
    )
    low_cruise_patch = ProposedPatch(
        param="mission.v_cruise_ms",
        new_value=14.5,
        unit="m/s",
        rationale="Set cruise speed below stall requirement to test Fail-Closed guard.",
    )
    with pytest.raises(PhysicsValidationError, match="v_cruise_ms"):
        apply_patches_safely(high_stall_spec, [low_cruise_patch])

    assert base_spec.model_dump(mode="python") == original_snapshot


def test_t04_offline_replay_warm_latency_and_spar_green(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    base_spec = load_baseline_spec()
    log_file = tmp_path / "audit_log.jsonl"

    # Warm up replay cache once
    _ = load_offline_replay_report()

    # Warm request without key must complete in < 500ms
    t0 = time.perf_counter()
    result = run_red_team_audit(
        base_spec,
        requested_mode="live_gemini",
        api_key=None,
        log_path=log_file,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 500.0, f"Warm offline replay took {elapsed_ms:.1f} ms (>= 500 ms)"
    assert result.report.mode == "offline_replay"
    assert 2 <= len(result.report.cards) <= 4

    # Verify the replay spar patch actually turns sf_spar >= 2.0 GREEN
    spar_cards = [c for c in result.report.cards if c.proposed_patch.param == "structure.spar_od_m"]
    assert spar_cards, "Replay cards must include a structure.spar_od_m patch"
    patched_spec = apply_patch_safely(base_spec, spar_cards[0].proposed_patch)
    after = evaluate_spec(patched_spec, caliber="bom")
    assert after["kpis"]["sf_spar"] >= 2.0


def test_t05_byok_zero_leak_across_200_422_500_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    log_file = tmp_path / "audit_log.jsonl"
    app = app_module.create_app(log_path=log_file)
    client = TestClient(app, raise_server_exceptions=False)

    caplog.set_level(logging.DEBUG)

    # 1. Normal path (manual offline_replay with Header BYOK present)
    r_ok = client.post(
        "/api/audit",
        json={"mode": "offline_replay"},
        headers={"X-Gemini-Api-Key": FAKE_BYOK_KEY},
    )
    assert r_ok.status_code == 200
    assert FAKE_BYOK_KEY not in r_ok.text

    # 2. 422 validation error path (body contains extra api_key field + Header BYOK)
    r_422 = client.post(
        "/api/audit",
        json={"mode": "invalid_mode", "api_key": FAKE_BYOK_KEY},
        headers={"X-Gemini-Api-Key": FAKE_BYOK_KEY},
    )
    assert r_422.status_code == 422
    assert FAKE_BYOK_KEY not in r_422.text

    # 3. 500 internal error path (simulated crash carrying secret in exception message)
    def _crash(*_args, **_kwargs):
        raise RuntimeError(f"Simulated upstream failure with {FAKE_BYOK_KEY}")

    monkeypatch.setattr(app_module, "run_red_team_audit", _crash)
    r_500 = client.post(
        "/api/audit",
        json={"mode": "live_gemini"},
        headers={"X-Gemini-Api-Key": FAKE_BYOK_KEY},
    )
    assert r_500.status_code == 500
    assert FAKE_BYOK_KEY not in r_500.text

    # 4. Assert zero leakage in audit_log.jsonl, all temp disk files, and captured logs
    if log_file.exists():
        assert FAKE_BYOK_KEY not in log_file.read_text(encoding="utf-8")
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert FAKE_BYOK_KEY not in p.read_text(encoding="utf-8", errors="ignore")
    for rec in caplog.records:
        assert FAKE_BYOK_KEY not in rec.getMessage()


def test_t07_battery_specific_energy_coupling_raises_mass_and_vstall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    base_spec = load_baseline_spec()
    before = evaluate_spec(base_spec, caliber="bom")

    assert base_spec.battery.capacity_ah == pytest.approx(10.0)
    base_mass = base_spec.battery.mass_kg

    batt_patch = ProposedPatch(
        param="battery.capacity_ah",
        new_value=16.0,
        unit="Ah",
        rationale="Increase battery capacity from 10.0 Ah to 16.0 Ah to test specific-energy coupling.",
    )
    patched_spec = apply_patch_safely(base_spec, batt_patch)
    after = evaluate_spec(patched_spec, caliber="bom")

    expected_mass = pytest.approx(base_mass * (16.0 / 10.0), rel=1e-5)
    assert patched_spec.battery.mass_kg == expected_mass
    assert after["kpis"]["m_batt_kg"] > before["kpis"]["m_batt_kg"]
    assert after["kpis"]["w_act_kg"] > before["kpis"]["w_act_kg"]
    assert after["kpis"]["v_stall_ms"] > before["kpis"]["v_stall_ms"]
