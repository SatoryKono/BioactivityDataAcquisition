"""Isolated inventory of 536 Other Protein Target single-basis HOLD rows.

Refs #14682. This module does not assign subclasses, does not expand L2D,
and does not write Gold or Silver tables. Zero accepted gain is the
expected isolated outcome until independent evidence is accepted.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from .csv_io import read_csv_records

RULE_VERSION = "other-protein-grounds-1.0.0"
PARENT = "Other Protein Target"
GROUPS = (
    ("rf002d", "FAMILY_ONLY", "decision"),
    ("rf002e", "FUNCTION_ONLY", "decision"),
    ("rf001b", "MEMBERSHIP_ONLY", "ai_review"),
)
PROFILE_CONFLICT_ID = "CHEMBL5291576"
PARENT_UNCONFIRMED_ID = "CHEMBL2388"
HISTORICAL_OTHER_PROTEIN_IDS = (
    "CHEMBL1250349",
    "CHEMBL2311237",
    "CHEMBL4630804",
    "CHEMBL4680035",
    "CHEMBL5045",
)
NAMED_HOLD = {
    "CHEMBL1075053": "RETINOL_BINDING_NOT_TRANSPORT",
    "CHEMBL1163110": "IRS1_ADAPTER_NOT_PARTNER_CATALYSIS",
    "CHEMBL1075094": "NODE_1019_NOT_ANCESTOR_972",
    PARENT_UNCONFIRMED_ID: "PARENT_CLASS_UNCONFIRMED",
    PROFILE_CONFLICT_ID: "PARENT_PROFILE_CONFLICT_WAIT_14681",
}
GROUP_HOLD = {
    "FAMILY_ONLY": "MISSING_INDEPENDENT_FUNCTION",
    "FUNCTION_ONLY": "FUNCTION_NOT_SPECIFIC_TO_SUBCLASS",
    "MEMBERSHIP_ONLY": "MEMBERSHIP_NODE_NOT_INDEPENDENTLY_CONFIRMED",
}
LEDGER_FIELDS = (
    "target_id",
    "packet",
    "decision",
    "group",
    "accession",
    "taxon",
    "form",
    "component_id",
    "extension685",
    "parent_verdict_14616",
    "owner",
    "route",
    "in_496",
    "appendix_a",
    "other_proteins_disposition",
    "family_observed",
    "function_observed",
    "membership_node",
    "membership_path",
    "subclass_outcome",
    "family_outcome",
    "role_outcome",
    "hold_reason",
    "missing_evidence",
    "human_approval",
    "accepted_gain",
    "rule_version",
)
EVIDENCE_RELATIVE = Path("reports/evidence/target-gold-v13")
OTHER_PROTEINS_RELATIVE = Path(
    "configs/reference/iuphar/v37-subclasses-offline/other-proteins.csv"
)
RF005C_REMAINING = "rf005c-remaining.csv"
RF002D_REVIEW = "rf002d-review.csv"
RF002E_REVIEW = "rf002e-review.csv"
RF001B_REVIEW = "rf001b-review.csv"
RF001B_VOCABULARY = "rf001b-vocabulary.csv"
RF005A_INDEPENDENT = "rf005a-independent.csv"
RF005A_OPERATIONAL = "rf005a-operational.csv"
OTHER_PROTEINS = "other-proteins.csv"
INPUT_SHA256 = {
    RF005C_REMAINING: (
        "b3501210932cb87052b4f086ad3fe5c49e17f4bf86584382c6b0011baf6e9521"  # pragma: allowlist secret
    ),
    RF002D_REVIEW: (
        "25c00fa6d9411cd85858cbe577279d665c27ab2a6794d679920afdd50e21598d"  # pragma: allowlist secret
    ),
    RF002E_REVIEW: (
        "895edb286c2a37ac56366e3be7d2fa7ee389c5b99c98970979373443481dcbf2"  # pragma: allowlist secret
    ),
    RF001B_REVIEW: (
        "da3c3afaaf96ad065a22a4a5372e1f7b9fb51b8d7fa9bd2c787fc45298eb99d5"  # pragma: allowlist secret
    ),
    RF001B_VOCABULARY: (
        "6297c4f37918991d4d05eaadcc7b62e25af6a5f712ac295386789f2cc6456cab"  # pragma: allowlist secret
    ),
    RF005A_INDEPENDENT: (
        "c43c977e70f3076d43259996355fff4a6466ff731be23f8e7fad560efe6ebf2c"  # pragma: allowlist secret
    ),
    RF005A_OPERATIONAL: (
        "dbb9e1ea644ff794389e9e345a4d6532edab2aae59416c3d98da6afc4f062ac0"  # pragma: allowlist secret
    ),
    OTHER_PROTEINS: (
        "70ce824c40a621107d83a4da98280eaba38ef2db3457635ecbe06a2d0f623f4a"  # pragma: allowlist secret
    ),
}
LEDGER_NAMES = {
    "FAMILY_ONLY": "rf006b-family-only-grounds.csv",
    "FUNCTION_ONLY": "rf006b-function-only-grounds.csv",
    "MEMBERSHIP_ONLY": "rf006b-membership-only-grounds.csv",
}
SUMMARY_NAME = "rf006b-other-protein-grounds.json"

# SHA-256 of UTF-8 target_id lines, LF after each, for the 536 cohort.
COHORT_SHA256 = "5fdee1afd0e0d67160b5474b2ba193b7628c2b1962f4af17fe8ffba0919964b6"  # pragma: allowlist secret


class GroundsRow(TypedDict):
    """One isolated HOLD row for the 536-target inventory."""

    target_id: str
    packet: str
    decision: str
    group: str
    accession: str
    taxon: str
    form: str
    component_id: str
    extension685: str
    parent_verdict_14616: str
    owner: str
    route: str
    in_496: str
    appendix_a: str
    other_proteins_disposition: str
    family_observed: str
    function_observed: str
    membership_node: str
    membership_path: str
    subclass_outcome: str
    family_outcome: str
    role_outcome: str
    hold_reason: str
    missing_evidence: str
    human_approval: str
    accepted_gain: str
    rule_version: str


def ids_digest(ids: Iterable[str]) -> str:
    """Return the canonical SHA-256 of sorted target IDs with trailing LF."""
    payload = "".join(f"{key}\n" for key in sorted(ids)).encode()
    return hashlib.sha256(payload).hexdigest()


def lf_digest(raw: bytes) -> str:
    """Hash file bytes after normalizing CRLF to LF."""
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def parse_table(raw: bytes) -> list[dict[str, str]]:
    """Parse a UTF-8 CSV table, accepting an optional BOM."""
    headers, records = read_csv_records(raw)
    if not headers:
        raise ValueError("CSV requires a header row")
    rows: list[dict[str, str]] = []
    for pos, row in enumerate(records, 2):
        if None in row or None in row.values():
            raise ValueError(f"malformed record {pos}")
        rows.append({key: row[key] for key in headers})
    return rows


def parse_csv(raw: bytes) -> list[dict[str, str]]:
    """Parse a UTF-8 CSV that is keyed by target_id."""
    rows = parse_table(raw)
    if not rows or "target_id" not in rows[0]:
        raise ValueError("CSV requires a target_id column")
    for pos, row in enumerate(rows, 2):
        if not (row.get("target_id") or "").strip():
            raise ValueError(f"malformed record {pos}")
    return rows


def index_unique(rows: Sequence[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
    """Index rows by target_id and reject duplicates."""
    indexed: dict[str, Mapping[str, str]] = {}
    for row in rows:
        key = row["target_id"]
        if key in indexed:
            raise ValueError(f"duplicate target_id {key}")
        indexed[key] = row
    return indexed


def select_single_basis_hold(
    remaining: Sequence[Mapping[str, str]],
) -> dict[str, list[Mapping[str, str]]]:
    """Select the three disjoint Other Protein Target HOLD groups."""
    selected: dict[str, list[Mapping[str, str]]] = {group: [] for _, group, _ in GROUPS}
    seen: set[str] = set()
    for row in remaining:
        if row.get("parent") != PARENT or row.get("outcome") != "HOLD":
            continue
        for packet, group, _field in GROUPS:
            if row.get("packet") == packet and row.get("decision") == group:
                key = row["target_id"]
                if key in seen:
                    raise ValueError(f"overlapping single-basis id {key}")
                seen.add(key)
                selected[group].append(row)
                break
    return selected


def select_pending_496(remaining: Sequence[Mapping[str, str]]) -> set[str]:
    """Return Other Protein Target IDs that remain PROPOSAL_PENDING."""
    return {
        row["target_id"]
        for row in remaining
        if row.get("parent") == PARENT and row.get("outcome") == "PROPOSAL_PENDING"
    }


def _review_identity(packet: str, review: Mapping[str, str]) -> tuple[str, str, str]:
    if packet == "rf001b":
        return (
            review.get("uniprot", ""),
            review.get("taxon", ""),
            review.get("component_id", ""),
        )
    return (
        review.get("accession", ""),
        review.get("taxonomy_id", ""),
        review.get("component_id", ""),
    )


def _hold_reason(
    target_id: str,
    group: str,
    *,
    extension685: str,
    parent_verdict: str,
) -> str:
    if target_id in NAMED_HOLD:
        return NAMED_HOLD[target_id]
    if extension685 == "1" and parent_verdict == "HOLD":
        return "PARENT_VERDICT_HOLD"
    if extension685 == "1" and parent_verdict == "SUPPORTED":
        return "PARENT_SUPPORTED_SUBCLASS_STILL_HOLD"
    return GROUP_HOLD[group]


def _owner_route(target_id: str, extension685: str) -> tuple[str, str]:
    if target_id == PROFILE_CONFLICT_ID:
        return "14681", "PROFILE_CONFLICT"
    if extension685 == "1":
        return "14616", "PARENT_FIRST"
    return "14682", "PRIMARY"


def _component_id(
    target_id: str,
    packet: str,
    review_component: str,
    *,
    accession: str,
    taxon: str,
    other_proteins: Mapping[str, Mapping[str, str]],
    independent: Mapping[str, Mapping[str, str]],
) -> str:
    if review_component:
        return review_component
    protein = other_proteins.get(target_id)
    if protein is not None:
        if protein.get("accession") != accession or protein.get("taxon") != taxon:
            raise ValueError(f"{target_id} other-proteins identity mismatch")
        return protein.get("component_id", "")
    verdict = independent.get(target_id)
    if verdict is not None:
        if verdict.get("accession") != accession or verdict.get("taxonomy_id") != taxon:
            raise ValueError(f"{target_id} independent identity mismatch")
        return verdict.get("component_id", "")
    if packet == "rf001b":
        raise ValueError(f"missing component_id for {target_id}")
    return ""


def _coalesce(*values: str | None) -> str:
    for value in values:
        if value:
            return value
    return ""


def _parent_verdict(
    target_id: str,
    extension: str,
    independent: Mapping[str, Mapping[str, str]],
) -> str:
    if extension != "1":
        return "NOT_IN_685"
    verdict_row = independent.get(target_id)
    if verdict_row is None:
        raise ValueError(f"missing #14616 parent verdict for {target_id}")
    return verdict_row.get("verdict") or "MISSING"


def _require_conflict_profile(
    target_id: str,
    operational: Mapping[str, Mapping[str, str]],
) -> None:
    if target_id != PROFILE_CONFLICT_ID:
        return
    conflict = operational.get(target_id)
    if conflict is None:
        raise ValueError("missing operational row for CHEMBL5291576")
    if conflict.get("operational") != "Enzyme" or conflict.get("gold_v13") != PARENT:
        raise ValueError("CHEMBL5291576 profile conflict is not the expected pair")


def _missing_evidence(
    review: Mapping[str, str],
    hold_reason: str,
    component_id: str,
) -> str:
    missing = _coalesce(
        review.get("limitation"), review.get("limitations"), hold_reason
    )
    if component_id:
        return missing
    return f"{missing} Component identity is not in the in-repo inputs."


def _inventory_row(
    packet: str,
    group: str,
    field: str,
    remaining_row: Mapping[str, str],
    *,
    ledger: Mapping[str, Mapping[str, str]],
    independent: Mapping[str, Mapping[str, str]],
    other_proteins: Mapping[str, Mapping[str, str]],
    operational: Mapping[str, Mapping[str, str]],
    pending: set[str],
) -> GroundsRow:
    target_id = remaining_row["target_id"]
    review = ledger.get(target_id)
    if review is None:
        raise ValueError(f"missing {packet} review for {target_id}")
    observed = _coalesce(
        review.get(field), review.get("decision"), review.get("ai_review")
    )
    if observed != group:
        raise ValueError(f"{target_id} review {observed!r} != {group}")
    accession, taxon, review_component = _review_identity(packet, review)
    form = _coalesce(review.get("protein"), review.get("name"))
    component_id = _component_id(
        target_id,
        packet,
        review_component,
        accession=accession,
        taxon=taxon,
        other_proteins=other_proteins,
        independent=independent,
    )
    extension = remaining_row.get("extension685", "0")
    parent_verdict = _parent_verdict(target_id, extension, independent)
    owner, route = _owner_route(target_id, extension)
    hold_reason = _hold_reason(
        target_id,
        group,
        extension685=extension,
        parent_verdict=parent_verdict,
    )
    family_observed = _coalesce(
        review.get("uniprot_family"), review.get("interpro_family")
    )
    function_observed = _coalesce(review.get("function_context"), review.get("claim"))
    _require_conflict_profile(target_id, operational)
    protein = other_proteins.get(target_id, {})
    return {
        "target_id": target_id,
        "packet": packet,
        "decision": group,
        "group": group,
        "accession": accession,
        "taxon": taxon,
        "form": form,
        "component_id": component_id,
        "extension685": extension,
        "parent_verdict_14616": parent_verdict,
        "owner": owner,
        "route": route,
        "in_496": "1" if target_id in pending else "0",
        "appendix_a": "BLOCKED",
        "other_proteins_disposition": protein.get("disposition", ""),
        "family_observed": family_observed,
        "function_observed": function_observed,
        "membership_node": review.get("raw_node", ""),
        "membership_path": review.get("raw_path", ""),
        "subclass_outcome": "HOLD",
        "family_outcome": "OBSERVED_ONLY" if family_observed else "NONE",
        "role_outcome": "UNCONFIRMED" if function_observed else "NONE",
        "hold_reason": hold_reason,
        "missing_evidence": _missing_evidence(review, hold_reason, component_id),
        "human_approval": _coalesce(
            review.get("human_approval"), review.get("human_verdict")
        ),
        "accepted_gain": "0",
        "rule_version": RULE_VERSION,
    }


def _assert_cohort(rows: Sequence[GroundsRow], pending: set[str]) -> None:
    if (
        len(rows) != 536
        or ids_digest(row["target_id"] for row in rows) != COHORT_SHA256
    ):
        raise ValueError("536 cohort digest mismatch")
    cohort = {row["target_id"] for row in rows}
    if pending.intersection(cohort):
        raise ValueError("536 HOLD cohort must stay disjoint from the 496 proposals")
    if set(HISTORICAL_OTHER_PROTEIN_IDS).intersection(cohort):
        raise ValueError("historical reviewed_other_family IDs are outside this cohort")
    if any(row["human_approval"] for row in rows):
        raise ValueError("inventory-first slice cannot carry human approval")
    if any(
        row["subclass_outcome"] != "HOLD" or row["accepted_gain"] != "0" for row in rows
    ):
        raise ValueError("inventory-first slice must keep HOLD and zero gain")


def build_inventory(
    remaining: Sequence[Mapping[str, str]],
    reviews: Mapping[str, Mapping[str, Mapping[str, str]]],
    independent: Mapping[str, Mapping[str, str]],
    other_proteins: Mapping[str, Mapping[str, str]],
    pending_496: Iterable[str],
    operational: Mapping[str, Mapping[str, str]] | None = None,
) -> list[GroundsRow]:
    """Build the isolated 536-row inventory. Every subclass outcome stays HOLD."""
    selected = select_single_basis_hold(remaining)
    pending = set(pending_496)
    operational = operational or {}
    rows = [
        _inventory_row(
            packet,
            group,
            field,
            remaining_row,
            ledger=reviews[packet],
            independent=independent,
            other_proteins=other_proteins,
            operational=operational,
            pending=pending,
        )
        for packet, group, field in GROUPS
        for remaining_row in selected[group]
    ]
    rows.sort(key=lambda row: row["target_id"])
    _assert_cohort(rows, pending)
    return rows


def split_ledgers(rows: Sequence[GroundsRow]) -> dict[str, list[GroundsRow]]:
    """Split the inventory into the three issue ledgers."""
    ledgers = {group: [] for _, group, _ in GROUPS}
    for row in rows:
        ledgers[row["group"]].append(row)
    return ledgers


def render_csv(rows: Sequence[Mapping[str, str]]) -> bytes:
    """Serialize rows with a stable column order and LF endings."""
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(LEDGER_FIELDS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: row[field] for field in LEDGER_FIELDS})
    return buffer.getvalue().encode()


def summarize(rows: Sequence[GroundsRow]) -> dict[str, object]:
    """Return the isolated inventory summary for #14682."""
    ledgers = split_ledgers(rows)
    owners = {"14682": 0, "14616": 0, "14681": 0}
    parent_verdicts = {"HOLD": 0, "SUPPORTED": 0, "NOT_IN_685": 0}
    for row in rows:
        owners[row["owner"]] += 1
        parent_verdicts[row["parent_verdict_14616"]] = (
            parent_verdicts.get(row["parent_verdict_14616"], 0) + 1
        )
    return {
        "issue": 14682,
        "rule_version": RULE_VERSION,
        "cohort": 536,
        "family_only": len(ledgers["FAMILY_ONLY"]),
        "function_only": len(ledgers["FUNCTION_ONLY"]),
        "membership_only": len(ledgers["MEMBERSHIP_ONLY"]),
        "ids_sha256": ids_digest(row["target_id"] for row in rows),
        "primary_449": sum(1 for row in rows if row["route"] == "PRIMARY"),
        "parent_or_conflict_87": sum(1 for row in rows if row["route"] != "PRIMARY"),
        "owners": owners,
        "parent_verdicts_14616": parent_verdicts,
        "intersection_496": sum(1 for row in rows if row["in_496"] == "1"),
        "pending_496": 496,
        "appendix_a": "BLOCKED",
        "accepted_subclass": 0,
        "accepted_gain": 0,
        "production_writes": 0,
        "historical_reviewed_other_family": list(HISTORICAL_OTHER_PROTEIN_IDS),
        "input_sha256": dict(INPUT_SHA256),
        "named_controls": {
            key: next(row["hold_reason"] for row in rows if row["target_id"] == key)
            for key in NAMED_HOLD
        },
        "missing_component_ids": [
            row["target_id"] for row in rows if not row["component_id"]
        ],
    }


