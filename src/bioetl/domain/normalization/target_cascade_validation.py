"""Validate V4 candidate evidence and distinguish it from V37 assignments."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from bioetl.domain.normalization import target_curated_membership as curated
from bioetl.domain.normalization.reference_ids import (
    agreed_target_id,
    normalize_target_taxon_id,
)
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_CATALOG_SHA256,
    CASCADE_EVIDENCE_FIELD,
    CASCADE_MODES,
    CASCADE_PARENTS,
    CASCADE_RULE,
    CASCADE_SOURCE,
    PROTEIN_CLASS_SHA256,
    STEP8_RULE,
    STEP8_SOURCE,
    STEP8_UNCHARACTERIZED,
    evidence_hash,
)
from bioetl.domain.normalization.target_effective_subclass_scope import row_accessions
from bioetl.domain.normalization.target_family_subclass_catalog import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)

type Row = Mapping[str, object]


def _valid_evidence_scope(row: Row, evidence: Row) -> bool:
    target = agreed_target_id(row)
    if target is None:
        return False
    required = {
        "source": CASCADE_SOURCE,
        "rule_version": CASCADE_RULE,
        "admission": "qualification_only",
        "entity": "SINGLE PROTEIN",
        "scope": "target",
        "target_id": target,
        "provider_target_id": row.get("iuphar_target_id"),
        "profile_sha256": row.get("target_class_profile_sha256"),
    }
    return all(
        (
            row.get("effective_subclass_projection_version")
            == EFFECTIVE_SUBCLASS_V4_VERSION,
            row.get(EFFECTIVE_SUBCLASS_V4_POLICY_FIELD)
            == EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
            required.items() <= evidence.items(),
            all(
                evidence.get(k)
                for k in ("component_id", "taxon", "accession", "snapshot_id")
            ),
        )
    )


def _optional_identity(value: object, expected: object) -> bool:
    return value is None or normalize_target_taxon_id(value) == expected


def _valid_component(row: Row, evidence: Row) -> bool:
    accessions = row.get("component_accessions")
    return all(
        (
            _optional_identity(
                row.get("primary_component_id"), evidence.get("component_id")
            ),
            _optional_identity(row.get("taxonomy_id"), evidence.get("taxon")),
            accessions is None or row_accessions(row) == [evidence.get("accession")],
            row.get("uniprot_accession") in (None, evidence.get("accession")),
        )
    )


def _positive_int(value: object) -> bool:
    return type(value) is int and value > 0


def _valid_protein_class(detail: Row, basis: str) -> bool:
    prefix, _, digest = basis.rpartition(":")
    class_id = detail.get("protein_class_id")
    level = detail.get("protein_class_level")
    return all(
        (
            detail.get("protein_class_catalog_sha256") == PROTEIN_CLASS_SHA256,
            _positive_int(class_id),
            type(level) is int,
            level in (1, 2, 3, 4, 5),
            prefix == f"ChEMBL_37:{class_id}:{level}",
            re.fullmatch(r"[0-9a-f]{64}", digest) is not None,
        )
    )


def _valid_rule(detail: Row, parent: str, label: str, step: int, basis: str) -> bool:
    if step == 0:
        return _valid_protein_class(detail, basis)
    if step == 7:
        return basis == "frozen_parent_mode" and CASCADE_MODES.get(parent) == label
    return True


def _valid_assignment(
    row: Row, evidence: Row, detail: Row, parent: str, label: str
) -> bool:
    step, basis = detail.get("step"), detail.get("basis")
    if (
        type(step) is not int
        or step not in range(0, 8)
        or not isinstance(basis, str)
        or not basis
    ):
        return False
    return _matching_assignment(row, evidence, detail, parent, label, step, basis)


def _matching_assignment(
    row: Row, evidence: Row, detail: Row, parent: str, label: str, step: int, basis: str
) -> bool:
    status = "fallback" if step == 7 else "local"
    return all(
        (
            _valid_rule(detail, parent, label, step, basis),
            row.get("target_subclass_status") == status,
            evidence.get("reason") == f"candidate_step_{step}",
            detail.get("catalog_sha256") == CASCADE_CATALOG_SHA256,
            detail.get("evidence_hash")
            == evidence_hash(
                evidence, parent=parent, label=label, step=step, basis=basis
            ),
        )
    )


def _valid_subclass(row: Row, parent: str, label: str) -> bool:
    return all(
        (
            CASCADE_PARENTS.get(label) == parent,
            json.loads(str(row.get("effective_subclasses"))) == [label],
            row.get("target_subgroup") is None,
        )
    )


def valid_cascade_projection(row: Row, evidence: Row) -> bool:
    """Validate the V4 candidate shape; exact source replay remains a write gate."""
    if not _valid_evidence_scope(row, evidence):
        return False
    parent, label = row.get("effective_class"), row.get("target_working_subclass")
    detail = evidence.get(CASCADE_EVIDENCE_FIELD)
    if (
        not isinstance(parent, str)
        or not isinstance(label, str)
        or not isinstance(detail, dict)
    ):
        return False
    return all(
        (
            _valid_component(row, evidence),
            _valid_subclass(row, parent, label),
            _valid_assignment(row, evidence, detail, parent, label),
        )
    )


def valid_step8_variant_b(row: Row, evidence: Row) -> bool:
    """Accept only the ADR-068 1.3.0 accounting fallback for a missing parent."""
    step8 = evidence.get("candidate_step8")
    parent = "Other Protein Target"
    label = STEP8_UNCHARACTERIZED
    return all(
        (
            evidence.get("source") == STEP8_SOURCE,
            evidence.get("rule_version") == STEP8_RULE,
            evidence.get("reason") == "candidate_step_8",
            evidence.get("admission") == "qualification_only",
            evidence.get("entity") == "SINGLE PROTEIN",
            evidence.get("scope") == "target",
            evidence.get("target_id") == agreed_target_id(row),
            evidence.get("provider_target_id") == row.get("iuphar_target_id"),
            evidence.get("profile_sha256") == row.get("target_class_profile_sha256"),
            row.get("effective_subclass_projection_version")
            == EFFECTIVE_SUBCLASS_V4_VERSION,
            row.get(EFFECTIVE_SUBCLASS_V4_POLICY_FIELD)
            == EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
            row.get("effective_class") == parent,
            row.get("target_working_subclass") == label,
            row.get("target_subclass_status") == "fallback",
            row.get("target_subgroup") is None,
            json.loads(str(row.get("effective_subclasses"))) == [label],
            isinstance(step8, dict)
            and step8.get("reason") == "UNKNOWN_PARENT"
            and step8.get("decision") == "variant_b_fallback"
            and step8.get("step") == 8,
            _valid_component(row, evidence),
            all(
                evidence.get(key)
                for key in ("component_id", "taxon", "accession", "snapshot_id")
            ),
        )
    )


def candidate_source_assignment(row: Row, evidence: Row) -> bool | None:
    """Return None for sources handled by the original V37 validation."""
    source = evidence.get("source")
    if source == CASCADE_SOURCE:
        return valid_cascade_projection(row, evidence)
    if source == STEP8_SOURCE:
        return valid_step8_variant_b(row, evidence)
    if source == curated.SOURCE:
        return curated.valid_curated(row, evidence)
    return None


def candidate_projection_match(row: Row, projection_version: str) -> bool | None:
    """Validate candidate source evidence only under the V4 projection contract."""
    if row.get("target_subclass_status") not in ("local", "fallback"):
        return None
    raw = row.get("target_subclass_evidence")
    if not isinstance(raw, str):
        return False
    evidence = json.loads(raw)
    if not isinstance(evidence, dict):
        return False
    matched = candidate_source_assignment(row, evidence)
    if matched is None:
        return None
    return all((matched, projection_version == EFFECTIVE_SUBCLASS_V4_VERSION))
