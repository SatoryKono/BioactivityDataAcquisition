"""Validate effective subclass decisions on the published Composite Gold shape."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.target_ec_decision import (
    _records,
    _validate_source_scope,
    valid_ec_decision,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_reviewed_accession_alias import (
    reviewed_projected_accession_alias,
)
from bioetl.domain.normalization.target_working_subclass_sync import (
    owner_evidence,
    owner_validation_input,
)


def _has_bound_observation(evidence: Mapping[str, object]) -> bool:
    for source in _records(evidence["sources"]):
        try:
            _validate_source_scope(source, evidence)
        except ValueError:
            continue
        return True
    return False


def _matches_projected_target(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    return (
        bool(row.get("target_id"))
        and row.get("target_id") == evidence.get("target_id")
        and (
            row.get("uniprot_accession") in (None, evidence.get("accession"))
            or reviewed_projected_accession_alias(row)
        )
    )


def _component_fields(evidence: Mapping[str, object]) -> dict[str, object]:
    if evidence.get("entity") != "SINGLE PROTEIN" or not all(
        evidence.get(field) for field in ("accession", "component_id", "taxon")
    ):
        return {}
    return {
        "component_accessions": [evidence["accession"]],
        "primary_component_id": evidence["component_id"],
        "taxonomy_id": evidence["taxon"],
    }


def _projected_component_fields(row: Mapping[str, object]) -> dict[str, object]:
    raw = row.get("ec_evidence")
    if not isinstance(raw, str) or not valid_ec_decision(row):
        return {}
    evidence = json.loads(raw)
    if not _matches_projected_target(row, evidence) or not _has_bound_observation(
        evidence
    ):
        return {}
    return _component_fields(evidence)


def valid_projected_effective_subclasses(
    row: Mapping[str, object],
    *,
    projection_version: str = EFFECTIVE_SUBCLASS_VERSION,
    owner_layer: str | None = None,
) -> bool:
    """Recover the component scope from the independently bound EC observation."""
    try:
        original = owner_validation_input(
            row,
            None,
            layer=owner_layer,
            allow_unchanged=projection_version == EFFECTIVE_SUBCLASS_V4_VERSION,
        )
        if original is None:
            return False
        row, _ = original
        if owner_evidence(row):
            return valid_effective_subclasses(
                row, projection_version=projection_version, owner_layer=owner_layer
            )
    except (TypeError, ValueError):
        return False
    if row.get("effective_class") in {"Enzyme", "Transporter", "Ion Channel"}:
        row = {**row, **_projected_component_fields(row)}
    return valid_effective_subclasses(
        row, projection_version=projection_version, owner_layer=owner_layer
    )
