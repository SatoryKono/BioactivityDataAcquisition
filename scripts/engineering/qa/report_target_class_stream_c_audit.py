"""Generate the Stream C target-class audit registries.

Scopes:
    c1        #14681 class conflicts and parent switches
    c2        #14682 Other Protein Target subclass evidence cohorts
    c3        #14684 cross-species donor, pair and recipient cohorts
    coverage  #14669 concrete-subclass coverage and the residual ledger

The generator never mutates Delta and never writes to the active tables. It
reads the pinned Gold v13 snapshot only to resolve the conflict membership
that the tracked residual ledger cannot express.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from bioetl.infrastructure.audit import stream_c_class_audit as audit

GOLD_TABLE_ID = "1ae0e175-045e-418f-b537-e6623be4aabb"
GOLD_VERSION = 13
SILVER_TABLE_ID = "74b18345-f598-419c-8141-e64b8d434076"
SILVER_VERSION = 24
EVIDENCE_RELATIVE = Path("reports/evidence/target-gold-v13")
PINNED_GOLD_V13_UNAVAILABLE = "pinned Gold v13 snapshot is not available"
RF003B_PAIRS_CSV = "rf003b-pairs.csv"
RF005A_OPERATIONAL_CSV = "rf005a-operational.csv"
RF005C_REMAINING_CSV = "rf005c-remaining.csv"
RF005C_COVERAGE_JSON = "rf005c-coverage.json"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _write_csv(
    path: Path, fieldnames: Sequence[str], rows: Iterable[dict[str, Any]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(fieldnames), lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def _snapshot_paths(gold_root: Path | None) -> tuple[Path | None, Path | None]:
    if gold_root is None:
        return None, None
    return (
        gold_root / "gold" / "chembl" / "target",
        gold_root / "silver" / "chembl" / "target",
    )


def _component_form(row: Mapping[str, Any]) -> str:
    """Return the processed component form without duplicating the payload."""
    raw = row.get("target_components")
    if raw:
        try:
            parsed = json.loads(str(raw))
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            form = parsed.get("component_description")
            if form:
                return str(form)
    descriptions = row.get("component_descriptions")
    if descriptions:
        return "|".join(str(item) for item in json.loads(str(descriptions)))
    return ""


def build_conflict_registry(
    evidence_dir: Path,
    gold_root: Path | None,
) -> dict[str, Any]:
    """Build the #14681 conflict and parent-switch registries."""
    from bioetl.infrastructure.audit.gold_v13_audit import load_snapshot

    operational = _read_csv(evidence_dir / RF005A_OPERATIONAL_CSV)
    gaps = _read_csv(evidence_dir / RF005C_REMAINING_CSV)
    switches = audit.parent_switch_cohort(operational)
    gold_path, _ = _snapshot_paths(gold_root)
    if gold_path is None or not gold_path.exists():
        return {
            "artifact": "bioetl_stream_c_class_conflict_registry",
            "version": "1.0.0",
            "issue": 14681,
            "status": "BLOCKED",
            "reason": PINNED_GOLD_V13_UNAVAILABLE,
            "parent_switches": switches,
        }
    gold = load_snapshot(gold_path, GOLD_VERSION, GOLD_TABLE_ID)
    conflicts = audit.conflict_cohort(gold.values(), gaps)
    rows: list[dict[str, Any]] = []
    for group, ids in (
        ("FILLED_CONFLICT", conflicts["filled_ids"]),
        ("RESIDUAL_CONFLICT", conflicts["residual_ids"]),
    ):
        for target_id in ids:
            row = gold[target_id]
            rows.append(
                {
                    "target_id": target_id,
                    "group": group,
                    "effective_class": row.get("effective_class"),
                    "effective_subclasses": row.get("effective_subclasses"),
                    "effective_source": row.get("effective_source"),
                    "iuphar_class": row.get("iuphar_class"),
                    "iuphar_subclasses": row.get("iuphar_subclasses"),
                    "local_class": row.get("local_class"),
                    "local_subclasses": row.get("local_subclasses"),
                    "local_rule_ids": row.get("local_rule_ids"),
                    "conflict_codes": "|".join(conflicts["codes"][target_id]),
                    "decision_status": row.get("decision_status"),
                    "target_subclass_status": row.get("target_subclass_status"),
                    "primary_component_id": row.get("primary_component_id"),
                    "component_accessions": row.get("component_accessions"),
                    "taxonomy_id": row.get("taxonomy_id"),
                    "component_form": _component_form(row),
                }
            )
    intersection = sorted(set(conflicts["filled_ids"]) & set(switches["ids"]))
    return {
        "artifact": "bioetl_stream_c_class_conflict_registry",
        "version": "1.0.0",
        "issue": 14681,
        "status": "VERIFIED",
        "baseline": {
            "gold_delta_id": GOLD_TABLE_ID,
            "gold_version": GOLD_VERSION,
            "silver_delta_id": SILVER_TABLE_ID,
            "silver_version": SILVER_VERSION,
        },
        "inputs_sha256": {
            RF005A_OPERATIONAL_CSV: _sha256_file(evidence_dir / RF005A_OPERATIONAL_CSV),
            RF005C_REMAINING_CSV: _sha256_file(evidence_dir / RF005C_REMAINING_CSV),
        },
        "parent_switches": switches,
        "conflicts": {
            "total": conflicts["total"],
            "filled": conflicts["filled"],
            "residual": conflicts["residual"],
            "filled_ids_sha256": conflicts["filled_ids_sha256"],
            "residual_ids_sha256": conflicts["residual_ids_sha256"],
            "filled_parents": conflicts["filled_parents"],
        },
        "parent_switch_intersection": intersection,
        "rows": rows,
    }


