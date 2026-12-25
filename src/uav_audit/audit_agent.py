"""Gemini 3.5 Flash-Lite red-team audit agent with strict timeout and <500ms offline replay fallback."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError
from vortra_core.exceptions import PhysicsValidationError
from vortra_core.schema.aircraft import AircraftSpec

from uav_audit.audit_log import append_audit_event, scrub_secrets
from uav_audit.engine import evaluate_spec
from uav_audit.isolation import assert_isolated_environment
from uav_audit.patch_guard import PARAM_WHITELIST, apply_patch_safely
from uav_audit.schemas import RedTeamAuditReport

GEMINI_MODEL_ID = "gemini-3.5-flash-lite"
TOTAL_BUDGET_SECONDS = 12.0
DEFAULT_REPLAY_PATH: Path = Path(__file__).resolve().parent.parent.parent / "data" / "replay_cards.json"

# Cached replay JSON for <500ms warm offline fallback
_REPLAY_CACHE: dict[Path, dict[str, Any]] = {}


@dataclass(frozen=True)
class AuditExecutionResult:
    report: RedTeamAuditReport
    elapsed_ms: float
    fallback_reason: str | None = None
    validation_error: str | None = None
    attempts: int = 0


def load_offline_replay_report(replay_path: Path | None = None) -> RedTeamAuditReport:
    """Load and validate the cached offline replay report (<500ms warm)."""
    target = (replay_path if replay_path is not None else DEFAULT_REPLAY_PATH).resolve()
    raw = _REPLAY_CACHE.get(target)
    if raw is None:
        raw = json.loads(target.read_text(encoding="utf-8"))
        _REPLAY_CACHE[target] = raw

    payload = dict(raw)
    payload["mode"] = "offline_replay"
    return RedTeamAuditReport.model_validate(payload)


def _build_audit_prompt(
    spec: AircraftSpec,
    summary: dict[str, Any],
    *,
    retry_reason: str | None = None,
) -> str:
    whitelist_desc = "\n".join(
        f"- {k}: [{lo}, {hi}] ({unit})" for k, (lo, hi, unit) in PARAM_WHITELIST.items()
    )
    prompt = (
        "You are a senior fixed-wing UAV red-team aerospace engineer. "
        "Review the L1 physics audit summary below and propose 2 to 4 concrete, physically valid "
        "single-parameter patches strictly from the allowed 8-parameter SI whitelist.\n\n"
        f"Aircraft: {spec.name}\n"
        f"KPIs (caliber=bom): {json.dumps(summary['kpis'], ensure_ascii=False)}\n"
        f"Open Redline Fails: {json.dumps(summary['redlines']['open_fails'], ensure_ascii=False)}\n"
        f"Open Redline Warns: {json.dumps(summary['redlines']['open_warns'], ensure_ascii=False)}\n\n"
        f"Allowed 8-param SI whitelist:\n{whitelist_desc}\n\n"
        "Respond strictly as JSON matching the RedTeamAuditReport schema in Traditional Chinese (zh-TW), "
        "with mode='live_gemini' and model_id='gemini-3.5-flash-lite'."
    )
    if retry_reason:
        prompt += (
            "\n\n[PREVIOUS OUTPUT REJECTED BY DETERMINISTIC GUARD]\n"
            f"Validation error: {retry_reason}\n"
            "Fix the violation strictly within the 8-param SI whitelist and physical invariants."
        )
    return prompt


def _default_gemini_call(api_key: str, prompt: str, timeout_ms: int) -> str:
    """Invoke google-genai v3 Structured Output without forbidden sampling/thinking args."""
    client = genai.Client(
        api_key=api_key,
        http_options=genai_types.HttpOptions(timeout=max(1000, timeout_ms)),
    )
    config = genai_types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=RedTeamAuditReport,
    )
    response = client.models.generate_content(
        model=GEMINI_MODEL_ID,
        contents=prompt,
        config=config,
    )
    text = getattr(response, "text", None)
    if not text:
        raise ValueError("Empty response text returned by Gemini model.")
    return str(text)


def _validate_report_against_spec(raw_json: str, spec: AircraftSpec) -> RedTeamAuditReport:
    """Validate JSON against Pydantic schema AND every card's patch against patch_guard."""
    report = RedTeamAuditReport.model_validate_json(raw_json)
    for card in report.cards:
        # Fail-closed verification on a deep copy; original spec is never mutated.
        apply_patch_safely(spec, card.proposed_patch)
    return report.model_copy(update={"mode": "live_gemini", "model_id": GEMINI_MODEL_ID})


