"""Read-only RF-211 inventory for ADR-068.

The inventory records existing classification fields, the ten B.1 axes, five
worked examples, and the Gold v13 comparison status. It does not write Gold or
Silver, add physical columns, or treat a missing live table as a row match.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.config.target_classification import (
    FIELD_LAYER_BY_NAME,
    target_classification_fields_for_version,
)
from iuphar_target_class.csv_io import read_csv_records
from iuphar_target_class.semantics import WORKING_CLASSES
from iuphar_target_class.stage0.io import atomic_write_bytes, canonical_json_bytes

ISSUE = 14658
HANDOFF_ISSUES = (14659, 14660)
ADR_ID = "ADR-068"
TARGET_CONTRACT = "3.7.0"
COMPOSITE_CONTRACT = "1.7.0"
GOLD_ROWS = 9142
GOLD_DELTA_ID = "1ae0e175-045e-418f-b537-e6623be4aabb"
GOLD_VERSION = 13
GOLD_IDS_SHA256 = "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"  # pragma: allowlist secret
GOLD_PROFILE_SHA256 = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"  # pragma: allowlist secret
GOLD_SNAPSHOT_SHA256 = "a476ffffe35a670c311471b3cb132bb241f3f946d9273031d38409ad6e3c43e5"  # pragma: allowlist secret
GOLD_PARQUET_SHA256 = "c7824ef961f9198da61275b3af00ec41ff20057d5ca411f614fc4b940b451d2d"  # pragma: allowlist secret
GOLD_PROFILE = "v37-offline-005"
PRODUCTION_DECISION = "NO_GO"
COMPARISON_BLOCKED = "BLOCKED"

YAML_FIELDS = (
    "target_type",
    "target_ec_numbers",
    "target_xref_go_function",
    "target_xref_go_process",
    "target_xref_go_component",
    "component_relationships",
    "component_types",
    "primary_component_id",
)
PLAN_FEATURES = (
    "family",
    "subfamily",
    "molecular_function",
    "catalytic_status",
    "component_role",
    "activation_mechanism",
    "context",
)
PARENTS = WORKING_CLASSES
AXES: tuple[dict[str, str], ...] = (
    {
        "axis": "provider",
        "plan_feature": "source_identity",
        "decision": "keep",
        "target_key": "provider_dump",
        "entity_level": "target",
        "cardinality": "1",
        "source": "ChEMBL entity provider and pinned IUPHAR snapshot",
        "absence": "NOT_NULL",
        "existing_field": "configs/entities/chembl/target.yaml provider; no Gold column named provider",
    },
    {
        "axis": "pharmacology",
        "plan_feature": "pharmacological_parent",
        "decision": "keep",
        "target_key": "effective_class",
        "entity_level": "target",
        "cardinality": "1",
        "source": "BioETL effective resolution under ADR-067",
        "absence": "missing class stays distinct from Other Protein Target",
        "existing_field": "effective_class",
    },
    {
        "axis": "family",
        "plan_feature": "family",
        "decision": "keep",
        "target_key": "effective_subclasses",
        "entity_level": "target",
        "cardinality": "0..n",
        "source": "IUPHAR family via target_family_subclass_catalog",
        "absence": "EMPTY when unresolved",
        "existing_field": "effective_subclasses; subfamily stays a child label of family",
    },
    {
        "axis": "function",
        "plan_feature": "molecular_function",
        "decision": "split",
        "target_key": "target_xref_go_function",
        "entity_level": "component",
        "cardinality": "0..n",
        "source": "GO molecular-function cross-reference",
        "absence": "unknown sentinel; distinct from proven absence",
        "existing_field": "target_xref_go_function",
    },
    {
        "axis": "catalysis",
        "plan_feature": "catalytic_status",
        "decision": "split",
        "target_key": "ec_assignment_status+target_ec_numbers",
        "entity_level": "component",
        "cardinality": "1 + 0..n",
        "source": "EC registry and UniProt",
        "absence": "unknown is distinct from an empty EC list",
        "existing_field": "ec_assignment_status, ec_evidence, target_ec_numbers",
    },
    {
        "axis": "role",
        "plan_feature": "component_role",
        "decision": "keep",
        "target_key": "component_role_ref",
        "entity_level": "component",
        "cardinality": "0..1",
        "source": "versioned review of the component and form in this target",
        "absence": "unknown without an applicable reviewed reference",
        "existing_field": "logical component_role_ref only, preserve historical target_subgroup",
    },
    {
        "axis": "gating",
        "plan_feature": "activation_mechanism",
        "decision": "keep",
        "target_key": "gating_mechanism",
        "entity_level": "target",
        "cardinality": "0..1",
        "source": "IUPHAR gating annotation",
        "absence": "NULL when not an ion channel",
        "existing_field": "no dedicated Gold column; do not reuse effective_subclasses",
    },
    {
        "axis": "process",
        "plan_feature": "context",
        "decision": "keep",
        "target_key": "target_xref_go_process",
        "entity_level": "target",
        "cardinality": "0..n",
        "source": "GO biological-process cross-reference",
        "absence": "EMPTY or unknown sentinel",
        "existing_field": "target_xref_go_process",
    },
    {
        "axis": "location",
        "plan_feature": "context",
        "decision": "keep",
        "target_key": "target_xref_go_component",
        "entity_level": "target",
        "cardinality": "0..n",
        "source": "GO cellular-component cross-reference",
        "absence": "EMPTY or unknown sentinel",
        "existing_field": "target_xref_go_component",
    },
    {
        "axis": "provenance",
        "plan_feature": "observation_context",
        "decision": "keep",
        "target_key": "classification_evidence_refs",
        "entity_level": "assignment",
        "cardinality": "1",
        "source": "effective_source, decision_status, conflict_codes, evidence refs",
        "absence": "NOT_NULL for a stored assignment",
        "existing_field": "effective_source, decision_status, classification_evidence_refs",
    },
)
RELATION_TYPES = (
    "family_contains_subfamily",
    "catalytic_status_binds_ec_reaction",
    "role_does_not_replace_parent",
    "context_splits_process_location_observation",
    "provenance_binds_assignment",
)
EXAMPLE_SPECS = (
    {
        "case": "trpm7",
        "target_id": "CHEMBL1250412",
        "source": "reports/evidence/target-gold-v13/rf003b-review.csv",
        "id_field": "target_id",
    },
    {
        "case": "regulatory_subunit",
        "target_id": "CHEMBL5725163",
        "source": "reports/evidence/target-gold-v13/rf002c-review.csv",
        "id_field": "target_id",
    },
    {
        "case": "endogenous_ligand",
        "target_id": "CHEMBL1169600",
        "source": "reports/evidence/target-gold-v13/rf001b-review.csv",
        "id_field": "target_id",
    },
    {
        "case": "multifunction_protein",
        "target_id": "CHEMBL1958",
        "source": "reports/evidence/target-gold-v13/rf001a-review.csv",
        "id_field": "target_id",
    },
    {
        "case": "catalytic_receptor",
        "target_id": "CHEMBL5169215",
        "source": "reports/evidence/target-gold-v13/rf003b-review.csv",
        "id_field": "target_id",
    },
)
JSON_NAME = "rf211-taxonomy-inventory.json"
MD_NAME = "rf211-taxonomy-inventory.md"
EVIDENCE_DIR = Path("reports/evidence/target-gold-v13")
QUALIFICATION = EVIDENCE_DIR / "qualification.json"
VOCABULARY = EVIDENCE_DIR / "rf001b-vocabulary.csv"
TARGET_YAML = Path("configs/entities/chembl/target.yaml")
IUPHAR_TARGETS = Path("configs/reference/iuphar/2026.3.1/targets.json")
TRPM7_IUPHAR_ID = "499"


def repo_root() -> Path:
    """Return the checkout root that owns this module."""
    return Path(__file__).resolve().parents[2]


def sha256_file(path: Path) -> str:
    """Hash one file without loading unrelated trees."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _csv_row(path: Path, target_id: str) -> dict[str, str]:
    _headers, rows = read_csv_records(path.read_bytes())
    for row in rows:
        if row.get("target_id") == target_id:
            return row
    raise ValueError(f"missing example {target_id} in {path.as_posix()}")


