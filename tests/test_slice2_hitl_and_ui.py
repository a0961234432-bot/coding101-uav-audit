"""Slice 2 Gate tests: T-06 (HITL, Delta, INFEASIBLE, Revert), HTML report, concurrency, UI hygiene, and Slice 1 edge gaps."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from vortra_core.exceptions import PhysicsValidationError

from uav_audit.app import _SecretScrubLogFilter, create_app
from uav_audit.audit_agent import run_red_team_audit
from uav_audit.audit_log import append_audit_event, count_audit_events, read_audit_events
from uav_audit.engine import DEFAULT_BASELINE_PATH, load_baseline_spec
from uav_audit.patch_guard import apply_patch_safely
from uav_audit.report import ANALYTICAL_MODEL_DISCLAIMER
from uav_audit.schemas import ProposedPatch

# Assembled dynamically so static anonymity scan never sees a raw API key literal in source.
FAKE_BYOK_KEY = "".join(["AIzaSy", "SLICE2_DO_NOT_LEAK_777"])
STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "uav_audit" / "static"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _valid_spar_patch() -> dict[str, object]:
    return {
        "param": "structure.spar_od_m",
        "new_value": 0.030,
        "unit": "m",
        "rationale": "Raise main spar outer diameter from 24 mm to 30 mm so SF_spar >= 2.0.",
    }


def _valid_live_report_json() -> str:
    return json.dumps(
        {
            "mode": "live_gemini",
            "model_id": "gemini-3.5-flash-lite",
            "cards": [
                {
                    "card_id": "LIVE-SPAR-01",
                    "severity": "CRITICAL",
                    "target_metric": "SF_spar",
                    "diagnosis": "Baseline spar safety factor is below 2.0 under ultimate limit load.",
                    "proposed_patch": _valid_spar_patch(),
                    "tradeoff": "Slight spar mass increase; check wingbox internal clearance.",
                },
                {
                    "card_id": "LIVE-STAB-02",
                    "severity": "HIGH",
                    "target_metric": "SM_C1 / SM_C3",
                    "diagnosis": "Static margin exceeds upper guideline for both loaded and empty CG.",
                    "proposed_patch": {
                        "param": "tail.volume_h",
                        "new_value": 0.36,
                        "unit": "-",
                        "rationale": "Lower horizontal tail volume ratio from 0.50 to 0.36 to bring SM into range.",
                    },
                    "tradeoff": "Slightly lower pitch damping during slow approach.",
                },
            ],
        }
    )


def test_t06a_blank_or_short_reason_returns_422_and_logs_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    log_file = tmp_path / "audit_log.jsonl"
    client = TestClient(create_app(log_path=log_file))

    invalid_reasons = ["", "   ", "     ", "\t\n  ", "1234", "  ab  "]
    for bad_reason in invalid_reasons:
        resp_reject = client.post(
            "/api/decision",
            json={
                "card_id": "RT-SPAR-01",
                "action": "REJECT",
                "engineer_reason": bad_reason,
                "proposed_patch": None,
            },
        )
        assert resp_reject.status_code == 422, f"Expected 422 for REJECT reason={bad_reason!r}"

        resp_approve = client.post(
            "/api/decision",
            json={
                "card_id": "RT-SPAR-01",
                "action": "APPROVE",
                "engineer_reason": bad_reason,
                "proposed_patch": _valid_spar_patch(),
            },
        )
        assert resp_approve.status_code == 422, f"Expected 422 for APPROVE reason={bad_reason!r}"

    # Non-whitelisted and out-of-bounds patches must also return 422 and log +0
    resp_non_wl = client.post(
        "/api/decision",
        json={
            "card_id": "RT-BAD-01",
            "action": "APPROVE",
            "engineer_reason": "嘗試套用非白名單參數以測試防禦機制",
            "proposed_patch": {
                "param": "mission.mtow_limit_kg",
                "new_value": 9.0,
                "unit": "kg",
                "rationale": "Attempt to modify disallowed MTOW limit directly.",
            },
        },
    )
    assert resp_non_wl.status_code == 422

    resp_oob = client.post(
        "/api/decision",
        json={
            "card_id": "RT-BAD-02",
            "action": "APPROVE",
            "engineer_reason": "嘗試套用越界主樑外徑數值以測試邊界檢查",
            "proposed_patch": {
                "param": "structure.spar_od_m",
                "new_value": 0.120,
                "unit": "m",
                "rationale": "Out of bounds spar OD exceeding 0.055 m ceiling.",
            },
        },
    )
    assert resp_oob.status_code == 422

    resp_missing_patch = client.post(
        "/api/decision",
        json={
            "card_id": "RT-BAD-03",
            "action": "APPROVE",
            "engineer_reason": "核准動作但刻意漏傳修補參數內容",
            "proposed_patch": None,
        },
    )
    assert resp_missing_patch.status_code == 422

    assert count_audit_events(log_path=log_file) == 0
    assert not log_file.exists()

    # Valid REJECT with >= 5 non-whitespace chars -> HTTP 200, state unmodified, log +1
    resp_ok_reject = client.post(
        "/api/decision",
        json={
            "card_id": "RT-BATT-03",
            "action": "REJECT",
            "engineer_reason": "現行續航已達 43 分鐘，暫不增加電池重量與失速速度。",
            "proposed_patch": None,
        },
    )
    assert resp_ok_reject.status_code == 200
    body = resp_ok_reject.json()
    assert body["decision"]["action"] == "REJECT"
    assert body["decision"]["applied_patch"] is None
    assert body["decision"]["metrics_after"] is None
    assert body["delta"] is None
    assert body["infeasible"] is False
    assert body["state"]["is_modified"] is False
    assert count_audit_events(log_path=log_file) == 1


def test_t06b_approve_spar_patch_resolves_redline_keeps_yaml_untouched_and_reverts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    baseline_hash_before = _file_sha256(DEFAULT_BASELINE_PATH)
    baseline_bytes_before = DEFAULT_BASELINE_PATH.read_bytes()

    log_file = tmp_path / "audit_log.jsonl"
    client = TestClient(create_app(log_path=log_file))

    init_state = client.get("/api/state").json()
    assert init_state["is_modified"] is False
    assert init_state["delta"] is None
    assert init_state["baseline"]["kpis"]["sf_spar"] < 2.0
    assert any(item.startswith("SF_spar=") for item in init_state["baseline"]["redlines"]["open_fails"])

    # Approve RT-SPAR-01 (structure.spar_od_m = 0.030)
    reason = "確認翼盒厚度空間可容納 30 mm 碳纖主樑，核准提升安全係數至 >= 2.0。"
    resp = client.post(
        "/api/decision",
        json={
            "card_id": "RT-SPAR-01",
            "action": "APPROVE",
            "engineer_reason": reason,
            "proposed_patch": _valid_spar_patch(),
        },
    )
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["infeasible"] is False
    assert payload["decision"]["action"] == "APPROVE"
    assert payload["decision"]["engineer_reason"] == reason
    assert payload["state"]["is_modified"] is True
    assert payload["state"]["current"]["kpis"]["sf_spar"] >= 2.0
    assert payload["state"]["baseline"]["kpis"]["sf_spar"] < 2.0

    delta = payload["delta"]
    assert delta["infeasible"] is False
    assert any(item.startswith("SF_spar=") for item in delta["redlines_resolved"])
    assert not any(item.startswith("SF_spar=") for item in delta["redlines_remaining"])
    assert delta["redlines_introduced"] == []
    assert delta["kpi_deltas"]["sf_spar"]["after"] >= 2.0
    assert delta["kpi_deltas"]["sf_spar"]["delta"] > 0.5

    assert count_audit_events(log_path=log_file) == 1
    assert _file_sha256(DEFAULT_BASELINE_PATH) == baseline_hash_before
    assert DEFAULT_BASELINE_PATH.read_bytes() == baseline_bytes_before

    # Revert back to clean baseline
    revert_resp = client.post("/api/revert")
    assert revert_resp.status_code == 200
    revert_data = revert_resp.json()
    assert revert_data["reverted"] is True
    assert revert_data["state"]["is_modified"] is False
    assert revert_data["state"]["delta"] is None
    assert revert_data["state"]["applied_patches"] == []
    assert revert_data["state"]["current"]["kpis"]["sf_spar"] == pytest.approx(
        init_state["baseline"]["kpis"]["sf_spar"],
        rel=1e-6,
    )

    events = read_audit_events(log_path=log_file)
    assert len(events) == 2
    assert events[-1]["event"] == "revert"
    assert events[-1]["reverted_patch_count"] == 1
    assert _file_sha256(DEFAULT_BASELINE_PATH) == baseline_hash_before


def test_t06c_thin_wall_and_extreme_boundary_trigger_infeasible_http_200_and_revert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    baseline_hash_before = _file_sha256(DEFAULT_BASELINE_PATH)
    log_file = tmp_path / "audit_log.jsonl"
    client = TestClient(create_app(log_path=log_file))

    # Case 1: Thin spar wall thickness (0.0008 m) -> sf_spar drops below sf_ult (1.50) -> INFEASIBLE
    resp_thin = client.post(
        "/api/decision",
        json={
            "card_id": "RT-THIN-01",
            "action": "APPROVE",
            "engineer_reason": "壓力測試極薄主樑管壁 0.8 mm 是否正確觸發不可行警告。",
            "proposed_patch": {
                "param": "structure.spar_thickness_m",
                "new_value": 0.0008,
                "unit": "m",
                "rationale": "Stress test minimum allowed spar wall thickness 0.8 mm.",
            },
        },
    )
    assert resp_thin.status_code == 200
    data_thin = resp_thin.json()
    assert data_thin["infeasible"] is True
    assert data_thin["delta"]["infeasible"] is True
    assert len(data_thin["delta"]["infeasible_reasons"]) >= 1
    assert data_thin["state"]["delta"]["infeasible"] is True
    # Symbol-matched delta: SF_spar was already failing before and stays in remaining (not resolved+introduced)
    assert not any(item.startswith("SF_spar=") for item in data_thin["delta"]["redlines_resolved"])
    assert any(item.startswith("SF_spar=") for item in data_thin["delta"]["redlines_remaining"])
    assert not any(item.startswith("SF_spar=") for item in data_thin["delta"]["redlines_introduced"])

    # Revert must restore cleanly
    rev1 = client.post("/api/revert")
    assert rev1.status_code == 200
    assert rev1.json()["state"]["is_modified"] is False
    assert rev1.json()["state"]["delta"] is None

    # Case 2: Extreme thin OD (0.016 m) -> sf_spar < 1.0 catastrophic failure -> HTTP 200 + INFEASIBLE
    resp_od = client.post(
        "/api/decision",
        json={
            "card_id": "RT-EXTREME-02",
            "action": "APPROVE",
            "engineer_reason": "壓力測試最小主樑外徑 16 mm 導致 SF_spar 低於 1.0 結構崩潰。",
            "proposed_patch": {
                "param": "structure.spar_od_m",
                "new_value": 0.016,
                "unit": "m",
                "rationale": "Stress test minimum allowed spar OD 16 mm for structural collapse.",
            },
        },
    )
    assert resp_od.status_code == 200
    data_od = resp_od.json()
    assert data_od["infeasible"] is True
    assert data_od["state"]["current"]["kpis"]["sf_spar"] < 1.0
    assert any("1.00" in r or "INFEASIBLE" in r for r in data_od["delta"]["infeasible_reasons"])

    # Revert again cleanly
    rev2 = client.post("/api/revert")
    assert rev2.status_code == 200
    assert rev2.json()["state"]["is_modified"] is False
    assert rev2.json()["state"]["current"]["kpis"]["sf_spar"] > 1.5
    assert _file_sha256(DEFAULT_BASELINE_PATH) == baseline_hash_before


def test_html_report_disclaimer_decisions_no_cdn_and_zero_byok_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    log_file = tmp_path / "audit_log.jsonl"
    client = TestClient(create_app(log_path=log_file))

    # Send BYOK key in header during audit AND simulate accidental key paste in reason/rationale
    audit_resp = client.post(
        "/api/audit",
        json={"mode": "offline_replay"},
        headers={"X-Gemini-Api-Key": FAKE_BYOK_KEY},
    )
    assert audit_resp.status_code == 200

    decision_reason = f"核准 30 mm 主樑修補以解除 SF_spar 紅線（誤貼金鑰測試：{FAKE_BYOK_KEY}）"
    dec_resp = client.post(
        "/api/decision",
        json={
            "card_id": "RT-SPAR-01",
            "action": "APPROVE",
            "engineer_reason": decision_reason,
            "proposed_patch": {
                "param": "structure.spar_od_m",
                "new_value": 0.030,
                "unit": "m",
                "rationale": f"Raise spar OD to 30 mm (scrub check {FAKE_BYOK_KEY}).",
            },
        },
    )
    assert dec_resp.status_code == 200
    assert FAKE_BYOK_KEY not in dec_resp.text

    report_resp = client.get("/api/report/html")
    assert report_resp.status_code == 200
    assert "text/html" in report_resp.headers["content-type"]
    html_text = report_resp.text

    # Top 1-line analytical model boundary disclaimer must appear near the start of <body>
    assert ANALYTICAL_MODEL_DISCLAIMER in html_text
    body_idx = html_text.index("<body>")
    disclaimer_idx = html_text.index(ANALYTICAL_MODEL_DISCLAIMER)
    header_idx = html_text.index("<header")
    assert body_idx < disclaimer_idx < header_idx

    # Decision reason (scrubbed), attribution, and zero CDN / zero BYOK leak
    assert "核准 30 mm 主樑修補以解除 SF_spar 紅線" in html_text
    assert "vortra-core (v1.1.1-General)" in html_text
    assert "gemini-3.5-flash-lite" in html_text
    assert FAKE_BYOK_KEY not in html_text
    assert not re.search(r"https?://", html_text, flags=re.IGNORECASE), "HTML report must have zero external URLs"
    assert not re.search(r"font-weight:\s*[56]00", html_text), "HTML report must respect 400/700 weight floor"
    assert FAKE_BYOK_KEY not in log_file.read_text(encoding="utf-8")

    # Verify INFEASIBLE banner renders in HTML report when infeasible
    client.post("/api/revert")
    client.post(
        "/api/decision",
        json={
            "card_id": "RT-THIN-HTML",
            "action": "APPROVE",
            "engineer_reason": "驗證不可行狀態下 HTML 報告顯示 INFEASIBLE 警告橫幅。",
            "proposed_patch": {
                "param": "structure.spar_thickness_m",
                "new_value": 0.0008,
                "unit": "m",
                "rationale": "Thin wall 0.8 mm to verify infeasible HTML report banner.",
            },
        },
    )
    infeasible_html = client.get("/api/report/html").text
    assert "INFEASIBLE" in infeasible_html
    assert "infeasible-banner" in infeasible_html


def test_concurrent_audit_log_appends_are_valid_non_interleaved_jsonl(tmp_path: Path) -> None:
    log_file = tmp_path / "concurrent_audit_log.jsonl"
    num_threads = 8
    writes_per_thread = 12
    total_writes = num_threads * writes_per_thread
    barrier = threading.Barrier(num_threads)

    def _worker(tid: int) -> None:
        barrier.wait()
        for seq in range(writes_per_thread):
            append_audit_event(
                {
                    "event": "concurrent_test",
                    "thread_id": tid,
                    "seq": seq,
                    "note": f"worker={tid} seq={seq} secret={FAKE_BYOK_KEY}",
                },
                log_path=log_file,
            )

    with ThreadPoolExecutor(max_workers=num_threads) as pool:
        futures = [pool.submit(_worker, tid) for tid in range(num_threads)]
        for fut in futures:
            fut.result()

    raw_lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == total_writes
    assert count_audit_events(log_path=log_file) == total_writes

    seen_pairs: set[tuple[int, int]] = set()
    for line in raw_lines:
        assert FAKE_BYOK_KEY not in line
        obj = json.loads(line)
        assert "[REDACTED_API_KEY]" in obj["note"]
        seen_pairs.add((obj["thread_id"], obj["seq"]))

    assert len(seen_pairs) == total_writes


def test_frontend_static_serving_and_offline_hygiene(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    client = TestClient(create_app(log_path=tmp_path / "audit_log.jsonl"))

    resp_index = client.get("/")
    assert resp_index.status_code == 200
    assert "text/html" in resp_index.headers["content-type"]
    assert "coding101-uav-audit 紅隊工程稽核台" in resp_index.text
    assert "/static/styles.css" in resp_index.text
    assert "/static/app.js" in resp_index.text

    resp_css = client.get("/static/styles.css")
    assert resp_css.status_code == 200
    assert "--bg-canvas: #101319" in resp_css.text
    assert not re.search(r"font-weight:\s*[56]00", resp_css.text)

    resp_js = client.get("/static/app.js")
    assert resp_js.status_code == 200
    assert "sessionStorage" in resp_js.text
    assert "X-Gemini-Api-Key" in resp_js.text

    # Zero external CDN URLs across all static files (allow only XML SVG namespace)
    for fname in ("index.html", "styles.css", "app.js"):
        content = (STATIC_DIR / fname).read_text(encoding="utf-8")
        urls = re.findall(r"https?://[^\s'\"`<>)]+", content)
        external_urls = [u for u in urls if u != "http://www.w3.org/2000/svg"]
        assert external_urls == [], f"Unexpected external URL(s) in {fname}: {external_urls}"


def test_per_app_session_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    client_a = TestClient(create_app(log_path=tmp_path / "log_a.jsonl"))
    client_b = TestClient(create_app(log_path=tmp_path / "log_b.jsonl"))

    resp = client_a.post(
        "/api/decision",
        json={
            "card_id": "RT-ISO-01",
            "action": "APPROVE",
            "engineer_reason": "驗證不同 FastAPI app 實例間之狀態隔離。",
            "proposed_patch": _valid_spar_patch(),
        },
    )
    assert resp.status_code == 200
    assert client_a.get("/api/state").json()["is_modified"] is True
    assert client_b.get("/api/state").json()["is_modified"] is False
    assert client_b.get("/api/state").json()["decisions"] == []


def test_slice1_edge_gaps_timeout_happy_retry_cross_field_query_and_log_filter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    base_spec = load_baseline_spec()
    log_file = tmp_path / "slice1_edges.jsonl"

    # 1. TimeoutError -> NO retry (attempts == 1) + immediate offline_replay fallback
    timeout_calls = 0

    def _timeout_caller(_key: str, _prompt: str, _timeout_ms: int) -> str:
        nonlocal timeout_calls
        timeout_calls += 1
        raise TimeoutError("Simulated Gemini timeout")

    res_timeout = run_red_team_audit(
        base_spec,
        requested_mode="live_gemini",
        api_key=FAKE_BYOK_KEY,
        log_path=log_file,
        gemini_caller=_timeout_caller,
    )
    assert timeout_calls == 1
    assert res_timeout.attempts == 1
    assert res_timeout.report.mode == "offline_replay"
    assert res_timeout.fallback_reason == "api_error:TimeoutError"

    # 2. Live Gemini happy path after 1 validation retry
    retry_calls = 0

    def _flaky_schema_caller(_key: str, _prompt: str, _timeout_ms: int) -> str:
        nonlocal retry_calls
        retry_calls += 1
        if retry_calls == 1:
            return '{"not": "a valid report"}'
        return _valid_live_report_json()

    res_live = run_red_team_audit(
        base_spec,
        requested_mode="live_gemini",
        api_key=FAKE_BYOK_KEY,
        log_path=log_file,
        gemini_caller=_flaky_schema_caller,
    )
    assert retry_calls == 2
    assert res_live.attempts == 2
    assert res_live.report.mode == "live_gemini"
    assert res_live.fallback_reason is None

    # 3. Budget exhausted before retry (after attempt 1 consumes remaining budget)
    def _slow_invalid_caller(_key: str, _prompt: str, _timeout_ms: int) -> str:
        time.sleep(0.45)
        return '{"invalid": true}'

    res_budget = run_red_team_audit(
        base_spec,
        requested_mode="live_gemini",
        api_key=FAKE_BYOK_KEY,
        log_path=log_file,
        gemini_caller=_slow_invalid_caller,
        total_budget_s=0.6,
    )
    assert res_budget.attempts == 1
    assert res_budget.report.mode == "offline_replay"
    assert res_budget.fallback_reason == "budget_exhausted"

    # 4. Cross-field invariants: eff_mask_m >= span_m, y_boom_m >= 0.5 * span_m, and non-finite NaN
    wide_mask_spec = base_spec.model_copy(
        update={"wing": base_spec.wing.model_copy(update={"eff_mask_m": 1.30})}
    )
    with pytest.raises(PhysicsValidationError, match="eff_mask_m"):
        apply_patch_safely(
            wide_mask_spec,
            ProposedPatch(
                param="wing.span_m",
                new_value=1.25,
                unit="m",
                rationale="Shrink span below eff_mask_m to verify cross-field guard.",
            ),
        )

    wide_boom_spec = base_spec.model_copy(
        update={"structure": base_spec.structure.model_copy(update={"y_boom_m": 0.70})}
    )
    with pytest.raises(PhysicsValidationError, match="y_boom_m"):
        apply_patch_safely(
            wide_boom_spec,
            ProposedPatch(
                param="wing.span_m",
                new_value=1.30,
                unit="m",
                rationale="Shrink half-span below y_boom_m to verify cross-field guard.",
            ),
        )

    with pytest.raises(ValueError, match="must be finite"):
        apply_patch_safely(
            base_spec,
            ProposedPatch(
                param="wing.span_m",
                new_value=math.nan,
                unit="m",
                rationale="Non-finite NaN value must be blocked by patch guard.",
            ),
        )

    # 5. Query-string API key rejected with HTTP 400 on /api/audit and /api/decision
    client = TestClient(create_app(log_path=log_file))
    q_audit = client.post(
        f"/api/audit?api_key={FAKE_BYOK_KEY}",
        json={"mode": "offline_replay"},
    )
    assert q_audit.status_code == 400
    assert FAKE_BYOK_KEY not in q_audit.text

    q_dec = client.post(
        f"/api/decision?token={FAKE_BYOK_KEY}",
        json={
            "card_id": "RT-SPAR-01",
            "action": "REJECT",
            "engineer_reason": "驗證 URL query token 參數會被拒絕。",
            "proposed_patch": None,
        },
    )
    assert q_dec.status_code == 400
    assert FAKE_BYOK_KEY not in q_dec.text

    # 6. _SecretScrubLogFilter scrubs BaseException args and exc_info tracebacks
    log_filter = _SecretScrubLogFilter()
    try:
        raise RuntimeError(f"upstream error with {FAKE_BYOK_KEY}")
    except RuntimeError as exc:
        rec = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Failure: %s",
            args=(exc,),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        assert log_filter.filter(rec) is True
        assert FAKE_BYOK_KEY not in rec.getMessage()
        assert rec.exc_text is not None
        assert FAKE_BYOK_KEY not in rec.exc_text
        assert "[REDACTED_API_KEY]" in rec.exc_text
