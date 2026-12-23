"""Validate the exact reviewed primary/secondary accession of one target."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from bioetl.domain.normalization.reference_ids import (
    agreed_target_id,
    normalize_target_taxon_id,
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import row_accessions

# Frozen ChEMBL 37 component 5229 and UniProt P25805 entry version 107.
# Read-only legacy3-chemb1250371-alias-source-proof.json SHA-256:
# 45045709a12b4ff5b60fc1630a1b31a01f2f585a55db8e67d180917a2ecf3925  # pragma: allowlist secret
# The pinned ChEMBL component/target xrefs establish Q8I6V0 as the secondary
# accession of P25805. The UniProt EC donor remains explicitly unbound.
_SECONDARY = "Q8I6V0"
_PRIMARY = "P25805"
_TARGET = "CHEMBL1250371"
_COMPONENT = "5229"
_TAXON = "36329"
_ENTITY = "SINGLE PROTEIN"
_XREFS = "P25805|Q8I6V0"
_PROFILE = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"  # pragma: allowlist secret
_UNIPROT_HASH = "034bb11137c6da556efa86623ff8bc6ad9dea25b85646b36564fa31fd1af1cf1"  # pragma: allowlist secret
_LINKS = (
    "uniprot_accession",
    "uniprot.protein.accession",
    "uniprot.idmapping.uniprot_accession",
)
_SCOPE = {
    "target_id": _TARGET,
    "component_id": _COMPONENT,
    "taxon": _TAXON,
    "entity": _ENTITY,
    "accession": _SECONDARY,
}
_SUBCLASS = {
    **_SCOPE,
    "profile_sha256": _PROFILE,
    "source": "BioETL reviewed EC",
    "release": "2026.3.1",
    "rule_version": "enzyme-ec-subclasses-1.2.0",
    "reason": "confirmed_ec_group",
    "scope": "target",
    "provider_target_id": None,
    "snapshot_id": (
        "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7"  # pragma: allowlist secret
    ),
    "ec_assignment_status": "single_group",
}
_ASSIGNMENT = {
    "effective_class": "Enzyme",
    "effective_subclasses": '["Hydrolase"]',
    "target_working_subclass": "Hydrolase",
    "target_subclass_status": "local",
    "decision_status": "requires_review",
    "effective_source": "local_rule",
    "target_class_profile_sha256": _PROFILE,
    "ec_assignment_status": "single_group",
}
_OBSERVATION_SCOPE = {
    "target_id": _TARGET,
    "primary_component_id": _COMPONENT,
    "taxonomy_id": _TAXON,
    "availability": "present",
    "malformed_source_encoding": False,
    "preliminary_allowed": True,
    "parsed": [
        {
            "category_name": "Hydrolases",
            "confirmed_levels": ["3", "3.4", "3.4.22"],
            "depth": 3,
            "diagnostic": None,
            "raw": "3.4.22.-",
            "valid": True,
        }
    ],
}
_BOUND_CHEMBL = {
    **_OBSERVATION_SCOPE,
    "provider": "chembl",
    "accession": _SECONDARY,
    "component_bound": True,
    "groups": [3],
    "column": "target_components.target_component_synonyms.EC_NUMBER",
    "raw": ["3.4.22.-"],
    "source_hash": None,
}
_UNBOUND_UNIPROT = {
    **_OBSERVATION_SCOPE,
    "provider": "uniprot",
    "accession": _PRIMARY,
    "component_bound": False,
    "groups": [],
    "column": "uniprot.protein.protein_ec_numbers",
    "raw": '["3.4.22.-"]',
    "source_hash": _UNIPROT_HASH,
}

_EXPECTED_EC = {
    **_SCOPE,
    "status": "single_group",
    "reason": "single_group",
    "version": "1.0.0",
    "reported_groups": [3],
    "component_codes": ["3.4.22.-"],
    "component_form": "Cysteine proteinase falcipain 1",
    "target_ec_numbers_raw": "3.4.22.-",
    "sources": [_BOUND_CHEMBL, _UNBOUND_UNIPROT],
}
_JOINED_SCOPE = {
    "chembl.target_component.component_id": _COMPONENT,
    "chembl.target_component.taxonomy_id": _TAXON,
    "uniprot.protein.taxonomy_id": _TAXON,
    "uniprot.idmapping.taxonomy_id": _TAXON,
}


def reviewed_alias_joined_fields(target: object) -> tuple[str, ...]:
    """Select the raw joined witness fields needed by the frozen alias guard."""
    if target != _TARGET:
        return ()
    return (
        "chembl.target.target_xref_uniprot_ids",
        *_LINKS[1:],
        *_JOINED_SCOPE,
        "uniprot.protein.content_hash",
    )


def _present(value: object) -> bool:
    return value is not None and not (isinstance(value, float) and math.isnan(value))


def _values(row: Mapping[str, object], field: str) -> list[object]:
    return [
        row[key] for key in (field, f"chembl.target.{field}") if _present(row.get(key))
    ]


def _reported_links(row: Mapping[str, object]) -> list[object]:
    return [row[key] for key in _LINKS if _present(row.get(key))]


def _matches_raw_identity(row: Mapping[str, object]) -> bool:
    return all(
        (
            bool(_values(row, "primary_component_id")),
            bool(_values(row, "component_accessions")),
            bool(_values(row, "target_type")),
            row.get("uniprot.idmapping.uniprot_accession") == _PRIMARY,
            normalize_target_taxon_id(row.get("uniprot.protein.taxonomy_id")) == _TAXON,
        )
    )


def _raw_xrefs_match(row: Mapping[str, object]) -> bool:
    xrefs = _values(row, "target_xref_uniprot_ids")
    return bool(xrefs) and all(value == _XREFS for value in xrefs)


def _is_compact_gold(row: Mapping[str, object]) -> bool:
    # Compact Composite Gold omits native ChEMBL identity/xrefs. Reconstructed
    # component columns may be supplied by the projected Gold validator.
    return all(
        (
            "target_xref_uniprot_ids" not in row,
            "target_type" not in row,
            not any(
                key.startswith(
                    ("chembl.target.", "chembl.target_component.", "uniprot.")
                )
                for key in row
            ),
            row.get("target_id") == _TARGET,
            row.get("uniprot_accession") == _PRIMARY,
        )
    )


def _has_alias_proof_shape(row: Mapping[str, object]) -> bool:
    return _is_compact_gold(row) or (
        _raw_xrefs_match(row) and _matches_raw_identity(row)
    )


def _matches_joined_scope(row: Mapping[str, object]) -> bool:
    return all(
        normalize_target_taxon_id(row.get(key)) == expected
        for key, expected in _JOINED_SCOPE.items()
        if _present(row.get(key))
    ) and row.get("uniprot.protein.content_hash") in (None, _UNIPROT_HASH)


def _matches_supplied_scope(row: Mapping[str, object]) -> bool:
    return all(
        (
            agreed_target_id(row) == _TARGET,
            bool(_values(row, "taxonomy_id")),
            all(
                normalize_target_taxon_id(v) == _TAXON
                for v in _values(row, "taxonomy_id")
            ),
            all(
                normalize_target_taxon_id(v) == _COMPONENT
                for v in _values(row, "primary_component_id")
            ),
            all(v == _ENTITY for v in _values(row, "target_type")),
            all(
                row_accessions({"component_accessions": v}) == [_SECONDARY]
                for v in _values(row, "component_accessions")
            ),
            _matches_joined_scope(row),
        )
    )


def _exact_ec_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    raw = row.get("ec_evidence")
    return (
        isinstance(raw, str)
        and valid_ec_decision(row)
        and json.loads(raw) == _EXPECTED_EC
        and evidence.get("ec_sources") == _EXPECTED_EC["sources"]
    )


def reviewed_component_accession_alias(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    """Verify one immutable alias pair while keeping the independent EC donor excluded."""
    if not (
        _SUBCLASS.items() <= evidence.items() and _ASSIGNMENT.items() <= row.items()
    ):
        return False
    links = _reported_links(row)
    return all(
        (
            bool(links) and all(link == _PRIMARY for link in links),
            _matches_supplied_scope(row),
            _has_alias_proof_shape(row),
            _exact_ec_decision(row, evidence),
        )
    )


def consistent_subclass_uniprot_links(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    """Require literal accession agreement or the one verified same-protein alias."""
    return all(
        link == evidence["accession"] for link in _reported_links(row)
    ) or reviewed_component_accession_alias(row, evidence)


def reviewed_projected_accession_alias(row: Mapping[str, object]) -> bool:
    """Recheck the exact alias before reconstructing the compact Gold component."""
    raw = row.get("target_subclass_evidence")
    if not isinstance(raw, str):
        return False
    try:
        evidence = json.loads(raw)
    except ValueError:
        return False
    return isinstance(evidence, dict) and reviewed_component_accession_alias(
        row, evidence
    )