def _yaml_business_fields(path: Path) -> tuple[str, ...]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    groups = payload["schema"]["column_groups"]
    for group in groups:
        if group.get("name") == "business":
            return tuple(str(field) for field in group["fields"])
    raise ValueError("target yaml has no business column group")


def _qualification_pins(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    baseline = payload["baseline"]
    expected = {
        "delta_id": GOLD_DELTA_ID,
        "version": GOLD_VERSION,
        "denominator": GOLD_ROWS,
        "sorted_target_id_lf_sha256": GOLD_IDS_SHA256,
        "profile_sha256": GOLD_PROFILE_SHA256,
        "snapshot_sha256": GOLD_SNAPSHOT_SHA256,
        "gold_parquet_sha256": GOLD_PARQUET_SHA256,
    }
    for key, value in expected.items():
        if baseline.get(key) != value:
            raise ValueError(f"qualification baseline mismatch: {key}")
    if payload.get("production_decision") != PRODUCTION_DECISION:
        raise ValueError("qualification production decision drifted")
    if payload.get("production_writes") != 0:
        raise ValueError("qualification production writes drifted")
    return {
        "production_decision": payload["production_decision"],
        "production_writes": payload["production_writes"],
        "profile": GOLD_PROFILE,
        **expected,
        "effective_class_filled": baseline["effective_class"]["filled"],
        "effective_class_missing": baseline["effective_class"]["missing"],
    }


def _trpm7_snapshot(path: Path) -> dict[str, Any]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if str(row.get("targetId")) == TRPM7_IUPHAR_ID:
            families = [
                {
                    "family_id": item["familyId"],
                    "family_name": item["familyName"],
                    "family_type": item["familyType"],
                }
                for item in row["familyRows"]
            ]
            return {
                "iuphar_target_id": TRPM7_IUPHAR_ID,
                "gene": row["geneSymbol"],
                "taxon_id": str(row["taxonId"]),
                "uniprot": row["uniprotIds"][0],
                "families": families,
            }
    raise ValueError("IUPHAR snapshot is missing TRPM7 target 499")


def _vocabulary_summary(path: Path) -> dict[str, Any]:
    headers, rows = read_csv_records(path.read_bytes())
    if "parent" not in headers or "human_approval" not in headers:
        raise ValueError("Other Protein vocabulary is missing required columns")
    approved = sum(1 for row in rows if row.get("human_approval", "").strip())
    parents = sorted({row["parent"] for row in rows})
    return {
        "path": VOCABULARY.as_posix(),
        "rows": len(rows),
        "parents": parents,
        "human_approval_filled": approved,
        "approved_gold": False,
    }


def _tracked_comparison() -> dict[str, Any]:
    """Local Delta copies and exports are outside the tracked input set."""
    return {
        "status": COMPARISON_BLOCKED,
        "live_table_present": None,
        "parquet_matches": [],
        "delta_log_parents": [],
        "compared_rows": 0,
        "stored_rows_rewritten": 0,
        "row_for_row_equal": None,
        "reason": "Tracked inventory only. A separate live comparison is required.",
    }


def _validate_population(rows: list[dict[str, Any]]) -> None:
    ids = [row["target_id"] for row in rows]
    if len(ids) != GOLD_ROWS or len(set(ids)) != GOLD_ROWS:
        raise ValueError("unexpected or duplicate Gold target IDs")
    encoded = ("\n".join(sorted(ids)) + "\n").encode()
    if hashlib.sha256(encoded).hexdigest() != GOLD_IDS_SHA256:
        raise ValueError("Gold target ID digest mismatch")
    if not all(row["_is_current"] is True for row in rows):
        raise ValueError("unexpected historical rows in Gold v13")
    if {row["target_class_profile_sha256"] for row in rows} != {GOLD_PROFILE_SHA256}:
        raise ValueError("Gold profile mismatch")


def inspect_delta(path: Path) -> dict[str, Any]:
    """Read an explicit local Delta version independently of published evidence."""
    from deltalake import DeltaTable

    table = DeltaTable(str(path.resolve(strict=True)), version=GOLD_VERSION)
    if table.metadata().id != GOLD_DELTA_ID or table.version() != GOLD_VERSION:
        raise ValueError("unexpected Gold Delta identity or version")
    columns = [
        "target_id",
        "_is_current",
        "target_class_profile_sha256",
        "effective_class",
        "target_subgroup",
    ]
    rows = table.to_pyarrow_dataset().to_table(columns=columns).to_pylist()
    _validate_population(rows)
    return {
        "delta_id": table.metadata().id,
        "version": table.version(),
        "verified_target_ids": len(rows),
        "unassigned_parents": sum(row["effective_class"] is None for row in rows),
        "populated_subgroups": sum(bool(row["target_subgroup"]) for row in rows),
        "row_for_row_equal": None,
        "stored_rows_rewritten": 0,
    }


def _field_inventory(root: Path) -> list[dict[str, str]]:
    yaml_fields = set(_yaml_business_fields(root / TARGET_YAML))
    missing = [field for field in YAML_FIELDS if field not in yaml_fields]
    if missing:
        raise ValueError(
            "target yaml is missing inventoried fields: " + ", ".join(missing)
        )
    target_fields = target_classification_fields_for_version(TARGET_CONTRACT)
    composite_fields = set(
        composite_classification_fields_for_version(COMPOSITE_CONTRACT)
    )
    records: list[dict[str, str]] = []
    for name in sorted(FIELD_LAYER_BY_NAME):
        records.append(
            {
                "name": name,
                "layer": FIELD_LAYER_BY_NAME[name],
                "target_3_7_0": "yes" if name in target_fields else "no",
                "composite_1_7_0": "yes" if name in composite_fields else "no",
                "target_yaml": "yes" if name in yaml_fields else "no",
            }
        )
    for name in YAML_FIELDS:
        if name in FIELD_LAYER_BY_NAME:
            continue
        records.append(
            {
                "name": name,
                "layer": "target_entity",
                "target_3_7_0": "no",
                "composite_1_7_0": "no",
                "target_yaml": "yes",
            }
        )
    records.sort(key=lambda item: item["name"])
    return records


def _example_record(root: Path, spec: Mapping[str, str]) -> dict[str, Any]:
    row = _csv_row(root / spec["source"], spec["target_id"])
    observed = {
        key: row[key]
        for key in (
            "target_id",
            "gene",
            "accession",
            "uniprot",
            "name",
            "gold_name",
            "protein",
            "parent",
            "target_class",
            "gold_status",
            "gold_l2",
            "gold_working_subclass",
            "gold_effective_subclasses",
            "gold_subclass_status",
            "decision",
            "ec",
            "function_context",
            "claim",
        )
        if key in row and row[key] != ""
    }
    return {
        "case": spec["case"],
        "target_id": spec["target_id"],
        "source": spec["source"],
        "observed": observed,
        "approved_gold": False,
    }


def build_inventory(root: Path | None = None) -> dict[str, Any]:
    """Build the deterministic RF-211 inventory from tracked inputs."""
    checkout = repo_root() if root is None else root
    examples = [_example_record(checkout, spec) for spec in EXAMPLE_SPECS]
    payload = {
        "accepted_gain": 0,
        "adr": ADR_ID,
        "adr_version": "1.3.0",
        "axes": list(AXES),
        "composite_contract": COMPOSITE_CONTRACT,
        "data_writes": 0,
        "examples": examples,
        "fields": _field_inventory(checkout),
        "gold_v13": {
            **_qualification_pins(checkout / QUALIFICATION),
            "comparison": _tracked_comparison(),
        },
        "handoff": {
            "issues": list(HANDOFF_ISSUES),
            "axes": [axis["axis"] for axis in AXES],
            "relation_types": list(RELATION_TYPES),
            "new_physical_columns": [],
        },
        "issue": ISSUE,
        "new_physical_columns": 0,
        "other_protein_vocabulary": _vocabulary_summary(checkout / VOCABULARY),
        "parents": list(PARENTS),
        "plan_features": list(PLAN_FEATURES),
        "source_sha256": {
            QUALIFICATION.as_posix(): sha256_file(checkout / QUALIFICATION),
            VOCABULARY.as_posix(): sha256_file(checkout / VOCABULARY),
            TARGET_YAML.as_posix(): sha256_file(checkout / TARGET_YAML),
            IUPHAR_TARGETS.as_posix(): sha256_file(checkout / IUPHAR_TARGETS),
        },
        "target_contract": TARGET_CONTRACT,
        "trpm7_snapshot": _trpm7_snapshot(checkout / IUPHAR_TARGETS),
    }
    for spec in EXAMPLE_SPECS:
        relative = spec["source"]
        payload["source_sha256"][relative] = sha256_file(checkout / relative)
    return payload


def render_markdown(payload: Mapping[str, Any]) -> str:
    """Render a stable Russian evidence note for the inventory."""
    comparison = payload["gold_v13"]["comparison"]
    lines = [
        "# RF-211 inventory ADR-068",
        "",
        f"Issue: #{payload['issue']}. ADR: {payload['adr']}.",
        "Новые физические столбцы: 0. Записи Gold/Silver: 0. accepted_gain: 0.",
        "",
        "## Gold v13",
        "",
        f"- Delta ID: `{payload['gold_v13']['delta_id']}`",
        f"- Version: {payload['gold_v13']['version']}",
        f"- Rows: {payload['gold_v13']['denominator']}",
        f"- ID SHA-256: `{payload['gold_v13']['sorted_target_id_lf_sha256']}`",
        f"- Comparison: {comparison['status']}",
        f"- compared_rows: {comparison['compared_rows']}",
        f"- row_for_row_equal: {comparison['row_for_row_equal']}",
        f"- Reason: {comparison['reason']}",
        "",
        "## Parents",
        "",
        ", ".join(payload["parents"]),
        "",
        "## Axes",
        "",
        "| Axis | Plan feature | Existing field | Absence |",
        "| --- | --- | --- | --- |",
    ]
    for axis in payload["axes"]:
        lines.append(
            "| {axis} | {plan_feature} | {existing_field} | {absence} |".format(**axis)
        )
    lines.extend(["", "## Examples", ""])
    for example in payload["examples"]:
        observed = example["observed"]
        parent = observed.get("parent") or observed.get("target_class") or ""
        lines.append(
            f"- {example['case']}: `{example['target_id']}` parent `{parent}` "
            f"from `{example['source']}`; approved_gold=false"
        )
    lines.extend(
        [
            "",
            "## Handoff",
            "",
            "Оси и типы связей передаются в #14659 и #14660. Словарь и стабильные ID в этом срезе не вводятся.",
            "",
        ]
    )
    return "\n".join(lines)


def write_inventory(root: Path, payload: Mapping[str, Any]) -> None:
    """Write only the two RF-211 evidence files."""
    evidence = root / EVIDENCE_DIR
    atomic_write_bytes(
        evidence / JSON_NAME,
        canonical_json_bytes(payload),
        root=root,
    )
    markdown = render_markdown(payload).encode("utf-8")
    atomic_write_bytes(evidence / MD_NAME, markdown, root=root)


def check_inventory(root: Path, payload: Mapping[str, Any]) -> None:
    """Fail when committed evidence differs from a fresh rebuild."""
    expected_json = canonical_json_bytes(payload)
    expected_md = render_markdown(payload).encode("utf-8")
    json_path = root / EVIDENCE_DIR / JSON_NAME
    md_path = root / EVIDENCE_DIR / MD_NAME
    if json_path.read_bytes() != expected_json:
        raise ValueError("rf211 inventory JSON differs from rebuild")
    if md_path.read_bytes() != expected_md:
        raise ValueError("rf211 inventory markdown differs from rebuild")


def main(argv: list[str] | None = None) -> int:
    """Rebuild or check the RF-211 inventory."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument(
        "--gold-delta", type=Path, help="Read a local Gold v13 table with --check"
    )
    args = parser.parse_args(argv)
    if args.gold_delta is not None and not args.check:
        parser.error("--gold-delta requires --check")
    root = repo_root()
    payload = build_inventory(root)
    if args.write:
        write_inventory(root, payload)
    else:
        check_inventory(root, payload)
        if args.gold_delta is not None:
            sys.stdout.write(
                json.dumps(inspect_delta(args.gold_delta), sort_keys=True) + "\n"
            )
    comparison = payload["gold_v13"]["comparison"]["status"]
    sys.stdout.write(
        f"RF-211 inventory: {GOLD_ROWS} pinned Gold rows, comparison {comparison}, writes 0\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
