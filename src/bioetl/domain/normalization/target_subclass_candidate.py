"""Internal consistency of a candidate V37 replay against its trusted projection.

The caller supplies an independent projection from the pinned reference. Neither
a version marker in an imported row nor a new content hash is an admission.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import (
    row_accessions,
    transporter_subgroup,
)

_FIELDS = frozenset(target_classification_fields_for_version("3.7.0"))
_PROVIDER = "GtoPdb"
_QUALIFIED = "chembl.target."
_TRANSPORT = "Transporter"
_LOCAL_RULE = "target-subclass-1.1.0"
_TRANSPORT_RULE = "gtopdb-2026.3.1-transporter-groups-v1"
_FALLBACK_REASONS = {
    "other_transporter_branch",
    "conflicting_transporter_branches",
    "transporter_class_only",
}


def _present(value: object) -> bool:
    return value is not None and not (isinstance(value, float) and math.isnan(value))


def _scope_values(row: Mapping[str, object], key: str) -> list[object]:
    return [row[k] for k in (key, _QUALIFIED + key) if _present(row.get(k))]


def _matches_field(row: Mapping[str, object], key: str, expected: str | None) -> bool:
    # A missing key does not stand for an explicitly sealed null.
    if key not in row:
        return False
    return all(
        (row[k] if _present(row[k]) else None) == expected
        for k in (key, _QUALIFIED + key)
        if k in row
    )


def _same_scope(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    for name, key in (("target_id", "target_id"), ("target_type", "entity")):
        values = _scope_values(row, name)
        if not values or any(v != evidence[key] for v in values):
            return False
    for name, key in (
        ("primary_component_id", "component_id"),
        ("taxonomy_id", "taxon"),
    ):
        ids = _scope_values(row, name)
        expected = normalize_target_taxon_id(evidence[key])
        if (
            not ids
            or not expected
            or any(normalize_target_taxon_id(v) != expected for v in ids)
        ):
            return False
    if any(
        _present(row.get(k)) and row[k] != evidence["accession"]
        for k in (
            "uniprot_accession",
            "uniprot.protein.accession",
            "uniprot.idmapping.uniprot_accession",
        )
    ):
        return False
    accessions = _scope_values(row, "component_accessions")
    return bool(accessions and evidence["accession"]) and all(
        row_accessions({"component_accessions": value}) == [evidence["accession"]]
        for value in accessions
    )


def _transport(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    label = row["target_working_subclass"]
    if row["target_subclass_status"] == "fallback":
        return (
            label == "Other Transporter"
            and row["target_subgroup"] is None
            and evidence["reason"] in _FALLBACK_REASONS
        )
    return (
        label in {"ABC", "SLC", "P-type ATPases", "F-type ATPases", "V-type ATPases"}
        and evidence["reason"] == "reviewed_transporter_branch"
        and row["target_subgroup"]
        == transporter_subgroup(row["iuphar_family_paths"], str(label))
    )


def _provider_local(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    parent = row.get("effective_class")
    if not (
        evidence.get("provider_source") == _PROVIDER
        and evidence["release"] == "2026.3.1"
        and row["iuphar_match_status"] == "matched"
        and row["iuphar_class"] == parent
    ):
        return False
    rule = evidence["rule_version"]
    if rule == _TRANSPORT_RULE:
        return parent == _TRANSPORT and _transport(row, evidence)
    if rule != _LOCAL_RULE or evidence["taxon"] != "9606":
        return False
    if parent == _TRANSPORT:
        return _transport(row, evidence)
    return (
        row["target_subclass_status"] == "local"
        and parent == "Ion Channel"
        and row["target_subgroup"] is None
        and evidence["reason"] == "family_consensus_ion_channel"
    )


def _enzyme(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    ec = json.loads(str(row["ec_evidence"]))
    return (
        row["effective_class"] == "Enzyme"
        and evidence["rule_version"] == "enzyme-ec-subclasses-1.2.0"
        and evidence.get("ec_assignment_status") == row["ec_assignment_status"]
        and evidence.get("ec_sources") == ec["sources"]
        and all(
            ec[k] == evidence[k]
            for k in ("target_id", "component_id", "taxon", "accession", "entity")
        )
        and evidence["reason"]
        in {
            "confirmed_ec_group",
            "multiple_confirmed_ec_subclasses",
            "same_protein_reviewed_form",
        }
    )


def _assignment(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    source = evidence["source"]
    if row["target_subclass_status"] == "official":
        return (
            row["effective_class"] == row["iuphar_class"]
            and row["iuphar_match_status"] == "matched"
            and evidence["rule_version"] == "target-subclass-1.0.0"
            and evidence["reason"]
            in {"direct_provider_type", "direct_provider_family_type"}
        )
    if source == "BioETL":
        return _provider_local(row, evidence)
    if row["target_subclass_status"] != "local" or row["target_subgroup"] is not None:
        return False
    if source == "BioETL reviewed EC":
        return _enzyme(row, evidence)
    return (
        source == "BioETL reviewed protein group"
        and row["effective_class"] == "Other Protein Target"
        and evidence["rule_version"] == "other-protein-groups-1.0.0"
        and evidence["reason"] == "independent_exact_protein_review"
        and evidence.get("admission") == "candidate"
        and evidence.get("reviewed_group") == row["target_working_subclass"]
    )


def matches_candidate(
    row: Mapping[str, object], accepted: Mapping[str, str | None]
) -> bool:
    """Check the entire sealed decision and both forms of its business keys."""
    if not _FIELDS.issubset(accepted) or not all(
        _matches_field(row, name, value) for name, value in accepted.items()
    ):
        return False
    evidence = json.loads(str(row["target_subclass_evidence"]))
    if not (
        valid_ec_decision(row)
        and evidence["profile_sha256"] == row["target_class_profile_sha256"]
        and evidence["provider_target_id"] == row["iuphar_target_id"]
        and evidence["snapshot_id"]
    ):
        return False
    # An abstention on a fully identified protein still owns its scope.
    scoped = bool(evidence["component_id"] and evidence["accession"])
    if scoped and not _same_scope(row, evidence):
        return False
    if row["target_working_subclass"] is None:
        return True
    return (
        scoped
        and evidence.get("admission") != "No-Go"
        and evidence["scope"] == "target"
        and _assignment(row, evidence)
    )
