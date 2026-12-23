"""Bind the two separately authorized original RF004 reserve cases to native evidence."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    _document,
    _ids,
    _verify_native_row,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import obj, sha

RESERVE_POLICY_SHA256 = "d71fbb99b2070486c7b1c04b0b9bd5b5948009fe3c1b05ed3198b1273481b4a5"  # pragma: allowlist secret
_SUMMARY_FILE = "prestate-summary.json"
RESERVE_FILES = (
    "reserve-policy-approval.json",
    "reconciliation-draft.json",
    "silver-prestate-ledger.json",
    "gold-prestate-ledger.json",
    _SUMMARY_FILE,
    "supplemental-source-manifest.json",
    "supplemental-source-bundle.zip",
)
_KIND = "RF004_ORIGINAL_RESERVE_RECONCILIATION"
_HOLD = "HOLD_FORM_SCOPE"


def read_reserve_evidence(read: Callable[[str], bytes]) -> dict[str, bytes]:
    """Read immutable evidence only, without granting reserve authority."""
    return {name: read(name) for name in RESERVE_FILES}


def _reserve_roster(files: Mapping[str, bytes]) -> set[str]:
    approval = _document(files, RESERVE_FILES[0])
    expected = {
        "schema": "bioetl_owner_rf113_original_rf004_reserve_scope_decision_v1",
        "decision": "APPROVED_SEPARATE_SOURCE_BOUND_RESERVE_IMPLEMENTATION",
        "owner_actor": "SatoryKono",
        "original_rf004_disposition": "PRESERVE_FROZEN_HOLD",
        "reconciliation_draft_sha256": sha(files["reconciliation-draft.json"]),
        "reserve_silver_ledger_sha256": sha(files["silver-prestate-ledger.json"]),
        "reserve_gold_ledger_sha256": sha(files["gold-prestate-ledger.json"]),
        "reserve_summary_sha256": sha(files[_SUMMARY_FILE]),
        "source_bound_scientific_release_required": True,
        "qualification_write_approved": False,
        "production_cutover_approved": False,
    }
    if (
        sha(files[RESERVE_FILES[0]]) != RESERVE_POLICY_SHA256
        or not expected.items() <= approval.items()
    ):
        raise ValueError("RF113 reserve policy or its approved evidence differs")
    return _ids(approval["original_rf004_cases"])


def _rows(
    files: Mapping[str, bytes], layer: str, roster: set[str]
) -> dict[str, dict[str, object]]:
    name = f"{layer}-prestate-ledger.json"
    document = _document(files, name)
    summary = _document(files, _SUMMARY_FILE)
    stats = obj(obj(summary["layer_ledgers"])[layer])
    raw = document["rows"]
    if not isinstance(raw, list) or not all(
        (
            stats["sha256"] == sha(files[name]),
            document["source"] == summary["source_head"],
            document["native"] == obj(summary["native_seed_tables"])[layer],
            summary["owner_apply"] is False,
            summary["production_write"] is False,
            summary["native_source_unchanged"] is True,
            summary["actual_gold_population"] == 0,
        )
    ):
        raise ValueError("RF113 reserve native ledger has invalid read-only provenance")
    rows = {str(obj(row)["target_id"]): obj(row) for row in raw}
    if rows.keys() != roster or len(rows) != len(raw):
        raise ValueError("RF113 reserve ledger differs from exact original case roster")
    return rows


def verified_reserve_native(files: Mapping[str, bytes]) -> dict[str, dict[str, object]]:
    """Require both real Silver rows and genuine absence from the native Gold roster."""
    roster = _reserve_roster(files)
    silver = _rows(files, "silver", roster)
    gold = _rows(files, "gold", roster)
    for target, row in silver.items():
        _verify_native_row(target, row)
        proof = obj(row["identity_proof"])
        state = obj(row["pre_owner_state"])
        if not all(
            (
                row["kind"] == gold[target]["kind"] == _KIND,
                row["layer"] == "silver",
                gold[target]["layer"] == "gold",
                gold[target]["present_native"] is False,
                gold[target]["absence_reason"] == "ABSENT_IN_ACTUAL_NATIVE_GOLD_ROSTER",
                row["original_ai_disposition"]
                == gold[target]["original_ai_disposition"]
                == _HOLD,
                row["original_review_card_id"]
                == gold[target]["original_review_card_id"],
                row["scientific_identity"] == gold[target]["scientific_identity"],
                proof["native_form_matches_original_frozen_when_available"] is True,
                proof["bronze_exact_sequence_matches_fresh_frozen_when_available"]
                is True,
                state["effective_class"] is None,
                state["effective_subclasses"] == "[]",
                state["iuphar_class"] is None,
                state["ec_assignment_status"] == "unassigned",
            )
        ):
            raise ValueError(
                "RF113 reserve identity, original hold or Silver-only fill guard differs"
            )
    return silver
