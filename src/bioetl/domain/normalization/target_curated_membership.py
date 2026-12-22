"""Exact component rules for the isolated RF-002 Target candidate."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import (
    row_accessions,
    row_component_id,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
)

type Row = Mapping[str, object]
SOURCE = "BioETL RF-002 component review"
RULE = "rf002-curated-1.0.0"
_PROFILE = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"  # pragma: allowlist secret
_GPCR = "G protein-coupled receptors"
_RYR = "Other ion channels"
_ION_CHANNEL = "Ion Channel"
_SINGLE_PROTEIN = "SINGLE PROTEIN"
_TRANSFERRED = ".".join(("7", "1", "1", "2"))
_TEM = "CHEMBL2065"


class _Anchor(NamedTuple):
    taxon: str
    component: str
    accession: str
    form: str
    parent: str
    label: str
    ec: str | None = None


# The excluded AT1 mapping is a local annotation. Never synthesize provider ID 34.
_ANCHORS = {
    "CHEMBL227": _Anchor(
        "9606", "132", "P30556", "Type-1 angiotensin II receptor", "Receptor", _GPCR
    ),
    "CHEMBL263": _Anchor(
        "10116", "1661", "P29089", "Type-1 angiotensin II receptor B", "Receptor", _GPCR
    ),
    "CHEMBL2111": _Anchor(
        "9606",
        "453",
        "P03886",
        "NADH-ubiquinone oxidoreductase chain 1",
        "Enzyme",
        "Translocase",
        _TRANSFERRED,
    ),
    "CHEMBL2112": _Anchor(
        "9913",
        "454",
        "P03892",
        "NADH-ubiquinone oxidoreductase chain 2",
        "Enzyme",
        "Translocase",
        _TRANSFERRED,
    ),
    "CHEMBL3039": _Anchor(
        "9606",
        "1366",
        "O75306",
        "NADH dehydrogenase [ubiquinone] iron-sulfur protein 2, mitochondrial",
        "Enzyme",
        "Translocase",
        _TRANSFERRED,
    ),
    "CHEMBL2365": _Anchor(
        "10090", "707", "A2AGL3", "Ryanodine receptor 3", _ION_CHANNEL, _RYR
    ),
    "CHEMBL4745": _Anchor(
        "10090", "5789", "E9Q401", "Ryanodine receptor 2", _ION_CHANNEL, _RYR
    ),
    "CHEMBL4977": _Anchor(
        "9606",
        "3289",
        "P05412",
        "Transcription factor Jun",
        "Other Protein Target",
        "Transcription factors",
    ),
    _TEM: _Anchor(
        "562",
        "405",
        "P62593",
        "Beta-lactamase TEM",
        "Enzyme",
        "Hydrolase",
        ".".join(("3", "5", "2", "6")),
    ),
}


def _facts(key: str, anchor: _Anchor) -> dict[str, object]:
    refs = ["UniProt:" + anchor.accession]
    if anchor.ec:
        refs.append("EC:" + anchor.ec)
    if anchor.ec == _TRANSFERRED:
        refs.append("EC:1.6.5.3->7.1.1.2")
    if anchor.label == _GPCR:
        refs.append("GtoPdb:34:excluded")
    return {
        "source": SOURCE,
        "rule_version": RULE,
        "reason": "exact_component_review",
        "admission": "candidate",
        "target_id": key,
        "entity": _SINGLE_PROTEIN,
        "scope": "target",
        "taxon": anchor.taxon,
        "component_id": anchor.component,
        "accession": anchor.accession,
        "form": anchor.form,
        "release": FAMILY_SUBCLASS_RELEASE,
        "snapshot_id": FAMILY_SUBCLASS_SNAPSHOT,
        "profile_sha256": _PROFILE,
        "provider_target_id": None,
        "references": refs,
    }


def _output(key: str, anchor: _Anchor) -> dict[str, str | None]:
    labels = serialize_json_canonical([anchor.label])
    return {
        "effective_class": anchor.parent,
        "effective_source": "local_rule",
        "local_class": anchor.parent,
        "local_status": "supported",
        "local_rule_ids": serialize_json_canonical([RULE]),
        "local_subclasses": labels,
        "effective_subclasses": labels,
        "target_working_subclass": anchor.label,
        "target_subgroup": None,
        "target_subclass_status": "local",
        "target_subclass_evidence": serialize_json_canonical(_facts(key, anchor)),
    }


def _ec_matches(key: str, anchor: _Anchor, raw: object) -> bool:
    ec = json.loads(str(raw))
    if not isinstance(ec, dict):
        return False
    # TEM has two reported gene symbols. Preserve that observation verbatim.
    expected = {
        "target_id": key,
        "component_id": anchor.component,
        "taxon": anchor.taxon,
        "entity": _SINGLE_PROTEIN,
        "accession": None if key == _TEM else anchor.accession,
        "component_form": anchor.form,
        "component_codes": [anchor.ec] if anchor.ec else [],
    }
    if key == _TEM:
        expected["reason"] = "ambiguous_component_gene_symbol"
    return expected.items() <= ec.items()


def _original_scope(key: str, anchor: _Anchor, row: Row) -> bool:
    fields = {
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
        "target_class_profile_sha256": _PROFILE,
        "iuphar_class": None,
        "iuphar_target_id": None,
        "iuphar_subclasses": "[]",
        "decision_status": "resolved" if anchor.label == _GPCR else "requires_review",
        "iuphar_match_status": "ambiguous"
        if anchor.parent in (_ION_CHANNEL, "Other Protein Target")
        else "source_unavailable",
    }

    return all(
        (
            fields.items() <= row.items(),
            valid_ec_decision(row),
            _ec_matches(key, anchor, row.get("ec_evidence")),
            row.get("ec_assignment_status")
            not in ("multiple_groups", "conflicting_sources"),
        )
    )


def _input_matches(row: Row, anchor: _Anchor) -> bool:
    component = json.loads(str(row["target_components"]))
    if not isinstance(component, dict):
        return False
    return all(
        (
            component.get("accession") == anchor.accession,
            str(component.get("component_id")) == anchor.component,
            component.get("component_description") == anchor.form,
            row_component_id(row) == anchor.component,
            row_accessions(row) == [anchor.accession],
            str(row.get("taxonomy_id")) in {anchor.taxon, anchor.taxon + ".0"},
            row.get("target_type") == _SINGLE_PROTEIN,
        )
    )


def _eligible(row: Row, anchor: _Anchor) -> bool:
    previous = "Receptor" if anchor.label in (_GPCR, _RYR) else None
    return (
        row.get("target_working_subclass") is None
        and row.get("effective_class") == previous
        and row.get("effective_subclasses") == "[]"
    )


def _verified(key: str, anchor: _Anchor, row: Row, *, compact: bool = False) -> bool:
    try:
        if not compact and not _input_matches(row, anchor):
            return False
        return _original_scope(key, anchor, row)
    except (KeyError, TypeError, ValueError):
        return False


def curated_projection(row: Row) -> dict[str, str | None]:
    """Use the supplied ChEMBL component, never infer membership from a name."""
    key = str(row.get("target_id"))
    anchor = _ANCHORS.get(key)
    if not anchor or not _eligible(row, anchor):
        return {}
    return _output(key, anchor) if _verified(key, anchor, row) else {}


def _matches_output(row: Row, expected: Row) -> bool:
    required = {
        "effective_class",
        "effective_source",
        "effective_subclasses",
        "target_working_subclass",
        "target_subclass_status",
        "target_subclass_evidence",
    }
    return required <= row.keys() and all(
        row[k] == v for k, v in expected.items() if k in row
    )


def valid_curated(row: Row, evidence: Row) -> bool:
    """Replay the exact assignment on full and compact candidate projections."""
    key = str(evidence.get("target_id"))
    anchor = _ANCHORS.get(key)
    if anchor is None or row.get("target_id", key) != key:
        return False
    return _verified(
        key, anchor, row, compact="target_components" not in row
    ) and _matches_output(row, _output(key, anchor))
