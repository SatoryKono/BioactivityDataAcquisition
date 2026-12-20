"""Pinned loaders for the official graph, catalog labels and source names."""

from __future__ import annotations

import ast
import csv
from pathlib import Path
from typing import TypeGuard

from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS
from iuphar_target_class.taxonomy_audit import CONTROL_33, TRANSFERASE_10
from iuphar_target_class.taxonomy_node_identity import AUX_ONLY_IDS

SRC_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = (
    SRC_ROOT / "bioetl/domain/normalization/target_family_subclass_catalog.py"
)
IUPHAR_FAMILY_CSV = (
    REPO_ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
)
AUDIT_CSV = REPO_ROOT / "reports/quality/taxonomy_family_audit.csv"

BRANCH_863_ROOT = "863"
GROUPING_145 = "145"
HISTORICAL_44 = frozenset({*CONTROL_33, GROUPING_145, *TRANSFERASE_10})


def _is_catalog_label_assign(node: ast.stmt) -> TypeGuard[ast.Assign]:
    if not isinstance(node, ast.Assign):
        return False
    return any(
        isinstance(target, ast.Name) and target.id == "_FAMILY_IDS_BY_LABEL"
        for target in node.targets
    )


def _flatten_catalog_labels(labels: dict[str, object]) -> dict[str, str]:
    flat: dict[str, str] = {}
    for label, identifiers in labels.items():
        for family_id in str(identifiers).split():
            if family_id in flat:
                raise RuntimeError(f"duplicate catalog key: {family_id}")
            flat[family_id] = str(label)
    return flat


def _labels_from_assign(text: str, node: ast.Assign) -> dict[str, str] | None:
    value = ast.get_source_segment(text, node.value)
    if value is None:
        return None
    namespace: dict[str, object] = {}
    exec(f"_FAMILY_IDS_BY_LABEL={value}", namespace)  # nosec B102
    labels = namespace["_FAMILY_IDS_BY_LABEL"]
    if not isinstance(labels, dict):
        raise RuntimeError("catalog labels are not a mapping")
    return _flatten_catalog_labels(labels)


def load_catalog_labels() -> dict[str, str]:
    """Load the pinned catalog without importing the domain package."""
    text = CATALOG_PATH.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in tree.body:
        if not _is_catalog_label_assign(node):
            continue
        flat = _labels_from_assign(text, node)
        if flat is not None:
            return flat
    raise RuntimeError("cannot parse _FAMILY_IDS_BY_LABEL")


def load_source_names() -> dict[str, str]:
    """Load literal family names. Missing names stay absent."""
    names: dict[str, str] = {}
    with IUPHAR_FAMILY_CSV.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            family_id = row["family_id"]
            if family_id.isdigit():
                names[str(int(family_id))] = row["family_name"]
    return names


def load_composite_keys() -> tuple[str, ...]:
    """Return composite auxiliary keys from the reviewed family CSV."""
    keys: list[str] = []
    with IUPHAR_FAMILY_CSV.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            family_id = row["family_id"]
            if not family_id.isdigit():
                keys.append(family_id)
    return tuple(sorted(keys))


def load_historical_audit_labels() -> dict[str, str]:
    """Labels recorded by the #14686 audit snapshot."""
    labels: dict[str, str] = {}
    with AUDIT_CSV.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            labels[row["family_id"]] = row["catalog_label"]
    return labels


def official_rows() -> tuple[tuple[int, str, tuple[int, ...]], ...]:
    """Pinned official family rows."""
    return FAMILY_ROWS


def official_types() -> dict[str, str]:
    """Official node types keyed by literal family ID."""
    return {str(family_id): node_type for family_id, node_type, _ in FAMILY_ROWS}


def aux_only_ids() -> frozenset[str]:
    """Pinned AUX_ONLY catalog keys."""
    return AUX_ONLY_IDS