def build_other_protein_registry(evidence_dir: Path) -> dict[str, Any]:
    """Build the #14682 Other Protein Target evidence cohorts."""
    gaps = _read_csv(evidence_dir / RF005C_REMAINING_CSV)
    cohort = audit.other_protein_subclass_cohort(gaps)
    membership = {key: set(values) for key, values in cohort["groups"].items()}
    rows: list[dict[str, Any]] = []
    for row in gaps:
        target_id = row.get("target_id", "")
        groups = [name for name, ids in membership.items() if target_id in ids]
        if not groups:
            continue
        rows.append(
            {
                "target_id": target_id,
                "group": "|".join(sorted(groups)),
                "parent": row.get("parent"),
                "decision": row.get("decision"),
                "outcome": row.get("outcome"),
                "reason_id": row.get("reason_id"),
                "packet": row.get("packet"),
                "proposed_only": row.get("proposed_only"),
                "owner_parent_conflict": row.get("owner_parent_conflict"),
                "gold_conflict": row.get("gold_conflict"),
                "extension685": row.get("extension685"),
                "review_status": "HOLD",
            }
        )
    return {
        "artifact": "bioetl_stream_c_other_protein_registry",
        "version": "1.0.0",
        "issue": 14682,
        "status": "INVENTORIED",
        "inputs_sha256": {
            RF005C_REMAINING_CSV: _sha256_file(evidence_dir / RF005C_REMAINING_CSV),
        },
        "groups": {name: len(values) for name, values in cohort["groups"].items()},
        "groups_sha256": cohort["groups_sha256"],
        "total": cohort["total"],
        "ids_sha256": cohort["ids_sha256"],
        "extension_685": len(cohort["extension_685"]),
        "owner_parent_conflict": len(cohort["owner_parent_conflict"]),
        "proposed_only": len(cohort["proposed_only"]),
        "rows": rows,
    }