def isolated_grounds_decision(
    row: Mapping[str, str],
    *,
    accession: str,
    taxon: str,
    form: str,
    component_id: str,
    source: str,
    parent: str | None,
) -> str:
    """Refuse identity substitutions; otherwise keep the isolated HOLD."""
    if (
        accession != row["accession"]
        or taxon != row["taxon"]
        or form != row["form"]
        or component_id != row["component_id"]
        or source != RULE_VERSION
        or parent != PARENT
        or row["target_id"] == PARENT_UNCONFIRMED_ID
    ):
        return "REFUSED"
    return "HOLD"


CONTROL_PROFILE = "rf006b-isolated-v1"


@dataclass(frozen=True)
class ControlRule:
    """An isolated test approval. This type has no production writer."""

    target_id: str
    accession: str
    taxon: str
    component_id: str
    form: str
    source_ref: str
    function_ref: str
    label: str
    profile: str = CONTROL_PROFILE


def project_control(row: Mapping[str, str], rule: ControlRule) -> dict[str, str] | None:
    """Exercise local refinements without promoting HOLDs or editing official fields."""
    if rule.profile != CONTROL_PROFILE or rule.target_id != row.get("target_id"):
        return None
    if rule.target_id == PROFILE_CONFLICT_ID or not rule.target_id.strip():
        return None
    if not all(
        row.get(key, "").strip()
        for key in ("component_id", "accession", "taxon", "form")
    ):
        return None
    if row.get("owner") != "14682" or row.get("rule_version") != RULE_VERSION:
        return None
    if (
        not rule.label.strip()
        or not rule.source_ref.strip()
        or not rule.function_ref.strip()
    ):
        return None
    if (
        row.get("source_ref") != rule.source_ref
        or row.get("function_ref") != rule.function_ref
    ):
        return None
    if row.get("parent_confirmed") != "1" or row.get("function_applicable") != "1":
        return None
    verdict = isolated_grounds_decision(
        row,
        accession=rule.accession,
        taxon=rule.taxon,
        form=rule.form,
        component_id=rule.component_id,
        source=row["rule_version"],
        parent=row.get("parent"),
    )
    if verdict != "HOLD":
        return None
    return {
        **row,
        "control_profile": CONTROL_PROFILE,
        "control_subclass": rule.label,
        "accepted_gain": "0",
    }


