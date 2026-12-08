"""Verify retained primary records for the reviewed UMPS class and active form."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType

from defusedxml import ElementTree

_TARGET = "CHEMBL5216"
_ACCESSION = "P11172"
_COMPONENT = 3516
_TAXON = 9606
_NAME = "Uridine 5'-monophosphate synthase"
_RELEASE = "ChEMBL_37"
_ENTRY_VERSION = 249
_SEQUENCE_LENGTH = 480
_SEQUENCE_SHA256 = "c303d7e7724c7beedc8089712b3939a89de9ef2ec912b0e488240d9c7393bb88"  # pragma: allowlist secret
# EC reaction identifiers consist of four numerical hierarchy levels.
_REACTION_LEVELS = ((2, 4, 2, 10), (4, 1, 1, 23))
_CODES = frozenset(".".join(map(str, levels)) for levels in _REACTION_LEVELS)
_RELEASE_FILE = "chembl-release.json"
_TARGET_FILE = "chembl-target-5216.json"
_COMPONENT_FILE = "chembl-component-3516.json"
_CLASS_FILE = "chembl-protein-class-1.json"
_UNIPROT_FILE = "P11172.ebi.json"
_PUBLICATION_FILE = "pmid-8631878.xml"

_SOURCE_SHA256 = {
    _RELEASE_FILE: "29dc1fb09487a8d2962253a4d0d92c4ded0aa0d831effab42445d0c3483d4740",  # pragma: allowlist secret
    _TARGET_FILE: "bb81b902f572679456bd3b3ec5df8e17e594ccb31095d557b5e0c00a37fa4741",  # pragma: allowlist secret
    _COMPONENT_FILE: "acb38202e380178c0f1f3213b3c6cf9e730a02648128b509105a2da82551ceda",  # pragma: allowlist secret
    _CLASS_FILE: "dba76e79e8d29d31b814c22445b0257c571a5fbfad1d6bf53750888f0355daca",  # pragma: allowlist secret
    _UNIPROT_FILE: "dad869a3d77bd217fac356293b2f1d0c49245f70a9af939f1b66a55208148f75",  # pragma: allowlist secret
    _PUBLICATION_FILE: "57f3460504fdd6c33074584e118eaf5e23afe5bd39739f26bdc8bb5327a76888",  # pragma: allowlist secret
}
_IDENTITY_FILES = (_RELEASE_FILE, _TARGET_FILE, _COMPONENT_FILE)
_FORM_FILES = (_UNIPROT_FILE, _PUBLICATION_FILE)
REVIEWED_ENZYME_SOURCE_FILES = tuple(_SOURCE_SHA256)


@dataclass(frozen=True, slots=True)
class ReviewedEnzymeEvidence:
    """Distinct verified assertions for class membership and native activity."""

    class_verified: bool
    form_verified: bool
    class_reason: str
    form_reason: str
    source_hashes: Mapping[str, str]


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, object]]:
    return [_mapping(item) for item in value] if isinstance(value, list) else []


def _json_record(value: bytes) -> Mapping[str, object]:
    return _mapping(json.loads(value))


def _source_reason(
    sources: Mapping[str, bytes], observed: Mapping[str, str], required: tuple[str, ...]
) -> str | None:
    for name in required:
        if name not in sources:
            return "missing_reviewed_source"
        if observed[name] != _SOURCE_SHA256[name]:
            return "reviewed_source_sha256_mismatch"
    return None


def _source_identity(
    release: Mapping[str, object],
    target: Mapping[str, object],
    component: Mapping[str, object],
) -> bool:
    target_components = _entries(target.get("target_components"))
    if len(target_components) != 1:
        return False
    selected = target_components[0]
    return (
        release.get("chembl_db_version") == _RELEASE
        and target.get("target_chembl_id") == _TARGET
        and target.get("tax_id") == _TAXON
        and target.get("target_type") == "SINGLE PROTEIN"
        and target.get("pref_name") == _NAME
        and selected.get("component_id") == component.get("component_id") == _COMPONENT
        and selected.get("accession") == component.get("accession") == _ACCESSION
        and selected.get("component_type")
        == component.get("component_type")
        == "PROTEIN"
        and selected.get("relationship") == "SINGLE PROTEIN"
        and selected.get("component_description")
        == component.get("description")
        == _NAME
        and component.get("tax_id") == _TAXON
        and {"target_chembl_id": _TARGET} in _entries(component.get("targets"))
    )


def _source_class(
    component: Mapping[str, object], record: Mapping[str, object]
) -> bool:
    return (
        component.get("protein_classifications") == [{"protein_classification_id": 1}]
        and record.get("protein_class_id") == record.get("class_level") == 1
        and record.get("parent_id") == 0
        and record.get("pref_name") == "Enzyme"
        and record.get("replaced_by") is None
    )


def _component_codes(component: Mapping[str, object]) -> frozenset[object]:
    return frozenset(
        item["component_synonym"]
        for item in _entries(component.get("target_component_synonyms"))
        if item.get("syn_type") == "EC_NUMBER"
        and isinstance(item.get("component_synonym"), str)
    )


def _has_experimental_evidence(reaction: Mapping[str, object]) -> bool:
    return any(
        item.get("code") == "ECO:0000269"
        and _mapping(item.get("source")).get("name") == "PubMed"
        for item in _entries(reaction.get("evidences"))
    )


def _active_record(uniprot: Mapping[str, object]) -> bool:
    info = _mapping(uniprot.get("info"))
    return (
        uniprot.get("accession") == _ACCESSION
        and info.get("type") == "Swiss-Prot"
        and info.get("version") == _ENTRY_VERSION
        and _mapping(uniprot.get("organism")).get("taxonomy") == _TAXON
        and frozenset(
            reaction["ecNumber"]
            for item in _entries(uniprot.get("comments"))
            if item.get("type") == "CATALYTIC_ACTIVITY"
            and (reaction := _mapping(item.get("reaction")))
            and isinstance(reaction.get("ecNumber"), str)
            and _has_experimental_evidence(reaction)
        )
        == _CODES
    )


def matches_reviewed_sequence(value: object) -> bool:
    """Match the reviewed full-length sequence, after normalizing ASCII case."""
    return (
        isinstance(value, str)
        and value.isascii()
        and len(value) == _SEQUENCE_LENGTH
        and sha256(value.upper().encode("ascii")).hexdigest() == _SEQUENCE_SHA256
    )


def _source_form(
    target: Mapping[str, object],
    component: Mapping[str, object],
    uniprot: Mapping[str, object],
    publication: bytes,
) -> bool:
    sequence = _mapping(uniprot.get("sequence"))
    abstract = ElementTree.fromstring(publication)
    abstract_text = " ".join(abstract.itertext())
    return (
        _component_codes(_entries(target.get("target_components"))[0]) == _CODES
        and _component_codes(component) == _CODES
        and sequence.get("length") == _SEQUENCE_LENGTH
        and sequence.get("sequence") == component.get("sequence")
        and matches_reviewed_sequence(component.get("sequence"))
        and _active_record(uniprot)
        and abstract.findtext(".//PMID") == "8631878"
        and all(code in abstract_text for code in _CODES)
        and "native UMP synthase" in abstract_text
    )


def _decision_reasons(
    sources: Mapping[str, bytes], observed: Mapping[str, str]
) -> tuple[str | None, str | None]:
    identity_reason = _source_reason(sources, observed, _IDENTITY_FILES)
    if identity_reason is not None:
        return identity_reason, identity_reason

    release = _json_record(sources[_RELEASE_FILE])
    target = _json_record(sources[_TARGET_FILE])
    component = _json_record(sources[_COMPONENT_FILE])
    if not _source_identity(release, target, component):
        return "reviewed_source_identity_mismatch", "reviewed_source_identity_mismatch"

    class_reason = _source_reason(sources, observed, (_CLASS_FILE,))
    if class_reason is None and not _source_class(
        component, _json_record(sources[_CLASS_FILE])
    ):
        class_reason = "reviewed_chembl_class_mismatch"
    form_reason = _source_reason(sources, observed, _FORM_FILES)
    if form_reason is None and not _source_form(
        target,
        component,
        _json_record(sources[_UNIPROT_FILE]),
        sources[_PUBLICATION_FILE],
    ):
        form_reason = "reviewed_catalytic_form_mismatch"
    return class_reason, form_reason


def verify_reviewed_enzyme_sources(
    sources: Mapping[str, bytes],
) -> ReviewedEnzymeEvidence:
    """Verify digests before parsing the separate class and active-form records."""
    hashes = {
        name: sha256(sources[name]).hexdigest()
        for name in REVIEWED_ENZYME_SOURCE_FILES
        if name in sources
    }
    class_reason, form_reason = _decision_reasons(sources, hashes)
    return ReviewedEnzymeEvidence(
        class_verified=class_reason is None,
        form_verified=form_reason is None,
        class_reason=class_reason or "reviewed_chembl_class",
        form_reason=form_reason or "same_protein_reviewed_form",
        source_hashes=MappingProxyType(hashes),
    )
