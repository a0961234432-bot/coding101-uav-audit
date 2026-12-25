"""Per-app isolated HITL audit session with non-destructive snapshots, delta, INFEASIBLE detection, and revert."""

from __future__ import annotations

import copy
import math
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from vortra_core.exceptions import PhysicsDomainError, PhysicsValidationError
from vortra_core.physics.solver import solve_single
from vortra_core.schema.aircraft import AircraftSpec

from uav_audit.audit_log import append_audit_event, scrub_secrets
from uav_audit.engine import DEFAULT_BASELINE_PATH, load_baseline_spec
from uav_audit.isolation import assert_isolated_environment
from uav_audit.patch_guard import apply_patch_safely, validate_single_patch
from uav_audit.schemas import AuditDecisionRecord, ProposedPatch


def _extract_redline_symbol(entry: str) -> str:
    """Extract the metric symbol prefix before '=' (e.g. 'SF_spar' from 'SF_spar=1.657 (>= 2.0)')."""
    head, sep, _rest = entry.partition("=")
    return head.strip() if sep else entry.strip()


def _solve_and_summarize(
    spec: AircraftSpec,
    *,
    caliber: str = "bom",
) -> tuple[dict[str, Any], bool, list[str]]:
    """Solve spec via vortra-core L1 and return (eval_summary, voltage_collapse, non_finite_keys)."""
    assert_isolated_environment()
    bundle = solve_single(spec, mode="L1", caliber=caliber)

    raw_kpis: dict[str, float] = {
        "sf_spar": float(bundle.structures.sf_spar),
        "sf_buck": float(bundle.structures.sf_buck),
        "theta_boom_deg": float(bundle.structures.theta_boom_deg),
        "sf_skin_90": float(bundle.structures.sf_skin_90),
        "v_stall_ms": float(bundle.aerodynamics.v_stall_ms),
        "l_over_d": float(bundle.aerodynamics.l_over_d),
        "sm_c1": float(bundle.stability.sm_c1),
        "sm_c3": float(bundle.stability.sm_c3),
        "t_real_min": float(bundle.propulsion.t_real_min),
        "roc_s0_ms": float(bundle.propulsion.roc_s0_ms),
        "oew_kg": float(bundle.mass.oew_kg),
        "w_act_kg": float(bundle.mass.w_act_kg),
        "m_batt_kg": float(bundle.mass.m_batt_kg),
        "mtow_limit_kg": float(spec.mission.mtow_limit_kg),
    }

    non_finite_keys: list[str] = []
    safe_kpis: dict[str, float] = {}
    for key, val in raw_kpis.items():
        if math.isfinite(val):
            safe_kpis[key] = val
        else:
            non_finite_keys.append(key)
            safe_kpis[key] = 0.0

    summary: dict[str, Any] = {
        "config_name": bundle.config_name,
        "caliber": bundle.caliber,
        "kpis": safe_kpis,
        "redlines": {
            "hard_passed": bool(bundle.redlines.hard_passed),
            "open_fails": list(bundle.redlines.open_fails),
            "open_warns": list(bundle.redlines.open_warns),
        },
    }
    voltage_collapse = bool(getattr(bundle.propulsion, "voltage_collapse", False))
    return summary, voltage_collapse, non_finite_keys