def dumps_summary(summary: Mapping[str, object]) -> bytes:
    """Serialize the summary with stable key order."""
    return (json.dumps(summary, indent=2, sort_keys=True) + "\n").encode()


def atomic_write(path: Path, payload: bytes) -> None:
    """Write bytes through a sibling temporary file and replace."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)


def _checked_bytes(path: Path, digest_key: str) -> bytes:
    raw = path.read_bytes()
    if lf_digest(raw) != INPUT_SHA256[digest_key]:
        raise ValueError(f"{path.name} digest mismatch")
    return raw


def _checked_csv(path: Path, digest_key: str) -> list[dict[str, str]]:
    return parse_csv(_checked_bytes(path, digest_key))


def load_repository_inputs(repo_root: Path) -> dict[str, object]:
    """Load and hash-check the in-repo inputs for the isolated inventory."""
    evidence = repo_root / EVIDENCE_RELATIVE
    remaining = _checked_csv(evidence / RF005C_REMAINING, RF005C_REMAINING)
    reviews = {
        "rf002d": index_unique(_checked_csv(evidence / RF002D_REVIEW, RF002D_REVIEW)),
        "rf002e": index_unique(_checked_csv(evidence / RF002E_REVIEW, RF002E_REVIEW)),
        "rf001b": index_unique(_checked_csv(evidence / RF001B_REVIEW, RF001B_REVIEW)),
    }
    vocabulary = parse_table(
        _checked_bytes(evidence / RF001B_VOCABULARY, RF001B_VOCABULARY)
    )
    independent = index_unique(
        _checked_csv(evidence / RF005A_INDEPENDENT, RF005A_INDEPENDENT)
    )
    operational = index_unique(
        _checked_csv(evidence / RF005A_OPERATIONAL, RF005A_OPERATIONAL)
    )
    other_proteins = index_unique(
        _checked_csv(repo_root / OTHER_PROTEINS_RELATIVE, OTHER_PROTEINS)
    )
    return {
        "remaining": remaining,
        "reviews": reviews,
        "vocabulary": vocabulary,
        "independent": independent,
        "operational": operational,
        "other_proteins": other_proteins,
        "pending_496": select_pending_496(remaining),
    }


def build_repository_inventory(repo_root: Path) -> list[GroundsRow]:
    """Build the isolated inventory from the checked repository inputs."""
    inputs = load_repository_inputs(repo_root)
    remaining = inputs["remaining"]
    reviews = inputs["reviews"]
    independent = inputs["independent"]
    other_proteins = inputs["other_proteins"]
    pending = inputs["pending_496"]
    operational = inputs["operational"]
    if not isinstance(remaining, list):
        raise TypeError("remaining inputs must be a list")
    if not isinstance(reviews, dict):
        raise TypeError("review inputs must be a mapping")
    if not isinstance(independent, dict):
        raise TypeError("independent inputs must be a mapping")
    if not isinstance(other_proteins, dict):
        raise TypeError("other-proteins inputs must be a mapping")
    if not isinstance(pending, set):
        raise TypeError("pending 496 inputs must be a set")
    if not isinstance(operational, dict):
        raise TypeError("operational inputs must be a mapping")
    return build_inventory(
        remaining,
        reviews,
        independent,
        other_proteins,
        pending,
        operational,
    )


def write_published_inventory(repo_root: Path) -> dict[str, object]:
    """Write the three isolated ledgers and the summary JSON."""
    rows = build_repository_inventory(repo_root)
    evidence = repo_root / EVIDENCE_RELATIVE
    ledgers = split_ledgers(rows)
    for group, filename in LEDGER_NAMES.items():
        atomic_write(evidence / filename, render_csv(ledgers[group]))
    summary = summarize(rows)
    atomic_write(evidence / SUMMARY_NAME, dumps_summary(summary))
    return summary
