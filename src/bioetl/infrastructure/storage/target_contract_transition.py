"""Physical target table contracts and admitted transitions."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
    TARGET_CLASSIFICATION_V36_FIELDS,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
)

_PROFILE_CONTRACT_VERSIONS = {
    "V30": "3.0.0",
    "V31": "3.1.0",
    "V32": "3.2.0",
    "V33": "3.3.0",
    "V34": "3.4.0",
    "V35": "3.5.0",
    "V36": "3.6.0",
    "V37": "3.7.0",
    "V40": "4.0.0",
}


def contract_version_for_profile(profile: str) -> str:
    """Return the hash/table contract bound to one physical profile name."""
    try:
        return _PROFILE_CONTRACT_VERSIONS[profile]
    except KeyError as error:
        raise ValueError("unsupported target table profile") from error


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


_V36_MARKER = TARGET_CLASSIFICATION_V36_FIELDS[0]
_COMPOSITE_V36_FIELDS = frozenset(
    (_V36_MARKER, "effective_subclasses", *TARGET_CLASSIFICATION_V35_FIELDS)
)
# Both layers hold the decision; Silver can retain additional lineage.
_COMPOSITE_V37_FIELDS = frozenset(
    (
        *TARGET_CLASSIFICATION_FIELDS,
        "iuphar_family_paths",
        "iuphar_family_ids",
        "iuphar_subclasses",
        "effective_subclasses",
        *TARGET_CLASSIFICATION_V33_FIELDS,
        *TARGET_CLASSIFICATION_V34_FIELDS,
        *TARGET_CLASSIFICATION_V35_FIELDS,
        EFFECTIVE_SUBCLASS_MARKER,
    )
)


def assert_existing_composite_target_schema(
    fields: frozenset[str], contract: str
) -> None:
    """Check the target decision columns common to Composite Silver and Gold."""
    is_v40 = EFFECTIVE_SUBCLASS_V4_POLICY_FIELD in fields
    if contract == "2.0.0":
        if (
            not is_v40
            or _V36_MARKER in fields
            or not fields.issuperset(_COMPOSITE_V37_FIELDS)
        ):
            raise ValueError(
                "Composite target 2.0.0 requires existing V40 destinations"
            )
    elif is_v40:
        raise ValueError("V40 Composite target requires Gold contract 2.0.0")
    elif contract == "1.7.0":
        if _V36_MARKER in fields or not fields.issuperset(_COMPOSITE_V37_FIELDS):
            raise ValueError(
                "Composite target 1.7.0 requires existing V37 destinations"
            )
    elif EFFECTIVE_SUBCLASS_MARKER in fields:
        raise ValueError("V37 Composite target requires Gold contract 1.7.0")
    elif contract == "1.6.0":
        if not fields.issuperset(_COMPOSITE_V36_FIELDS):
            raise ValueError(
                "Composite target 1.6.0 requires existing V36 destinations"
            )
    elif _V36_MARKER in fields:
        raise ValueError("V36 Composite target requires Gold contract 1.6.0")


__all__ = [
    "SUPPORTED_TRANSITIONS",
    "assert_existing_composite_target_schema",
    "assert_live_promotion_allowed",
    "contract_version_for_profile",
    "plan_target_contract_transition",
]