def build_orthology_registry(evidence_dir: Path) -> dict[str, Any]:
    """Build the #14684 donor, pair and recipient cohorts."""
    pairs = _read_csv(evidence_dir / RF003B_PAIRS_CSV)
    gaps = _read_csv(evidence_dir / RF005C_REMAINING_CSV)
    cohort = audit.orthology_cohort(pairs, gaps)
    outcomes = {row.get("target_id", ""): row.get("outcome", "") for row in gaps}
    rows = [
        {
            "target_id": row.get("target_id"),
            "matched_id": row.get("matched_id"),
            "recipient_outcome": outcomes.get(row.get("target_id", ""), "ABSENT"),
            "matched_class": row.get("matched_class"),
            "matched_subclass": row.get("matched_subclass"),
            "matched_status": row.get("matched_status"),
            "donor_l1_source": row.get("donor_l1_source"),
            "donor_l2_status": row.get("donor_l2_status"),
            "donor_iuphar_id": row.get("donor_iuphar_id"),
            "donor_taxon": row.get("donor_taxon"),
            "donor_kb_taxon": row.get("donor_kb_taxon"),
            "donor_entry_version": row.get("donor_entry_version"),
            "donor_evidence_sha256": row.get("donor_evidence_sha256"),
            "accession": row.get("accession"),
            "taxonomy_id": row.get("taxonomy_id"),
            "matched_accession": row.get("matched_accession"),
            "matched_organism": row.get("matched_organism"),
            "one2one": row.get("one2one"),
            "compara": row.get("compara"),
            "same_family": row.get("same_family"),
            "acceptor_go_not": row.get("acceptor_go_not"),
            "transfer": row.get("transfer"),
            "review_status": "HOLD",
        }
        for row in pairs
    ]
    return {
        "artifact": "bioetl_stream_c_orthology_registry",
        "version": "1.0.0",
        "issue": 14684,
        "status": "INVENTORIED",
        "inputs_sha256": {
            RF003B_PAIRS_CSV: _sha256_file(evidence_dir / RF003B_PAIRS_CSV),
            RF005C_REMAINING_CSV: _sha256_file(evidence_dir / RF005C_REMAINING_CSV),
        },
        "pairs": cohort["pairs"],
        "donors": cohort["donors"],
        "recipients": cohort["recipients"],
        "donor_sources": cohort["donor_sources"],
        "donor_subclass": cohort["donor_subclass"],
        "recipient_outcomes": cohort["recipient_outcomes"],
        "transfer_allowed": cohort["transfer_allowed"],
        "rows": rows,
    }


def _primary_cause(row: dict[str, str]) -> str:
    """Assign exactly one primary cause to a residual target."""
    if row.get("gold_conflict") == "1":
        return "GOLD_CONFLICT"
    if row.get("owner_parent_conflict") == "1":
        return "OWNER_PARENT_CONFLICT"
    if row.get("parent") in ("NULL", ""):
        return "MISSING_PARENT"
    if row.get("proposed_only"):
        return "PROPOSAL_PENDING"
    decision = row.get("decision", "")
    if decision in ("FAMILY_ONLY", "FUNCTION_ONLY", "MEMBERSHIP_ONLY"):
        return f"SINGLE_BASIS_{decision}"
    if row.get("decision") == "NO_VALIDATED_MAPPING":
        return "NO_VALIDATED_MAPPING"
    if row.get("outcome") == "NAME_EXCLUDED":
        return "NAME_EXCLUDED"
    if row.get("outcome") == "HYPOTHESIS_REJECTED":
        return "HYPOTHESIS_REJECTED"
    if row.get("outcome") == "RESEARCH_ONLY":
        return "RESEARCH_ONLY"
    return "EVIDENCE_HOLD"


ROLE_ONLY_LABELS = (
    "Regulatory enzyme subunit",
    "Enzyme inhibitor",
    "Enzyme cofactor",
    "Enzyme-associated protein",
)


def _role_only_sensitivity(gold_root: Path | None) -> dict[str, Any]:
    """Count targets whose only concrete label is a role, not a subclass."""
    if gold_root is None:
        return {
            "status": "BLOCKED",
            "reason": PINNED_GOLD_V13_UNAVAILABLE,
        }
    from bioetl.infrastructure.audit.gold_v13_audit import load_snapshot, tier
    from bioetl.infrastructure.audit.stream_c_class_audit import labels_from_json

    gold_path = gold_root / "gold" / "chembl" / "target"
    if not gold_path.exists():
        return {
            "status": "BLOCKED",
            "reason": PINNED_GOLD_V13_UNAVAILABLE,
        }
    gold = load_snapshot(gold_path, GOLD_VERSION, GOLD_TABLE_ID)
    concrete = 0
    role_only: list[str] = []
    for target_id, row in gold.items():
        if tier(row) != "specific":
            continue
        concrete += 1
        labels = [
            label
            for label in labels_from_json(row.get("effective_subclasses"))
            if label != "Other protein targets" and not label.startswith("Unresolved ")
        ]
        if labels and all(label in ROLE_ONLY_LABELS for label in labels):
            role_only.append(target_id)
    return {
        "status": "MEASURED",
        "concrete": concrete,
        "role_only": len(role_only),
        "concrete_excluding_role_only": concrete - len(role_only),
        "role_only_ids": sorted(role_only),
    }