def _assess_infeasibility(
    spec: AircraftSpec,
    eval_summary: dict[str, Any],
    *,
    voltage_collapse: bool,
    non_finite_keys: list[str],
) -> tuple[bool, list[str]]:
    """Detect physical infeasibility or catastrophic structural/propulsion collapse."""
    reasons: list[str] = []
    kpis = eval_summary["kpis"]

    if non_finite_keys:
        joined = ", ".join(non_finite_keys)
        reasons.append(f"物理求解出現非有限數值（NaN/Inf）：{joined}。")

    sf_spar = float(kpis["sf_spar"])
    sf_ult = float(spec.structure.sf_ult)
    if sf_spar < 1.0:
        reasons.append(
            f"主樑安全係數 SF_spar = {sf_spar:.3f} < 1.00，極限載荷下將發生結構斷裂破壞（INFEASIBLE）。"
        )
    elif sf_spar < sf_ult:
        reasons.append(
            f"主樑安全係數 SF_spar = {sf_spar:.3f} 低於極限安全下限 {sf_ult:.2f}，薄壁／結構餘裕崩潰不可行（INFEASIBLE）。"
        )

    sf_buck = float(kpis["sf_buck"])
    if sf_buck < 1.0:
        reasons.append(
            f"主樑局部挫屈安全係數 SF_buck = {sf_buck:.3f} < 1.00，薄壁殼體發生挫屈失穩（INFEASIBLE）。"
        )

    sf_skin_90 = float(kpis["sf_skin_90"])
    if sf_skin_90 < 1.0:
        reasons.append(
            f"高濕蒙皮安全係數 SF_skin,90 = {sf_skin_90:.3f} < 1.00，機翼蒙皮失穩破壞（INFEASIBLE）。"
        )

    if voltage_collapse:
        reasons.append(
            "電池壓降崩潰（voltage_collapse = True），推進系統無法維持安全工作電壓（INFEASIBLE）。"
        )

    roc_s0 = float(kpis["roc_s0_ms"])
    if roc_s0 <= 0.0:
        reasons.append(
            f"海平面爬升率 ROC = {roc_s0:.2f} m/s <= 0，推進推力不足無法爬升（INFEASIBLE）。"
        )

    t_real = float(kpis["t_real_min"])
    if t_real <= 0.0:
        reasons.append(
            f"實際續航時間 t_real = {t_real:.2f} min <= 0，任務能量耗盡不可行（INFEASIBLE）。"
        )

    sm_c1 = float(kpis["sm_c1"])
    sm_c3 = float(kpis["sm_c3"])
    if sm_c1 <= 0.0 or sm_c3 <= 0.0:
        reasons.append(
            f"縱向靜穩定裕度為負值（SM_C1 = {sm_c1:.3f}, SM_C3 = {sm_c3:.3f}），機體靜不穩定（INFEASIBLE）。"
        )

    w_act = float(kpis["w_act_kg"])
    mtow_limit = float(kpis["mtow_limit_kg"])
    if w_act > mtow_limit:
        reasons.append(
            f"實際起飛重量 W_act = {w_act:.2f} kg 超過最大起飛重量上限 {mtow_limit:.2f} kg（INFEASIBLE）。"
        )

    return len(reasons) > 0, reasons


