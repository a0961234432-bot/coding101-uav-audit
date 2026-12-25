"""Read-only wrapper over vortra-core physics solver for red-team auditing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vortra_core.physics.solver import solve_single
from vortra_core.schema.aircraft import AircraftSpec

from uav_audit.isolation import assert_isolated_environment

DEFAULT_BASELINE_PATH: Path = Path(__file__).resolve().parent.parent.parent / "data" / "sample_uav_baseline.yaml"


def load_baseline_spec(path: Path | None = None) -> AircraftSpec:
    """Load the anonymous baseline AircraftSpec after verifying isolation."""
    assert_isolated_environment()
    target = path if path is not None else DEFAULT_BASELINE_PATH
    return AircraftSpec.from_yaml(target)


def evaluate_spec(spec: AircraftSpec, *, caliber: str = "bom") -> dict[str, Any]:
    """Run vortra-core L1 physics solve and return structured KPI and redline summary."""
    assert_isolated_environment()
    bundle = solve_single(spec, mode="L1", caliber=caliber)
    return {
        "config_name": bundle.config_name,
        "caliber": bundle.caliber,
        "kpis": {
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
        },
        "redlines": {
            "hard_passed": bool(bundle.redlines.hard_passed),
            "open_fails": list(bundle.redlines.open_fails),
            "open_warns": list(bundle.redlines.open_warns),
        },
    }
