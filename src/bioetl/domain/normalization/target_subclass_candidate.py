"""Validate V37 against an independent pinned projection, never a new content hash."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization import target_curated_membership as curated
from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import (
    row_accessions,
    transporter_subgroup,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    NUCLEAR_RECEPTOR_SUBCLASS,
    WORKING_REVIEW_SOURCE,
    valid_reviewed_working_subclass,
)

type _Record = Mapping[str, object]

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


def _has_parent_or_no_labels(parent: object, labels: object) -> bool:
    return labels in (None, "[]") or (isinstance(parent, str) and bool(parent.strip()))


def matches_unprojected_subclasses(row: _Record) -> bool:
    """Keep the selected source labels unless an explicit projection replaces them."""
    current = row.get("effective_subclasses")
    if NUCLEAR_RECEPTOR_SUBCLASS in json.loads(str(current or "[]")):
        return False
    parent = row.get("effective_class")
    if parent not in ("Receptor", "Ion Channel", "Other Protein Target"):
        return _has_parent_or_no_labels(parent, current)
    source = row.get("effective_source")
    official = row.get("iuphar_subclasses", "[]")
    if row.get("target_subclass_status") == "official":
        expected = (parent, "iuphar_normalized", current)
        return (row.get("iuphar_class"), source, official) == expected
    # A compact row cannot prove an omitted nonempty local set.
    labels = {
        "iuphar_normalized": official,
        "local_rule": row.get("local_subclasses", "[]"),
    }
    return current == labels.get(str(source), "[]")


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


def _same_target(row: _Record, evidence: _Record) -> bool:
    for name, key in (("target_id", "target_id"), ("target_type", "entity")):
        values = _scope_values(row, name)
        if not values or any(v != evidence[key] for v in values):
            return False
    return True


def _same_identifier(row: _Record, name: str, value: object) -> bool:
    ids = _scope_values(row, name)
    expected = normalize_target_taxon_id(value)
    return bool(ids and expected) and all(
        normalize_target_taxon_id(v) == expected for v in ids
    )


def _consistent_uniprot_links(row: _Record, evidence: _Record) -> bool:
    return not any(
        _present(row.get(k)) and row[k] != evidence["accession"]
        for k in (
            "uniprot_accession",
            "uniprot.protein.accession",
            "uniprot.idmapping.uniprot_accession",
        )
    )


def _same_accession(row: _Record, evidence: _Record) -> bool:
    accessions = _scope_values(row, "component_accessions")
    return bool(accessions and evidence["accession"]) and all(
        row_accessions({"component_accessions": value}) == [evidence["accession"]]
        for value in accessions
    )


def _same_scope(row: _Record, evidence: _Record) -> bool:
    return (
        _same_target(row, evidence)
        and _same_identifier(row, "primary_component_id", evidence["component_id"])
        and _same_identifier(row, "taxonomy_id", evidence["taxon"])
        and _consistent_uniprot_links(row, evidence)
        and _same_accession(row, evidence)
    )


def _transport_fallback(row: _Record, evidence: _Record) -> bool:
    return (
        row["target_working_subclass"] == "Other Transporter"
        and row["target_subgroup"] is None
        and evidence["reason"] in _FALLBACK_REASONS
    )


def _transport(row: _Record, evidence: _Record) -> bool:
    label = row["target_working_subclass"]
    if row["target_subclass_status"] == "fallback":
        return _transport_fallback(row, evidence)
    return (
        label in {"ABC", "SLC", "P-type ATPases", "F-type ATPases", "V-type ATPases"}
        and evidence["reason"] == "reviewed_transporter_branch"
        and row["target_subgroup"]
        == transporter_subgroup(row["iuphar_family_paths"], str(label))
    )


def _matched_provider(row: _Record, evidence: _Record) -> bool:
    return (
        evidence.get("provider_source") == _PROVIDER
        and evidence["release"] == "2026.3.1"
        and row["iuphar_match_status"] == "matched"
        and row["iuphar_class"] == row.get("effective_class")
    )


def _ion_channel(row: _Record, evidence: _Record) -> bool:
    return (
        row["target_subclass_status"] == "local"
        and row.get("effective_class") == "Ion Channel"
        and row["target_subgroup"] is None
        and evidence["reason"] == "family_consensus_ion_channel"
    )


def _human_subclass(row: _Record, evidence: _Record) -> bool:
    if evidence["rule_version"] != _LOCAL_RULE or evidence["taxon"] != "9606":
        return False
    if row.get("effective_class") == _TRANSPORT:
        return _transport(row, evidence)
    return _ion_channel(row, evidence)


def _provider_local(row: _Record, evidence: _Record) -> bool:
    if not _matched_provider(row, evidence):
        return False
    if evidence["rule_version"] == _TRANSPORT_RULE:
        return row.get("effective_class") == _TRANSPORT and _transport(row, evidence)
    return _human_subclass(row, evidence)


def _matches_ec_evidence(row: _Record, evidence: _Record, ec: _Record) -> bool:
    return (
        evidence.get("ec_assignment_status") == row["ec_assignment_status"]
        and evidence.get("ec_sources") == ec["sources"]
        and all(
            ec[k] == evidence[k]
            for k in ("target_id", "component_id", "taxon", "accession", "entity")
        )
    )


def _enzyme(row: _Record, evidence: _Record) -> bool:
    ec = json.loads(str(row["ec_evidence"]))
    return (
        row["effective_class"] == "Enzyme"
        and evidence["rule_version"] == "enzyme-ec-subclasses-1.2.0"
        and _matches_ec_evidence(row, evidence, ec)
        and evidence["reason"]
        in {
            "confirmed_ec_group",
            "multiple_confirmed_ec_subclasses",
            "same_protein_reviewed_form",
        }
    )


def _official(row: _Record, evidence: _Record) -> bool:
    return (
        row["effective_class"] == row["iuphar_class"]
        and row["iuphar_match_status"] == "matched"
        and evidence["rule_version"] == "target-subclass-1.0.0"
        and evidence["reason"]
        in {"direct_provider_type", "direct_provider_family_type"}
    )


def _reviewed_protein_group(row: _Record, evidence: _Record) -> bool:
    return (
        row["effective_class"] == "Other Protein Target"
        and evidence["rule_version"] == "other-protein-groups-1.0.0"
        and evidence["reason"] == "independent_exact_protein_review"
        and evidence.get("admission") == "candidate"
        and evidence.get("reviewed_group") == row["target_working_subclass"]
    )


def _reviewed_assignment(row: _Record, evidence: _Record) -> bool:
    if row["target_subclass_status"] != "local" or row["target_subgroup"] is not None:
        return False
    if evidence["source"] == "BioETL reviewed EC":
        return _enzyme(row, evidence)
    return evidence[
        "source"
    ] == "BioETL reviewed protein group" and _reviewed_protein_group(row, evidence)


def _assignment(row: _Record, evidence: _Record) -> bool:
    source = evidence["source"]
    if row["target_subclass_status"] == "official":
        return _official(row, evidence)
    if source == curated.SOURCE:
        return curated.valid_curated(row, evidence)
    if source == "BioETL":
        return _provider_local(row, evidence)
    if source == WORKING_REVIEW_SOURCE:
        return valid_reviewed_working_subclass(row, evidence)
    return _reviewed_assignment(row, evidence)


def _unbound_axis(row: _Record, accepted: _Record, prefix: str) -> bool:
    """V37 cannot bind a role reference or even an empty gating claim."""
    role = prefix + "component_role_ref"
    gating = prefix + "gating_mechanism"
    return (
        gating in row
        or gating in accepted
        or role in accepted
        or _present(row.get(role))
    )


def _sealed_projection(row: _Record, accepted: Mapping[str, str | None]) -> bool:
    if _unbound_axis(row, accepted, "") or _unbound_axis(row, accepted, _QUALIFIED):
        return False
    return _FIELDS.issubset(accepted) and all(
        _matches_field(row, name, value) for name, value in accepted.items()
    )


def _bound_evidence(row: _Record, evidence: _Record) -> bool:
    return (
        valid_ec_decision(row)
        and evidence["profile_sha256"] == row["target_class_profile_sha256"]
        and evidence["provider_target_id"] == row["iuphar_target_id"]
        and bool(evidence["snapshot_id"])
    )


def _scoped_decision(row: _Record, evidence: _Record) -> bool:
    # An abstention on a fully identified protein still owns its scope.
    scoped = bool(evidence["component_id"] and evidence["accession"])
    if scoped and not _same_scope(row, evidence):
        return False
    if row["target_working_subclass"] is None:
        return True
    return _admitted_assignment(row, evidence, scoped)


def _admitted_assignment(row: _Record, evidence: _Record, scoped: bool) -> bool:
    return (
        scoped
        and evidence.get("admission") != "No-Go"
        and evidence["scope"] == "target"
        and _assignment(row, evidence)
    )


def matches_candidate(
    row: Mapping[str, object], accepted: Mapping[str, str | None]
) -> bool:
    """Check the entire sealed decision and both forms of its business keys."""
    if not _sealed_projection(row, accepted):
        return False
    evidence = json.loads(str(row["target_subclass_evidence"]))
    return _bound_evidence(row, evidence) and _scoped_decision(row, evidence)
