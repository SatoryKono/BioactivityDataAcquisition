"""Read the immutable RF113 implementation scope and native per-layer guards."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping

from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import (
    WAVES,
    obj,
    sha,
)

POLICY_SHA256 = "228b81feb93d9fbc759ff9e4f384b46904b0f67fbe0b69374ce7190634940626"  # pragma: allowlist secret
SCOPE_FILES = (
    "scope-policy-approval.json",
    "proposal-ledger.json",
    "source-precheck.json",
    "silver-prestate-ledger.json",
    "gold-prestate-ledger.json",
    "prestate-summary.json",
    *(
        f"{wave}-source-{suffix}"
        for wave in WAVES
        for suffix in ("manifest.json", "bundle.zip")
    ),
)


def canonical_scope_digest(value: object) -> str:
    """Hash the normalized deterministic list before a separate scope attestation."""
    return sha(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    )


def _document(files: Mapping[str, bytes], name: str) -> dict[str, object]:
    return obj(strict_json(files[name]))


def _ids(value: object) -> set[str]:
    if (
        not isinstance(value, list)
        or not all(isinstance(i, str) for i in value)
        or len(value) != len(set(value))
    ):
        raise ValueError("RF113 receipt requires unique string IDs")
    return set(value)


def _scope_roster(files: Mapping[str, bytes]) -> dict[str, str]:
    if sha(files["scope-policy-approval.json"]) != POLICY_SHA256:
        raise ValueError("RF113 scope implementation approval is unrecognized")
    approval = _document(files, "scope-policy-approval.json")
    expected = {
        "schema": "bioetl_owner_rf113_rebinding_supplemental_scope_decision_v1",
        "decision": "APPROVED_SEPARATE_VERSIONED_SCOPE_IMPLEMENTATION",
        "owner_actor": "SatoryKono",
        "qualification_write_approved": False,
        "production_cutover_approved": False,
        "proposal_ledger_sha256": sha(files["proposal-ledger.json"]),
        "source_precheck_sha256": sha(files["source-precheck.json"]),
    }
    if not expected.items() <= approval.items():
        raise ValueError(
            "RF113 policy approval does not bind its exact proposal and implementation scope"
        )
    groups = {
        "SAME_PARENT_REBIND": _ids(approval["rf003_same_parent_correct_subclass"]),
        "NEW_SUPPLEMENTAL": _ids(approval["new_supplemental_exact_ids"]),
        "QA_SLC_ORIGINAL": _ids(approval["qa_original_slc"]),
        "FRESH_SLC": {str(approval["qa_separate_rf004_slc"])},
    }
    roster = {target: kind for kind, ids in groups.items() for target in ids}
    if len(roster) != sum(map(len, groups.values())) or roster.keys() & _ids(
        approval["rf003_null_parent_hold"]
    ):
        raise ValueError(
            "RF113 implementation roster overlaps holds or other scope groups"
        )
    return roster


def _ledger(
    files: Mapping[str, bytes], layer: str, roster: Mapping[str, str]
) -> dict[str, dict[str, object]]:
    name = f"{layer}-prestate-ledger.json"
    document = _document(files, name)
    summary = _document(files, "prestate-summary.json")
    statistics = obj(obj(summary["layers"])[layer])
    raw = document["rows"]
    if (
        not isinstance(raw, list)
        or summary.get("owner_apply") is not False
        or summary.get("production_write") is not False
        or statistics.get("ledger_sha256") != sha(files[name])
        or document.get("source_head") != summary.get("source_head")
    ):
        raise ValueError(
            "RF113 native ledger lacks its exact read-only pre-state receipt"
        )
    rows = {str(obj(row)["target_id"]): obj(row) for row in raw}
    if len(rows) != len(raw) or rows.keys() != roster.keys():
        raise ValueError("RF113 native ledger roster differs from scope approval")
    for target, row in rows.items():
        if row["kind"] != roster[target] or row["layer"] != layer:
            raise ValueError("RF113 native ledger changes scope kind or layer")
        if row["present_native"] is False:
            if layer == "silver" or target not in _ids(statistics["native_absent_ids"]):
                raise ValueError("RF113 absent native key is unaccounted for")
            continue
        _verify_native_row(target, row)
    return rows


def read_scope_evidence(read: Callable[[str], bytes]) -> dict[str, bytes]:
    """Read the full scope evidence without implying a scientific or write receipt."""
    return {name: read(name) for name in SCOPE_FILES}


def _verify_native_row(target: str, row: Mapping[str, object]) -> None:
    identity = obj(row["canonical_identity_before"])
    state = obj(row["pre_owner_state"])
    proof = obj(row["identity_proof"])
    if not all(
        (
            row["present_native"] is True,
            row["all_33_fields_equal_native"] is True,
            row["adapter_projection_drift_fields"] == [],
            proof["identity_evidence_matches"] is True,
            identity["target_id"] == target,
            identity["entity_id"] == "chembl:" + target,
            identity["target_type"] == "SINGLE PROTEIN",
            sha(str(identity["component_descriptions_raw"]).encode())
            == identity["native_form_sha256"],
            state["target_working_subclass"] is None,
            state["target_subclass_status"] == "unassigned",
        )
    ):
        raise ValueError(
            "RF113 native pre-state ledger has failed identity or projection parity"
        )