def _approval_registry(path: Path) -> tuple[set[str], str]:
    """Bind the selected IDs and their checksum to a single input snapshot."""
    data = path.read_bytes()
    seen: set[str] = set()
    approved: set[str] = set()
    with io.StringIO(data.decode("utf-8-sig"), newline="") as stream:
        for row in csv.DictReader(stream, strict=True):
            target = (row.get("target_id") or "").strip()
            if not target or target in seen:
                raise ValueError("missing or duplicate target_id in approval registry")
            seen.add(target)
            if (row.get("approved") or "").strip():
                approved.add(target)
    if not approved:
        raise ValueError("empty approval registry")
    return approved, hashlib.sha256(data).hexdigest()


def build_coverage_registry(
    evidence_dir: Path,
    *,
    approvals: Path | None = None,
    gold_root: Path | None = None,
) -> dict[str, Any]:
    """Build the #14669 residual ledger and the coverage arithmetic."""
    if approvals is None or not approvals.is_file():
        return {"status": "BLOCKED", "reason": "coverage requires --approvals"}
    try:
        approval_ids, approval_sha = _approval_registry(approvals)
    except (ValueError, csv.Error, OSError) as exc:
        return {"status": "BLOCKED", "reason": str(exc)}
    report = json.loads((evidence_dir / RF005C_COVERAGE_JSON).read_bytes())
    gaps = _read_csv(evidence_dir / RF005C_REMAINING_CSV)
    total = int(report["totals"]["n"])
    current = int(report["totals"]["current"])
    coverage = audit.concrete_coverage(
        {}, allowed=(), denominator=total, minimum=audit.MIN_CONCRETE
    )
    coverage["concrete"] = current
    coverage["non_concrete"] = total - current
    coverage["met"] = 10 * current >= 9 * total
    coverage["numerator"] = 10 * current
    coverage["required_numerator"] = 9 * total
    coverage["shortfall"] = max(0, audit.MIN_CONCRETE - current)
    reasons: dict[str, int] = {}
    parents: dict[str, int] = {}
    for row in gaps:
        reasons[row.get("reason_id", "")] = reasons.get(row.get("reason_id", ""), 0) + 1
        parent = row.get("parent", "")
        parents[parent] = parents.get(parent, 0) + 1
    if not approval_ids.issubset({row["target_id"] for row in gaps}):
        return {"status": "BLOCKED", "reason": "approval outside the residual cohort"}
    proposed_ids = {
        row.get("target_id", "") for row in gaps if row.get("proposed_only")
    }
    single_basis = {
        row.get("target_id", "")
        for row in gaps
        if row.get("decision") in ("FAMILY_ONLY", "FUNCTION_ONLY", "MEMBERSHIP_ONLY")
    }
    other_protein_scope = {
        row.get("target_id", "")
        for row in gaps
        if row.get("decision") in ("FAMILY_ONLY", "FUNCTION_ONLY", "MEMBERSHIP_ONLY")
        and row.get("parent") == "Other Protein Target"
        and row.get("outcome") == "HOLD"
    }
    pair_ids = {
        row.get("target_id", "") for row in _read_csv(evidence_dir / RF003B_PAIRS_CSV)
    }
    methods = {
        "approval_registry": {
            "candidates": len(approval_ids),
            "source": approvals.name,
            "source_sha256": approval_sha,
            "protocol": "#14615, #14617, #14626",
            "status": "QUALIFICATION_PENDING",
        },
        "residual_proposals": {
            "candidates": len(proposed_ids),
            "protocol": "#14652, #14653",
            "status": "QUALIFICATION_PENDING",
        },
        "other_protein_research": {
            "candidates": len(single_basis),
            "issue_14682_scope": len(other_protein_scope),
            "protocol": "#14682",
            "status": "RESEARCH_ONLY",
        },
        "orthology_research": {
            "candidates": len(pair_ids),
            "protocol": "#14684",
            "status": "RESEARCH_ONLY",
        },
    }
    union = approval_ids | proposed_ids | single_basis | pair_ids
    rows_out: list[dict[str, Any]] = []
    for row in gaps:
        target_id = row.get("target_id", "")
        membership = [
            name
            for name, members in (
                ("approval_registry", approval_ids),
                ("residual_proposals", proposed_ids),
                ("other_protein_research", single_basis),
                ("orthology_research", pair_ids),
            )
            if target_id in members
        ]
        rows_out.append(
            {
                "target_id": target_id,
                "parent": row.get("parent"),
                "gold_tier": row.get("gold_tier"),
                "packet": row.get("packet"),
                "decision": row.get("decision"),
                "outcome": row.get("outcome"),
                "reason_id": row.get("reason_id"),
                "primary_cause": _primary_cause(row),
                "proposed_only": row.get("proposed_only"),
                "gold_conflict": row.get("gold_conflict"),
                "owner_parent_conflict": row.get("owner_parent_conflict"),
                "extension685": row.get("extension685"),
                "method_membership": "|".join(membership),
            }
        )
    causes: dict[str, int] = {}
    for row in rows_out:
        causes[row["primary_cause"]] = causes.get(row["primary_cause"], 0) + 1
    ceiling = coverage["concrete"] + len(union)
    return {
        "artifact": "bioetl_stream_c_coverage_registry",
        "version": "1.0.0",
        "issue": 14669,
        "status": "MEASURED",
        "inputs_sha256": {
            RF005C_COVERAGE_JSON: _sha256_file(evidence_dir / RF005C_COVERAGE_JSON),
            RF005C_REMAINING_CSV: _sha256_file(evidence_dir / RF005C_REMAINING_CSV),
        },
        "coverage": coverage,
        "residual_total": len(gaps),
        "residual_by_parent": dict(sorted(parents.items())),
        "residual_reasons": dict(sorted(reasons.items())),
        "residual_by_primary_cause": dict(sorted(causes.items())),
        "methods": methods,
        "method_union": len(union),
        "ceiling_if_every_method_lands": ceiling,
        "ceiling_coverage": round(ceiling / coverage["denominator"], 6),
        "shortfall_to_threshold": max(0, coverage["minimum"] - ceiling),
        "role_sensitivity": _role_only_sensitivity(gold_root),
        "rows": rows_out,
    }


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scope",
        action="append",
        choices=("c1", "c2", "c3", "coverage"),
        help="registry scope to build; repeatable",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=EVIDENCE_RELATIVE,
        help="directory holding the pinned RF-005c evidence",
    )
    parser.add_argument(
        "--gold-root",
        type=Path,
        default=None,
        help="root holding gold/chembl/target and silver/chembl/target",
    )
    parser.add_argument(
        "--approvals",
        type=Path,
        default=None,
        help="approval registry CSV used for the coverage method union",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="output directory; defaults to the evidence directory",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    scopes = args.scope or ["c1", "c2", "c3", "coverage"]
    evidence_dir: Path = args.evidence_dir
    out_dir: Path = args.out_dir or evidence_dir
    builders: dict[str, tuple[str, Callable[[], dict[str, Any]]]] = {
        "c1": (
            "rf006a-class-conflict-registry",
            lambda: build_conflict_registry(evidence_dir, args.gold_root),
        ),
        "c2": (
            "rf006b-other-protein-registry",
            lambda: build_other_protein_registry(evidence_dir),
        ),
        "c3": (
            "rf006c-orthology-registry",
            lambda: build_orthology_registry(evidence_dir),
        ),
        "coverage": (
            "rf006d-coverage-residual",
            lambda: build_coverage_registry(
                evidence_dir, approvals=args.approvals, gold_root=args.gold_root
            ),
        ),
    }
    # A blocked scope must leave every previously published registry intact.
    prepared = []
    for scope in scopes:
        name, builder = builders[scope]
        payload = builder()
        if payload["status"] == "BLOCKED":
            print(f"{scope}: BLOCKED: {payload['reason']}", file=sys.stderr)
            return 1
        prepared.append((scope, name, payload))
    for scope, name, payload in prepared:
        rows = payload.pop("rows", [])
        if rows:
            _write_csv(
                out_dir / f"{name}.csv",
                list(rows[0].keys()),
                rows,
            )
        _write_json(out_dir / f"{name}.json", payload)
        sys.stdout.write(f"{scope}: {payload.get('status')} -> {name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
