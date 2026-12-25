"""Fail-closed 8-parameter SI patch guard with battery coupling and cross-field physics checks."""

from __future__ import annotations

import copy
import math
from collections.abc import Sequence

from pydantic import ValidationError
from vortra_core.exceptions import PhysicsValidationError
from vortra_core.schema.aircraft import AircraftSpec

from uav_audit.schemas import ProposedPatch

# Strict 8-parameter SI whitelist: param_path -> (min_value, max_value, expected_unit)
PARAM_WHITELIST: dict[str, tuple[float, float, str]] = {
    "wing.span_m": (1.20, 4.00, "m"),
    "wing.aspect_ratio": (5.0, 16.0, "-"),
    "structure.spar_od_m": (0.016, 0.055, "m"),
    "structure.spar_thickness_m": (0.0008, 0.0040, "m"),
    "tail.arm_h_m": (0.45, 1.50, "m"),
    "tail.volume_h": (0.25, 0.85, "-"),
    "battery.capacity_ah": (4.0, 25.0, "Ah"),
    "mission.v_cruise_ms": (14.0, 30.0, "m/s"),
}


def validate_single_patch(patch: ProposedPatch) -> tuple[str, str, float]:
    """Validate a single ProposedPatch against the 8-param SI whitelist and numeric bounds."""
    if patch.param not in PARAM_WHITELIST:
        raise ValueError(f"Parameter '{patch.param}' is not in the 8-param SI whitelist.")

    val = float(patch.new_value)
    if not math.isfinite(val):
        raise ValueError(f"Parameter '{patch.param}' must be finite, got {patch.new_value!r}.")

    low, high, _unit = PARAM_WHITELIST[patch.param]
    if not (low <= val <= high):
        raise ValueError(
            f"Parameter '{patch.param}'={val} is outside allowed SI bounds [{low}, {high}]."
        )

    section, field_name = patch.param.split(".", 1)
    return section, field_name, val


def _assert_cross_field_invariants(data: dict) -> None:
    """Enforce cross-field physical invariants, raising PhysicsValidationError on violation."""
    mission = data["mission"]
    wing = data["wing"]
    structure = data["structure"]

    if float(mission["v_cruise_ms"]) <= float(mission["v_stall_req_ms"]):
        raise PhysicsValidationError(
            f"v_cruise_ms ({mission['v_cruise_ms']}) must be > v_stall_req_ms ({mission['v_stall_req_ms']})."
        )

    if float(wing["eff_mask_m"]) >= float(wing["span_m"]):
        raise PhysicsValidationError(
            f"eff_mask_m ({wing['eff_mask_m']}) must be < span_m ({wing['span_m']})."
        )

    spar_od = float(structure["spar_od_m"])
    spar_t = float(structure["spar_thickness_m"])
    if spar_od <= 2.0 * spar_t:
        raise PhysicsValidationError(
            f"spar_od_m ({spar_od}) must be > 2 * spar_thickness_m ({2.0 * spar_t})."
        )

    y_boom = float(structure.get("y_boom_m", 0.0) or 0.0)
    if y_boom >= 0.5 * float(wing["span_m"]):
        raise PhysicsValidationError(
            f"y_boom_m ({y_boom}) must be < 0.5 * span_m ({0.5 * float(wing['span_m'])})."
        )


def _apply_battery_energy_coupling(
    data: dict,
    *,
    baseline_capacity_ah: float,
    baseline_mass_kg: float,
    new_capacity_ah: float,
) -> None:
    """Scale battery mass_kg proportionally by baseline specific energy (kg/Ah) and sync BOM."""
    if baseline_capacity_ah <= 0.0 or baseline_mass_kg <= 0.0:
        raise PhysicsValidationError("Baseline battery capacity_ah and mass_kg must be positive.")

    specific_mass_kg_per_ah = baseline_mass_kg / baseline_capacity_ah
    new_mass_kg = round(new_capacity_ah * specific_mass_kg_per_ah, 6)
    data["battery"]["mass_kg"] = new_mass_kg

    for item in data.get("bom_items", []):
        if item.get("formula_rule") == "batt" or item.get("category") == "battery":
            item["est_mass_kg"] = new_mass_kg
            item["measured_mass_kg"] = None


def apply_patches_safely(
    spec: AircraftSpec,
    patches: Sequence[ProposedPatch],
) -> AircraftSpec:
    """Fail-closed batch patch application on a deep copy of AircraftSpec.

    - Rejects any non-whitelisted or out-of-bounds parameter with ValueError.
    - Couples battery.mass_kg proportionally when battery.capacity_ah changes.
    - Rebuilds AircraftSpec and enforces cross-field invariants, raising
      PhysicsValidationError on any violation without mutating the input spec.
    """
    if not patches:
        raise ValueError("At least one patch is required.")

    candidate = copy.deepcopy(spec.model_dump(mode="python"))
    base_cap = float(spec.battery.capacity_ah)
    base_mass = float(spec.battery.mass_kg)

    for patch in patches:
        section, field_name, val = validate_single_patch(patch)
        candidate[section][field_name] = val
        if patch.param == "battery.capacity_ah":
            _apply_battery_energy_coupling(
                candidate,
                baseline_capacity_ah=base_cap,
                baseline_mass_kg=base_mass,
                new_capacity_ah=val,
            )

    _assert_cross_field_invariants(candidate)

    try:
        return AircraftSpec.model_validate(candidate)
    except PhysicsValidationError:
        raise
    except ValidationError as exc:
        raise PhysicsValidationError(f"AircraftSpec cross-field validation failed: {exc}") from exc


def apply_patch_safely(spec: AircraftSpec, patch: ProposedPatch) -> AircraftSpec:
    """Convenience wrapper for applying a single validated patch."""
    return apply_patches_safely(spec, [patch])
