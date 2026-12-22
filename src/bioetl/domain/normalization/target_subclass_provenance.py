"""Check V37 subclass evidence against independent component and source facts."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.target_cascade_validation import (
    candidate_source_assignment,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    L2A_PROFILE,
    L2B_PROFILE,
    L2C_PROFILE,
    OFFLINE_SUBCLASS_SNAPSHOT,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
)
from bioetl.domain.normalization.target_subclass_candidate import (
    _LOCAL_RULE,
    _TRANSPORT_RULE,
    _consistent_uniprot_links,
    _present,
    _same_accession,
    _same_identifier,
    _scope_values,
    matches_candidate,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    WORKING_REVIEW_RULE,
    WORKING_REVIEW_SOURCE,
)

type _Record = Mapping[str, object]

_DEFAULT_RULE = "target-subclass-1.0.0"
_PROTEIN_GROUP = "BioETL reviewed protein group"
_OFFLINE_PROFILES = frozenset(
    {
        L2A_PROFILE,
        L2B_PROFILE,
        L2C_PROFILE,
        "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477",  # pragma: allowlist secret  # 005
        "e1ad32a8dd861809e8d7608a79617d63ed2341e4d5b014b717100081cae0e1cf",  # pragma: allowlist secret  # L2D
    }
)
# The V3.1 configuration pins the operational snapshot separately.
# These public profile digests do not grant admission.
_OPERATIONAL_PROFILE = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"  # pragma: allowlist secret
_SNAPSHOTS: dict[object, str] = {
    **dict.fromkeys(_OFFLINE_PROFILES, OFFLINE_SUBCLASS_SNAPSHOT),
    _OPERATIONAL_PROFILE: FAMILY_SUBCLASS_SNAPSHOT,
}
_RULES: dict[object, str] = {
    None: _DEFAULT_RULE,
    "GtoPdb": _DEFAULT_RULE,
    WORKING_REVIEW_SOURCE: WORKING_REVIEW_RULE,
    "BioETL reviewed EC": "enzyme-ec-subclasses-1.2.0",
    _PROTEIN_GROUP: "other-protein-groups-1.0.0",
}


# RF-215 (#14830), ChEMBL 37: targets with a resolved component whose
# species group prevents EC from supplying an accession in compact Gold.
# These pins verify identity only and never authorize an assignment.
SPECIES_GROUP_COMPONENTS = {
    "CHEMBL2354313": ("140", "P0AD65", "2"),
    "CHEMBL2364668": ("2351", "P0AC13", "2"),
    "CHEMBL2364669": ("103", "P0ABQ4", "2"),
    "CHEMBL2364673": ("3160", "O13428", "5475"),
    "CHEMBL2364674": ("7860", "Q4WLT4", "5052"),
    "CHEMBL2364678": ("165", "P0AEK4", "2"),
    "CHEMBL2364679": ("7863", "Q4JEY0", "5550"),
    "CHEMBL2802": ("1132", "P43153", "2"),
    "CHEMBL3112388": ("8322", "A0ACD6B832", "1831"),  # pragma: allowlist secret
    "CHEMBL3308987": ("8732", "P09219", "2334"),
    "CHEMBL3308988": ("8734", "P07677", "2334"),
    "CHEMBL3308989": ("8733", "P00845", "2334"),
    "CHEMBL3833484": ("17107", "Q7T664", "169066"),
    "CHEMBL4252": ("2571", "Q44238", "232"),
    "CHEMBL4662935": ("17987", "P07813", "2"),
    "CHEMBL5465386": ("5279", "C7C422", "2"),
    "CHEMBL5465387": ("4821", "Q8GDC1", "2"),
    "CHEMBL6196145": ("27960", "P77432", "2"),
}


# Frozen Swiss-Prot entry versions of the reviewed ChEMBL 37 proteins.
REVIEWED_ENTRY_VERSIONS = {
    "CHEMBL1783": 279,
    "CHEMBL2108": 235,
    "CHEMBL2120": 261,
    "CHEMBL2139": 230,
    "CHEMBL2157": 256,
    "CHEMBL2165": 237,
    "CHEMBL2388": 195,
    "CHEMBL2582": 240,
    "CHEMBL2632": 227,
    "CHEMBL3460": 186,
    "CHEMBL3610": 249,
}


def _local_rule(row: _Record, evidence: _Record) -> str:
    reason = evidence["reason"]
    if reason == "family_consensus_ion_channel":
        return _LOCAL_RULE
    if (
        row.get("iuphar_subclasses") == "[]"
        and evidence["taxon"] == "9606"
        and reason != "conflicting_transporter_branches"
    ):
        return _LOCAL_RULE
    return _TRANSPORT_RULE


def _source_matches(row: _Record, evidence: _Record) -> bool:
    source = evidence["source"]
    if source == _PROTEIN_GROUP:
        entry = REVIEWED_ENTRY_VERSIONS.get(str(evidence["target_id"]))
        if entry is None:
            return False
        release = f"ChEMBL_37 / Swiss-Prot entry {entry}"
    else:
        release = FAMILY_SUBCLASS_RELEASE
    rule = _local_rule(row, evidence) if source == "BioETL" else _RULES.get(source)
    return evidence["release"] == release and evidence["rule_version"] == rule


def _ec_accession_matches(ec: _Record, evidence: _Record) -> bool:
    if ec["accession"] is not None:
        return ec["accession"] == evidence["accession"]
    key = (evidence["component_id"], evidence["accession"], evidence["taxon"])
    return (
        ec["reason"] == "target_taxon_not_specific"
        and SPECIES_GROUP_COMPONENTS.get(str(evidence["target_id"])) == key
    )


def _matches_observation(row: _Record, evidence: _Record) -> bool:
    # Compact Composite omits the primary columns but retains the EC observation.
    raw = row.get("ec_evidence")
    if not _present(raw):
        return bool(
            _scope_values(row, "primary_component_id")
            and _scope_values(row, "component_accessions")
        )
    ec = json.loads(str(raw))
    return all(
        ec[k] == evidence[k] for k in ("target_id", "component_id", "taxon")
    ) and _ec_accession_matches(ec, evidence)


def _matches_inputs(row: _Record, evidence: _Record) -> bool:
    if _scope_values(row, "primary_component_id") and not _same_identifier(
        row, "primary_component_id", evidence["component_id"]
    ):
        return False
    if _scope_values(row, "component_accessions") and not _same_accession(
        row, evidence
    ):
        return False
    return _consistent_uniprot_links(row, evidence)


def _matches_component(row: _Record, evidence: _Record) -> bool:
    # A historical projection may abstain from resolving the entire component.
    component, accession = evidence["component_id"], evidence["accession"]
    if component is None or accession is None:
        return component is None and accession is None
    return _matches_inputs(row, evidence) and _matches_observation(row, evidence)


def _matches_profile(row: _Record, evidence: _Record) -> bool:
    candidate = candidate_source_assignment(row, evidence)
    if candidate is not None:
        return candidate and _matches_inputs(row, evidence)
    return _standard_profile(row, evidence)


def _standard_profile(row: _Record, evidence: _Record) -> bool:
    profile = evidence["profile_sha256"] or row.get(
        "target_class_profile_sha256",
        row.get("chembl.target.target_class_profile_sha256"),
    )
    snapshot = _SNAPSHOTS.get(profile)
    if snapshot is None:
        return True
    if (evidence["profile_sha256"], evidence["snapshot_id"]) != (profile, snapshot):
        return False
    return _source_matches(row, evidence) and _matches_component(row, evidence)


def matches_subclass_provenance(
    row: _Record, accepted: Mapping[str, str | None] | None
) -> bool:
    """Prefer an independent replay, otherwise verify persisted V37 evidence."""
    if accepted is not None:
        return matches_candidate(row, accepted)
    # Pre-V37 contracts (e.g. Composite 1.4) do not store the EC axis.
    if "effective_subclass_projection_version" not in row:
        return True
    raw = row.get("target_subclass_evidence")
    return not _present(raw) or _matches_profile(row, json.loads(str(raw)))