def compute_delta(
    before_eval: dict[str, Any],
    after_eval: dict[str, Any],
    *,
    infeasible: bool = False,
    infeasible_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Compute structured KPI deltas and symbol-matched redline transitions."""
    before_kpis = before_eval["kpis"]
    after_kpis = after_eval["kpis"]

    kpi_deltas: dict[str, dict[str, float]] = {}
    for key, after_val in after_kpis.items():
        before_val = float(before_kpis.get(key, after_val))
        after_f = float(after_val)
        kpi_deltas[key] = {
            "before": round(before_val, 6),
            "after": round(after_f, 6),
            "delta": round(after_f - before_val, 6),
        }

    before_fails: list[str] = list(before_eval["redlines"]["open_fails"])
    after_fails: list[str] = list(after_eval["redlines"]["open_fails"])

    before_symbols = {_extract_redline_symbol(entry) for entry in before_fails}
    after_symbols = {_extract_redline_symbol(entry) for entry in after_fails}

    redlines_resolved = [
        entry for entry in before_fails if _extract_redline_symbol(entry) not in after_symbols
    ]
    redlines_remaining = [
        entry for entry in after_fails if _extract_redline_symbol(entry) in before_symbols
    ]
    redlines_introduced = [
        entry for entry in after_fails if _extract_redline_symbol(entry) not in before_symbols
    ]

    return {
        "kpi_deltas": kpi_deltas,
        "redlines_resolved": redlines_resolved,
        "redlines_remaining": redlines_remaining,
        "redlines_introduced": redlines_introduced,
        "infeasible": bool(infeasible),
        "infeasible_reasons": list(infeasible_reasons or []),
    }


class AuditSession:
    """Thread-safe, in-memory, non-destructive HITL audit session bound to one FastAPI app."""

    def __init__(
        self,
        *,
        baseline_path: Path | None = None,
        log_path: Path | None = None,
    ) -> None:
        assert_isolated_environment()
        self._lock = threading.RLock()
        self._baseline_path: Path = baseline_path if baseline_path is not None else DEFAULT_BASELINE_PATH
        self._log_path: Path | None = log_path

        self._baseline_spec: AircraftSpec = load_baseline_spec(self._baseline_path)
        self._baseline_eval, _vc, _nf = _solve_and_summarize(self._baseline_spec, caliber="bom")

        self._current_spec: AircraftSpec = self._baseline_spec.model_copy(deep=True)
        self._current_eval: dict[str, Any] = copy.deepcopy(self._baseline_eval)
        self._applied_patches: list[dict[str, Any]] = []
        self._delta: dict[str, Any] | None = None
        self._decisions: list[dict[str, Any]] = []

    @property
    def baseline_path(self) -> Path:
        return self._baseline_path

    def get_current_spec(self) -> AircraftSpec:
        """Return a deep copy of the current working AircraftSpec."""
        assert_isolated_environment()
        with self._lock:
            return self._current_spec.model_copy(deep=True)

    def _build_state_unlocked(self) -> dict[str, Any]:
        return {
            "baseline": copy.deepcopy(self._baseline_eval),
            "current": copy.deepcopy(self._current_eval),
            "applied_patches": copy.deepcopy(self._applied_patches),
            "delta": copy.deepcopy(self._delta),
            "decisions": copy.deepcopy(self._decisions),
            "is_modified": len(self._applied_patches) > 0,
        }

    def get_state(self) -> dict[str, Any]:
        """Return the complete current session snapshot."""
        assert_isolated_environment()
        with self._lock:
            return self._build_state_unlocked()

    def record_decision(
        self,
        *,
        card_id: str,
        action: Literal["APPROVE", "REJECT"],
        engineer_reason: str,
        proposed_patch: ProposedPatch | None,
    ) -> dict[str, Any]:
        """Apply or reject a proposed patch with mandatory engineer_reason and append-only logging.

        Raises ValueError (HTTP 422, zero log lines) if:
        - action == "APPROVE" without proposed_patch
        - proposed_patch is outside the 8-param SI whitelist or single-field bounds
        """
        assert_isolated_environment()
        clean_reason = scrub_secrets(engineer_reason.strip())
        if len(clean_reason) < 5 or len(clean_reason) > 400:
            raise ValueError("工程理由至少須填寫 5 個非空白字元（上限 400 字元）。")

        with self._lock:
            before_eval = copy.deepcopy(self._current_eval)
            timestamp_utc = datetime.now(UTC).isoformat()

            if action == "REJECT":
                record = AuditDecisionRecord(
                    timestamp_utc=timestamp_utc,
                    card_id=card_id,
                    action="REJECT",
                    engineer_reason=clean_reason,
                    applied_patch=None,
                    metrics_before=before_eval,
                    metrics_after=None,
                )
                decision_dict = record.model_dump(mode="json")
                self._decisions.append(decision_dict)
                append_audit_event(decision_dict, log_path=self._log_path)
                return {
                    "decision": copy.deepcopy(decision_dict),
                    "delta": None,
                    "infeasible": False,
                    "state": self._build_state_unlocked(),
                }

            if proposed_patch is None:
                raise ValueError("核准套用（APPROVE）必須提供 proposed_patch。")

            # Step 1: Strict 8-param SI whitelist & single-field bounds -> ValueError (422, +0 log)
            validate_single_patch(proposed_patch)

            safe_patch = proposed_patch.model_copy(
                update={"rationale": scrub_secrets(proposed_patch.rationale)}
            )
            patch_entry = {
                "card_id": card_id,
                "param": safe_patch.param,
                "new_value": float(safe_patch.new_value),
                "unit": safe_patch.unit,
                "rationale": safe_patch.rationale,
            }

            # Step 2: Non-destructive deep-copy patch & physics solve; capture domain/validation infeasibility
            try:
                candidate_spec = apply_patch_safely(self._current_spec, safe_patch)
                after_eval, voltage_collapse, non_finite_keys = _solve_and_summarize(
                    candidate_spec,
                    caliber="bom",
                )
            except (PhysicsValidationError, PhysicsDomainError, ValueError) as exc:
                infeasible_reasons = [
                    f"物理求解不可行（INFEASIBLE）：{scrub_secrets(str(exc))}"
                ]
                step_delta = compute_delta(
                    before_eval,
                    before_eval,
                    infeasible=True,
                    infeasible_reasons=infeasible_reasons,
                )
                self._applied_patches.append(patch_entry)
                self._delta = compute_delta(
                    self._baseline_eval,
                    self._current_eval,
                    infeasible=True,
                    infeasible_reasons=infeasible_reasons,
                )
                record = AuditDecisionRecord(
                    timestamp_utc=timestamp_utc,
                    card_id=card_id,
                    action="APPROVE",
                    engineer_reason=clean_reason,
                    applied_patch=safe_patch,
                    metrics_before=before_eval,
                    metrics_after=None,
                )
                decision_dict = record.model_dump(mode="json")
                self._decisions.append(decision_dict)
                append_audit_event(decision_dict, log_path=self._log_path)
                return {
                    "decision": copy.deepcopy(decision_dict),
                    "delta": step_delta,
                    "infeasible": True,
                    "state": self._build_state_unlocked(),
                }

            # Step 3: Evaluate physical feasibility / catastrophic collapse criteria
            infeasible, infeasible_reasons = _assess_infeasibility(
                candidate_spec,
                after_eval,
                voltage_collapse=voltage_collapse,
                non_finite_keys=non_finite_keys,
            )
            step_delta = compute_delta(
                before_eval,
                after_eval,
                infeasible=infeasible,
                infeasible_reasons=infeasible_reasons,
            )

            self._current_spec = candidate_spec
            self._current_eval = after_eval
            self._applied_patches.append(patch_entry)
            self._delta = compute_delta(
                self._baseline_eval,
                after_eval,
                infeasible=infeasible,
                infeasible_reasons=infeasible_reasons,
            )

            record = AuditDecisionRecord(
                timestamp_utc=timestamp_utc,
                card_id=card_id,
                action="APPROVE",
                engineer_reason=clean_reason,
                applied_patch=safe_patch,
                metrics_before=before_eval,
                metrics_after=after_eval,
            )
            decision_dict = record.model_dump(mode="json")
            self._decisions.append(decision_dict)
            append_audit_event(decision_dict, log_path=self._log_path)
            return {
                "decision": copy.deepcopy(decision_dict),
                "delta": step_delta,
                "infeasible": infeasible,
                "state": self._build_state_unlocked(),
            }

    def revert(self) -> dict[str, Any]:
        """Reset in-memory current spec and applied_patches back to clean baseline."""
        assert_isolated_environment()
        with self._lock:
            reverted_patch_count = len(self._applied_patches)
            self._current_spec = self._baseline_spec.model_copy(deep=True)
            self._current_eval = copy.deepcopy(self._baseline_eval)
            self._applied_patches = []
            self._delta = None
            append_audit_event(
                {
                    "event": "revert",
                    "reverted_patch_count": reverted_patch_count,
                    "baseline": self._baseline_path.name,
                },
                log_path=self._log_path,
            )
            return self._build_state_unlocked()