def run_red_team_audit(
    spec: AircraftSpec,
    *,
    requested_mode: Literal["live_gemini", "offline_replay"] = "live_gemini",
    api_key: str | None = None,
    log_path: Path | None = None,
    replay_path: Path | None = None,
    gemini_caller: Callable[[str, str, int], str] | None = None,
    total_budget_s: float = TOTAL_BUDGET_SECONDS,
) -> AuditExecutionResult:
    """Run red-team audit with strict <=12s budget, 1 validation-only retry, and <500ms offline fallback."""
    assert_isolated_environment()
    t0 = time.perf_counter()

    def _fallback(reason: str, *, validation_error: str | None = None, attempts: int = 0) -> AuditExecutionResult:
        report = load_offline_replay_report(replay_path)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        append_audit_event(
            {
                "event": "audit_run",
                "mode": "offline_replay",
                "model_id": report.model_id,
                "fallback_reason": scrub_secrets(reason),
                "validation_error": scrub_secrets(validation_error) if validation_error else None,
                "attempts": attempts,
                "elapsed_ms": round(elapsed_ms, 2),
                "card_count": len(report.cards),
            },
            log_path=log_path,
        )
        return AuditExecutionResult(
            report=report,
            elapsed_ms=elapsed_ms,
            fallback_reason=reason,
            validation_error=validation_error,
            attempts=attempts,
        )

    if requested_mode == "offline_replay":
        return _fallback("manual_offline_replay")

    effective_key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not effective_key:
        return _fallback("missing_api_key")

    summary = evaluate_spec(spec, caliber="bom")
    caller = gemini_caller if gemini_caller is not None else _default_gemini_call

    last_validation_error: str | None = None
    attempts = 0

    for attempt in range(2):
        remaining_s = total_budget_s - (time.perf_counter() - t0)
        if remaining_s <= 0.2:
            return _fallback("budget_exhausted", validation_error=last_validation_error, attempts=attempts)

        attempts += 1
        prompt = _build_audit_prompt(spec, summary, retry_reason=last_validation_error)
        try:
            raw_text = caller(effective_key, prompt, int(remaining_s * 1000))
        except (TimeoutError, genai_errors.APIError) as exc:
            # Timeout, 429, or API failure -> immediate fallback without retry
            return _fallback(
                f"api_error:{type(exc).__name__}",
                validation_error=last_validation_error,
                attempts=attempts,
            )
        except Exception as exc:
            return _fallback(
                f"transport_error:{type(exc).__name__}",
                validation_error=last_validation_error,
                attempts=attempts,
            )

        # HTTP 200 received -> validate schema, 8-param whitelist, and physical invariants
        try:
            validated_report = _validate_report_against_spec(raw_text, spec)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            append_audit_event(
                {
                    "event": "audit_run",
                    "mode": "live_gemini",
                    "model_id": validated_report.model_id,
                    "fallback_reason": None,
                    "validation_error": None,
                    "attempts": attempts,
                    "elapsed_ms": round(elapsed_ms, 2),
                    "card_count": len(validated_report.cards),
                },
                log_path=log_path,
            )
            return AuditExecutionResult(
                report=validated_report,
                elapsed_ms=elapsed_ms,
                fallback_reason=None,
                validation_error=None,
                attempts=attempts,
            )
        except (ValidationError, ValueError, PhysicsValidationError) as exc:
            last_validation_error = scrub_secrets(f"{type(exc).__name__}: {exc}")
            if attempt == 0:
                continue
            return _fallback(
                "validation_failed_after_retry",
                validation_error=last_validation_error,
                attempts=attempts,
            )

    return _fallback("validation_failed_after_retry", validation_error=last_validation_error, attempts=attempts)
