"""ADR-068 1.3.0 terminal step 8 for the qualification-only candidate cascade."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_ACCOUNTING_STEP,
    STEP8_RULE,
    STEP8_SOURCE,
    STEP8_UNCHARACTERIZED,
)

from .candidate_owner_holds import qualified_hold

_SINGLE_PROTEIN = "SINGLE PROTEIN"
_OTHER_PROTEIN = "Other Protein Target"


def _variant_b(
    row: Mapping[str, object],
    prior: dict[str, object],
    scope: Mapping[str, str],
) -> dict[str, str | None]:
    """Assign the accounting fallback without changing iuphar_* or decision_status."""
    evidence = {
        **prior,
        **scope,
        "source": STEP8_SOURCE,
        "scope": "target",
        "entity": _SINGLE_PROTEIN,
        "rule_version": STEP8_RULE,
        "reason": "candidate_step_8",
        "admission": "qualification_only",
        "provider_target_id": row.get("iuphar_target_id"),
        "profile_sha256": row.get("target_class_profile_sha256"),
        "candidate_step8": {
            "reason": "UNKNOWN_PARENT",
            "decision": "variant_b_fallback",
            "step": CASCADE_ACCOUNTING_STEP,
        },
        "prior_subclass_evidence": prior,
    }
    return {
        "effective_class": _OTHER_PROTEIN,
        "effective_subclasses": serialize_json_canonical([STEP8_UNCHARACTERIZED]),
        "target_working_subclass": STEP8_UNCHARACTERIZED,
        "target_subgroup": None,
        "target_subclass_status": "fallback",
        "target_subclass_evidence": serialize_json_canonical(evidence),
    }


def terminal_projection(
    prior: dict[str, object],
    reason: str,
    *,
    row: Mapping[str, object] | None = None,
    scope: Mapping[str, str] | None = None,
) -> dict[str, str | None]:
    """Apply Variant B for a missing parent; otherwise keep a named skip."""
    if (
        reason == "UNKNOWN_PARENT"
        and row is not None
        and scope is not None
        and qualified_hold(prior) is None
    ):
        return _variant_b(row, prior, scope)
    evidence = {
        **prior,
        "candidate_step8": {"reason": reason, "decision": "preserve_nullable"},
    }
    return {"target_subclass_evidence": serialize_json_canonical(evidence)}
