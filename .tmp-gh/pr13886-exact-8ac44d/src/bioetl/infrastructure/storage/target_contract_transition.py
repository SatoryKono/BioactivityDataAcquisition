"""Explicit target-table contract transitions. Main tables stay put."""

from __future__ import annotations

from collections.abc import Mapping

SUPPORTED_TRANSITIONS = frozenset(
    {
        ("3.0.0", "3.1.0"),
        ("3.1.0", "3.0.0"),
        ("3.0.0", "3.2.0"),
        ("3.2.0", "3.0.0"),
        ("3.1.0", "3.2.0"),
        ("3.2.0", "3.1.0"),
        ("3.1.0", "3.3.0"),
        ("3.2.0", "3.3.0"),
    }
)


def plan_target_contract_transition(source: str, destination: str) -> dict[str, str]:
    """Record a planning pair without authorizing execution or live promotion."""
    if (source, destination) not in SUPPORTED_TRANSITIONS:
        raise ValueError("unsupported target contract transition")
    return {
        "source_contract": source,
        "destination_contract": destination,
        "main_tables": "unchanged",
    }


def assert_live_promotion_allowed(plan: Mapping[str, object]) -> None:
    """Require all gates for V32 and refuse V33 live promotion.

    An explicit destination cannot bypass admission when ``table_contract``
    is absent or disagrees. Plans without either retain the legacy V31 path.
    Biological acceptance is never inferred from a class-match count.
    """
    contract = plan.get(
        "table_contract",
        plan.get(
            "destination_contract", plan.get("destination_contract_version", "3.1.0")
        ),
    )
    if any(
        key in plan and plan[key] != contract
        for key in ("destination_contract", "destination_contract_version")
    ):
        raise ValueError("live target promotion is refused for mismatched contracts")
    if contract in ("3.0.0", "3.1.0"):
        return
    if contract != "3.2.0":
        raise ValueError(f"live target promotion is refused for contract {contract!r}")
    required = (
        "rehearsal_rollback_passed",
        "fk_closure",
        "biological_accuracy_accepted",
        "live_promotion",
    )
    if any(plan.get(key) is not True for key in required):
        raise ValueError("live 3.2.0 target promotion is refused")


__all__ = [
    "SUPPORTED_TRANSITIONS",
    "assert_live_promotion_allowed",
    "plan_target_contract_transition",
]
