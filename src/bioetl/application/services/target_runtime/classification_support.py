"""Shared observation helpers for target classification run state."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.application.services.run_reports.observations import (
    record_run_observation,
    run_observations,
)

_EVIDENCE_DOMAIN = "Target Classification"
_FAILURE_STAGES = frozenset({"publish", "finalize", "repair"})
_EVIDENCE_ERRORS = (OSError, ValueError, RuntimeError)


def record_stage(
    *,
    verdict: str,
    reason: str,
    run_id: str,
    stage: str,
    mode: str,
    facts: Mapping[str, object] | None = None,
) -> None:
    payload: dict[str, object] = {
        "run_id": run_id,
        "mode": mode,
        "stage": stage,
        "failure_reason": reason if verdict != "OK" else None,
    }
    if facts:
        payload.update(facts)
    previous = run_observations().get(_EVIDENCE_DOMAIN, {}) if verdict == "OK" else {}
    previous_facts = previous.get("facts")
    record_run_observation(
        _EVIDENCE_DOMAIN,
        verdict=verdict,
        reason=reason,
        facts=payload,
        replace_provisional=(
            previous.get("verdict") == "INCOMPLETE"
            and isinstance(previous_facts, Mapping)
            and previous_facts.get("run_id") == run_id
        ),
    )


__all__ = [
    "_EVIDENCE_DOMAIN",
    "_EVIDENCE_ERRORS",
    "_FAILURE_STAGES",
    "record_stage",
]
