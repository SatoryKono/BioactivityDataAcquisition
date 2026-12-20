"""RF-105. Inventory 86 GPCR agreements without admitting assignments."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_registry import (
    load_reviewed_subclass_registry,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_types import ReviewDecision

_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = _ROOT / "reports/evidence/target-gold-v13"
REGISTRY = _ROOT / "configs/reference/iuphar/reviewed-subclasses/v1"
GTOPDB = _ROOT / "configs/reference/iuphar/2026.3.1/targets.json"
CANONICAL = "G protein-coupled receptors"
ALIAS = "GPCR"
BATCH44_SHA = "abb94bced21d92177f4ce7c8fd8d62e50adfa49cf8a2f146ee7d3cb022c8396f"  # pragma: allowlist secret
REMAINING_SHA = "b3501210932cb87052b4f086ad3fe5c49e17f4bf86584382c6b0011baf6e9521"  # pragma: allowlist secret
RF001A_SHA = "569c0da7f933c81c1823060cfd40ed4ac7a6ac4fb39c80d667d601655cdec6a8"  # pragma: allowlist secret
RF003B_SHA = "bdc1a05d03348fccc59b9f27040893c369e9c8aba42b34c20f3763a8ea55a768"  # pragma: allowlist secret
CHEMBL4892 = "CHEMBL4892"
REMAINING_CSV = "rf005c-remaining.csv"
RF001A_CSV = "rf001a-review.csv"
RF003B_CSV = "rf003b-review.csv"
NUCLEAR_RECEPTOR_LABEL = '["Nuclear receptor"]'
Row = Mapping[str, str]
_SUBSTITUTIONS = (
    '["G protein-coupled receptors"]',
    '["GPCR"]',
    '["Hydrolase"]',
    '["G protein-coupled receptor ligand"]',
    NUCLEAR_RECEPTOR_LABEL,
)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ids_sha(ids: Iterable[str]) -> str:
    payload = "".join(f"{key}\n" for key in sorted(ids))
    return hashlib.sha256(payload.encode()).hexdigest()


def _read(path: Path, expected: str) -> list[dict[str, str]]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"input SHA mismatch: {path.name}")
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))


def _index(rows: Iterable[Row]) -> dict[str, Row]:
    result: dict[str, Row] = {}
    for row in rows:
        key = row["target_id"]
        if not key or key in result:
            raise ValueError("duplicate or empty target")
        result[key] = row
    return result


def _ledger_row(target_id: str, rf001a: dict[str, Row], rf003b: dict[str, Row]) -> Row:
    if target_id in rf001a:
        return rf001a[target_id]
    if target_id in rf003b:
        return rf003b[target_id]
    raise ValueError(f"missing ledger row: {target_id}")


def _identity(ledger: Row) -> dict[str, str]:
    taxon = ledger.get("taxon") or ledger.get("taxonomy_id") or ""
    organism = ledger.get("organism") or ""
    accession = ledger.get("accession") or ""
    component = ledger.get("component_id") or ""
    if not (taxon and organism and accession and component):
        raise ValueError(f"incomplete identity: {ledger.get('target_id')}")
    return {
        "taxon": taxon,
        "organism": organism,
        "accession": accession,
        "component_id": component,
        "protein": ledger.get("protein") or ledger.get("name") or "",
    }


def research_batch44(evidence: Path = EVIDENCE) -> list[dict[str, str]]:
    """Return the 44 remaining Receptor proposals with the canonical GPCR label."""
    remaining = _index(_read(evidence / REMAINING_CSV, REMAINING_SHA))
    rf001a = _index(_read(evidence / RF001A_CSV, RF001A_SHA))
    rf003b = _index(_read(evidence / RF003B_CSV, RF003B_SHA))
    if any(row["proposed_only"] == ALIAS for row in remaining.values()):
        raise ValueError("remaining abbreviation drift")
    selected = [
        row
        for row in remaining.values()
        if row["parent"] == "Receptor" and row["proposed_only"] == CANONICAL
    ]
    ids = [row["target_id"] for row in selected]
    if len(selected) != 44 or len(set(ids)) != 44 or _ids_sha(ids) != BATCH44_SHA:
        raise ValueError("research batch 44 drift")
    cases: list[dict[str, str]] = []
    for row in sorted(selected, key=lambda item: item["target_id"]):
        ledger = _ledger_row(row["target_id"], rf001a, rf003b)
        identity = _identity(ledger)
        proposed = ledger.get("proposed") or ledger.get("proposed_local_subclass") or ""
        if proposed != CANONICAL:
            raise ValueError(f"batch 44 label drift: {row['target_id']}")
        cases.append(
            {
                "target_id": row["target_id"],
                "research_packet": row["packet"],
                "parent": row["parent"],
                "source_label": CANONICAL,
                "canonical_label": CANONICAL,
                "ledger_decision": row["decision"],
                "reason_id": row["reason_id"],
                "review_conflict": row["review_conflict"],
                "gold_tier": row["gold_tier"],
                **identity,
                "write_allowed": "0",
                "verdict": "HOLD",
                "refusal_reason": "PENDING_INDEPENDENT_REVIEW",
            }
        )
    return cases


def _gtopdb_facts(path: Path = GTOPDB) -> dict[str, Any]:
    records = json.loads(path.read_text(encoding="utf-8"))
    bovine = [
        item
        for item in records
        if "P18130" in (item.get("uniprotIds") or [])
        or (
            str(item.get("taxonId")) == "9913"
            and item.get("geneSymbol") in {"ADRA1A", "ADRA1C"}
        )
    ]
    human = next(item for item in records if str(item.get("targetId")) == "22")
    if (
        bovine
        or human.get("uniprotIds") != ["P35348"]
        or str(human.get("taxonId")) != "9606"
    ):
        raise ValueError("GtoPdb CHEMBL4892 identity drift")
    return {
        "gtopdb_bovine_in_2026_3_1": False,
        "human_homolog_not_transferable": {
            "target_id": "22",
            "accession": "P35348",
            "taxon": "9606",
        },
        "targets_sha256": _digest(path),
    }


def chembl4892_case(evidence: Path = EVIDENCE) -> dict[str, Any]:
    """Keep CHEMBL4892 on HOLD until a documented resolution of both reviews."""
    remaining = _index(_read(evidence / REMAINING_CSV, REMAINING_SHA))
    rf003b = _index(_read(evidence / RF003B_CSV, RF003B_SHA))
    row = remaining[CHEMBL4892]
    ledger = rf003b[CHEMBL4892]
    if (
        row["decision"] != "REVIEW_DISAGREEMENT"
        or row["review_conflict"] != "1"
        or ledger["decision"] != "REVIEW_DISAGREEMENT"
        or ledger["accession"] != "P18130"
        or ledger["taxonomy_id"] != "9913"
        or ledger["component_id"] != "3208"
    ):
        raise ValueError("CHEMBL4892 disagreement drift")
    claims = [part.strip() for part in ledger["claim"].split(" / ") if part.strip()]
    limits = [
        part.strip() for part in ledger["limitation"].split(" / ") if part.strip()
    ]
    if len(claims) != 2 or len(limits) != 2:
        raise ValueError("CHEMBL4892 review pair missing")
    facts = _gtopdb_facts()
    return {
        "target_id": CHEMBL4892,
        "in_research_batch_44": False,
        "parent": row["parent"],
        "accession": ledger["accession"],
        "taxon": ledger["taxonomy_id"],
        "component_id": ledger["component_id"],
        "organism": ledger["organism"],
        "gold_l2": ledger["gold_l2"],
        "decision": "REVIEW_DISAGREEMENT",
        "claims": claims,
        "limitations": limits,
        "pmids": ledger["case_pmids"].split("|"),
        "uniprot_entry_version": ledger["entry_version"],
        "ncbi_exact_protein": ledger["ncbi_exact_protein"],
        **facts,
        "write_allowed": False,
        "verdict": "HOLD",
        "independent_rereview": "NOT_RUN",
        "refusal_reason": "REVIEW_DISAGREEMENT",
    }


def _unassigned_receptor_row() -> dict[str, object]:
    evidence = {
        "source": "BioETL reviewed EC",
        "release": "validated_sources_v1",
        "provider_target_id": None,
        "taxon": "9606",
        "entity": "SINGLE PROTEIN",
        "target_id": "CHEMBL204",
        "component_id": "23",
        "accession": "P00742",
        "scope": "component",
        "snapshot_id": "pinned-snapshot",
        "profile_sha256": "a" * 64,
        "rule_version": "enzyme-ec-subclasses-1.2.0",
        "ec_assignment_status": "unassigned",
        "ec_sources": [],
        "reason": "source_unavailable",
    }
    return {
        "target_id": "CHEMBL204",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "primary_component_id": 23,
        "component_accessions": '["P00742"]',
        "uniprot_accession": "P00742",
        "effective_class": "Receptor",
        "iuphar_subclasses": "[]",
        "effective_subclasses": "[]",
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": serialize_json_canonical(evidence),
        "effective_subclass_projection_version": "1.1.0",
        "target_working_subclass": None,
        "target_subgroup": None,
        "target_class_profile_sha256": "a" * 64,
        "pref_name": "G protein-coupled receptor kinase ligand",
    }


def measure_unassigned_receptor_substitutions() -> dict[str, Any]:
    """Measure current read-path behaviour on a synthetic unassigned Receptor."""
    row = _unassigned_receptor_row()
    accepted = {**row, **project_effective_subclass(row)}
    if (
        not valid_effective_subclasses(row)
        or accepted.get("effective_subclasses") != "[]"
    ):
        raise ValueError("unassigned receptor control failed")
    cases: dict[str, dict[str, bool]] = {}
    for label in _SUBSTITUTIONS:
        swapped = {**row, "effective_subclasses": label}
        cases[label] = {
            "ordinary": valid_effective_subclasses(swapped),
            "accepted": valid_effective_subclasses(swapped, accepted=accepted),
            "composite": valid_projected_effective_subclasses(swapped),
        }
    ordinary_leaks = [
        label
        for label, result in cases.items()
        if label != NUCLEAR_RECEPTOR_LABEL and result["ordinary"]
    ]
    return {
        "fixture": "synthetic_unassigned_receptor",
        "gold_copies_86": "NOT_VERIFIABLE",
        "outside_controls": "NOT_VERIFIABLE",
        "rows_9142": "NOT_VERIFIABLE",
        "original_ordinary": True,
        "original_effective_subclasses": "[]",
        "substitutions": cases,
        "ordinary_unproven_accepted": ordinary_leaks,
        "criterion_86_of_86_rejected": False,
        "selector_default_nuclear_unconfirmed": not cases[NUCLEAR_RECEPTOR_LABEL][
            "ordinary"
        ],
    }


def _owner_receptors(
    decisions: tuple[ReviewDecision, ...],
) -> tuple[list[ReviewDecision], list[ReviewDecision]]:
    receptors = [item for item in decisions if item.parent == "Receptor"]
    batch42 = [item for item in receptors if item.packet == "GPCR_42"]
    batch44 = [item for item in receptors if item.packet != "GPCR_42"]
    if len(receptors) != 86 or len(batch42) != 42 or len(batch44) != 44:
        raise ValueError("owner receptor cohort drift")
    if {item.target_id for item in batch42} & {item.target_id for item in batch44}:
        raise ValueError("owner GPCR packets overlap")
    for item in batch42:
        if item.proposed_label != ALIAS or item.canonical_label != CANONICAL:
            raise ValueError(f"GPCR alias not preserved: {item.target_id}")
        if item.production_admitted:
            raise ValueError("owner import admitted production")
    for item in batch44:
        if item.canonical_label != CANONICAL or item.proposed_label != CANONICAL:
            raise ValueError(f"batch 44 canonical drift: {item.target_id}")
    return batch44, batch42


def verify_rf105_inventory(
    *,
    evidence: Path = EVIDENCE,
    owner_csv: Path | None = None,
    registry: Path = REGISTRY,
) -> dict[str, Any]:
    """Account for research 44 and, when present, the owner 42. Never admit writes."""
    batch44 = research_batch44(evidence)
    disagreement = chembl4892_case(evidence)
    report: dict[str, Any] = {
        "status": "BLOCKED",
        "issue": 14620,
        "new_assignments": 0,
        "write_allowed": False,
        "research_batch_44": {
            "count": 44,
            "ids_sha256": BATCH44_SHA,
            "source_label": CANONICAL,
            "canonical_label": CANONICAL,
        },
        "owner_batch_42": {
            "count": 0,
            "status": "EXTERNAL_INPUT_REQUIRED",
            "source_label": ALIAS,
            "canonical_label": CANONICAL,
        },
        "approved_86": {"count": 0, "status": "BLOCKED"},
        "cases_44": {row["target_id"]: row for row in batch44},
        "chembl4892": disagreement,
        "read_paths": measure_unassigned_receptor_substitutions(),
        "inputs_sha256": {
            REMAINING_CSV: REMAINING_SHA,
            RF001A_CSV: RF001A_SHA,
            RF003B_CSV: RF003B_SHA,
        },
    }
    registry_state = load_reviewed_subclass_registry(registry, source=owner_csv)
    if registry_state.status == "BLOCKED" or owner_csv is None:
        return report
    owner44, owner42 = _owner_receptors(registry_state.decisions)
    research_ids = {row["target_id"] for row in batch44}
    if {item.target_id for item in owner44} != research_ids:
        raise ValueError("owner batch 44 does not match research remaining")
    report["status"] = "PENDING_INDEPENDENT_REVIEW"
    report["owner_batch_42"] = {
        "count": 42,
        "status": "IMPORTED_PENDING_REVIEW",
        "source_label": ALIAS,
        "canonical_label": CANONICAL,
        "ids": [item.target_id for item in owner42],
        "original_labels_preserved": True,
    }
    report["approved_86"] = {"count": 86, "status": "PENDING_INDEPENDENT_REVIEW"}
    if CHEMBL4892 in {item.target_id for item in owner42}:
        report["chembl4892"]["in_owner_batch_42"] = True
    return report


def write_inventory(output_dir: Path, report: Mapping[str, Any] | None = None) -> None:
    """Write deterministic CSV/JSON inventory files into a fresh directory."""
    payload = dict(report or verify_rf105_inventory())
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = [payload["cases_44"][key] for key in sorted(payload["cases_44"])]
    csv_path = output_dir / "rf105-gpcr-batch44.csv"
    json_path = output_dir / "rf105-gpcr-inventory.json"
    fieldnames = list(cases[0])
    with csv_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(cases)
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
