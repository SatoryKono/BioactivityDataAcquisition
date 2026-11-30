"""Load pinned profiles without treating a caller's completeness flag as proof."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from iuphar_target_class.identifier_roles import normalize_hgnc_ids
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
)
from iuphar_target_class.reference_catalog import (
    FamilyEdge,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
)
from iuphar_target_class.reviewed_catalog import merge_reviewed_catalog
from iuphar_target_class.snapshot import Completeness, assess_completeness

from ._manifest import (
    checked_bytes,
    checked_document,
    header,
    referenced_path,
    require_sha256,
    text,
)
from ._official_targets_csv import _groups, _read_export
from ._snapshot_payloads import (
    identifier,
    parse_target_payloads,
    parse_target_species_payloads,
)
from .snapshot_models import (
    OUTPUT_NAMES,
    REQUIRED_ACCEPTANCE_CHECKS,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
)
from .snapshot_payload import SNAPSHOT_FORMAT, verify_snapshot_sources
from .snapshot_reviewed_inputs import parse_reviewed_inputs


def _required_strings(document: Mapping[str, object], key: str) -> tuple[str, ...]:
    values = document.get(key)
    if (
        not isinstance(values, list)
        or not values
        or any(not isinstance(item, str) or not item for item in values)
    ):
        raise ValueError(f"expected a nonempty string list: {key}")
    if len(values) != len(set(values)):
        raise ValueError(f"duplicate scope entry: {key}")
    return tuple(values)


def _completeness(
    document: Mapping[str, object],
    snapshot_rows: int,
    actual_types: frozenset[str],
) -> Completeness:
    expected = document.get("expected_target_count")
    if isinstance(expected, bool) or not isinstance(expected, int) or expected <= 0:
        raise ValueError("snapshot needs a positive expected target count")
    required_types = frozenset(_required_strings(document, "required_target_types"))
    return assess_completeness(
        coverage_approved=_has_reference(document, "coverage_approval_reference"),
        required_types_loaded=required_types.issubset(actual_types),
        pagination_complete=document.get("pagination_complete") is True,
        transport_or_schema_errors=False,
        totals_match=expected == snapshot_rows,
        provider_versions=text(document, "provider_versions"),
        version_limitation_recorded=_has_reference(
            document, "version_limitation_reference"
        ),
    )


def _has_reference(document: Mapping[str, object], key: str) -> bool:
    value = document.get(key)
    if value is None:
        return False
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid IUPHAR approval reference: {key}")
    return True


def load_snapshot_manifest(path: Path, expected_sha256: str) -> LoadedIupharSnapshot:
    """Validate bytes, scope and projections before indexing the pinned release."""
    path = path.resolve()
    document = checked_document(path, expected_sha256)
    header(document, "bioetl_iuphar_snapshot", versions=(1, 2))
    if document["schema_version"] == 2:
        return _load_current_snapshot(path, expected_sha256, document)
    if document.get("format") != "gtopdb_target_payload_v1":
        raise ValueError("unsupported frozen target payload format")
    targets_path, targets_hash = referenced_path(path.parent, document.get("targets"))
    catalog, annotations = parse_target_payloads(
        checked_bytes(targets_path, targets_hash)
    )
    species = frozenset(
        identifier(item) for item in _required_strings(document, "species_taxon_ids")
    )
    if any(row.species not in species for row in catalog):
        raise ValueError("provider target lies outside declared snapshot species")
    completeness = _completeness(
        document,
        len(catalog),
        frozenset(
            item.type_raw.strip().lower()
            for item in annotations.values()
            if item.type_raw
        ),
    )
    snapshot = IndexedSnapshot.from_approved_gtopdb(
        snapshot_id=text(document, "snapshot_id"),
        release=text(document, "provider_release"),
        complete=completeness.complete,
        catalog=catalog,
        annotations=annotations,
    )
    return LoadedIupharSnapshot(
        snapshot,
        completeness,
        require_sha256(expected_sha256),
        path.as_uri(),
        text(document, "retrieved_at"),
        species,
        MappingProxyType(document),
    )


def attach_official_hgnc(
    catalog: tuple[CatalogTarget, ...], source: bytes, release: str
) -> tuple[CatalogTarget, ...]:
    """Bind HGNC IDs and full names from the same verified provider rows."""
    groups = _groups(_read_export(source, release))
    result = []
    for target in catalog:
        row = groups[target.target_id][0][1]
        abbreviations = {
            (row.get("Target abbreviated name") or "").casefold(),
            (target.gene_symbol or "").casefold(),
        }
        full_names = tuple(
            name
            for key in ("Target name", "Target systematic name")
            if (name := row.get(key)) and name.casefold() not in abbreviations
        )
        result.append(
            replace(
                target,
                full_names=full_names,
                hgnc_ids=normalize_hgnc_ids(row.get("HGNC id"))
                if target.species == "9606"
                else target.hgnc_ids,
            )
        )
    return tuple(result)


def _load_current_snapshot(
    path: Path, expected_sha256: str, document: Mapping[str, object]
) -> LoadedIupharSnapshot:
    if document.get("format") != SNAPSHOT_FORMAT:
        raise ValueError("unsupported source-verified snapshot format")
    targets_path, targets_hash = referenced_path(path.parent, document.get("targets"))
    raw = checked_bytes(targets_path, targets_hash)
    evidence, projection, reviewed_inputs = verify_snapshot_sources(
        document, path.parent, raw
    )
    audit_path, audit_hash = referenced_path(
        path.parent, document.get("projection_audit")
    )
    if checked_bytes(audit_path, audit_hash) != projection.audit:
        raise ValueError("snapshot projection audit differs from source accounting")
    catalog, annotations = parse_target_species_payloads(raw)
    projected_official_species = frozenset(taxon for _, taxon in annotations)
    catalog = attach_official_hgnc(
        catalog, evidence.raw_artifacts["targets_csv"], evidence.provider_release
    )
    reviewed = parse_reviewed_inputs(reviewed_inputs) if reviewed_inputs else None
    anchors = {}
    if reviewed is not None:
        merged = merge_reviewed_catalog(
            catalog, annotations, reviewed.catalog, reviewed.annotations
        )
        catalog, annotations, anchors = (
            merged.catalog,
            merged.annotations,
            merged.anchor_refs,
        )
    completeness = Completeness(
        True,
        True,
        False,
        projection.allows_not_found,
        "verified reviewed family-only scope; global absence "
        + ("covered" if projection.allows_not_found else "not established"),
    )
    snapshot = IndexedSnapshot.from_approved_gtopdb(
        snapshot_id=text(document, "snapshot_id"),
        release=evidence.provider_release,
        complete=completeness.allows_not_found,
        admission_complete=completeness.complete,
        catalog=catalog,
        annotations={},
        species_annotations=annotations,
        reviewed_classes=reviewed.local_classes if reviewed is not None else None,
    )
    official_species = frozenset(
        identifier(value)
        for value in _required_strings(evidence.scope, "species_taxon_ids")
    )
    if anchors:
        snapshot = replace(
            snapshot,
            reviewed_anchors=anchors,
            official_species=projected_official_species,
        )
    return LoadedIupharSnapshot(
        snapshot,
        completeness,
        require_sha256(expected_sha256),
        path.as_uri(),
        evidence.retrieved_at,
        official_species,
        MappingProxyType(dict(document)),
    )


__all__ = [
    "OUTPUT_NAMES",
    "REQUIRED_ACCEPTANCE_CHECKS",
    "IsolatedExtendedCandidate",
    "IsolatedExtendedQualification",
    "LoadedIupharProfile",
    "LoadedIupharSnapshot",
    "load_isolated_extended_candidate",
    "load_isolated_extended_qualification",
    "load_snapshot_manifest",
    "parse_target_payloads",
]

_EXTENDED_FAMILY_CSV = "_IUPHAR_family.csv"
_EXTENDED_TARGET_CSV = "_IUPHAR_target.csv"


@dataclass(frozen=True, slots=True)
class IsolatedExtendedCandidate:
    """Unreviewed CSV facts, not a production profile or accepted reference."""

    snapshot_bytes: bytes
    profile_sha256: str
    snapshot_sha256: str


@dataclass(frozen=True, slots=True)
class IsolatedExtendedQualification:
    """Candidate facts for isolated experiments, not a curation decision."""

    candidate: IsolatedExtendedCandidate
    reference: AcceptedReference
    snapshot: IndexedSnapshot


def load_isolated_extended_qualification(
    path: Path, expected_sha256: str, *, usage: str, limits: Limits
) -> IsolatedExtendedQualification:
    """Build an incomplete qualification-only index from verified literal facts.

    The kernel's AcceptedReference is a computational container here, not a
    claim of curator acceptance. Its unscoped memberships remain taxon=None;
    unresolved type ledger entries are retained only in candidate bytes.
    Limits are supplied by the qualification caller, not inferred from the CSV.
    """
    candidate = load_isolated_extended_candidate(path, expected_sha256, usage=usage)
    document = json.loads(candidate.snapshot_bytes)
    families = []
    edges = []
    memberships = []
    for relation in document["relations"]:
        provenance = relation["provenance"]
        for row in provenance["source_records"]:
            origin = Provenance(
                origin_group=provenance["source"],
                source_row=str(row),
                source_hash=provenance["source_sha256"],
                decision_ref="unreviewed:" + provenance["rule_version"],
            )
            if relation["kind"] == "family":
                families.append(
                    FamilyDefinition(relation["family_id"], relation["name"], origin)
                )
            elif relation["kind"] == "family_edge":
                edges.append(
                    FamilyEdge(
                        relation["child_family_id"],
                        relation["parent_family_id"],
                        origin,
                    )
                )
            elif relation["kind"] == "membership":
                memberships.append(
                    Membership(
                        relation["target_id"],
                        relation["family_id"],
                        None,
                        "target",
                        None,
                        origin,
                    )
                )
            else:
                raise ValueError("unsupported extended candidate relation")
    catalog = ReferenceCatalog((), tuple(memberships), tuple(edges), (), (), (), limits)
    reference = AcceptedReference("extended-v1", catalog, tuple(families))
    snapshot = IndexedSnapshot.build(
        snapshot_id="isolated-candidate:" + candidate.snapshot_sha256,
        mapping_version="extended-v1",
        complete=False,
        admission_complete=False,
        catalog=(),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(
        snapshot,
        reference_catalog=catalog,
        accepted_reference=reference,
        official_species=frozenset(),
    )
    return IsolatedExtendedQualification(candidate, reference, snapshot)


def load_isolated_extended_candidate(
    path: Path, expected_sha256: str, *, usage: str
) -> IsolatedExtendedCandidate:
    """Verify the EX-007 literal candidate for isolated qualification only.

    This deliberately returns bytes rather than an IndexedSnapshot or a profile:
    provenance-tracked CSV facts are not curator-approved relations.
    """
    if usage != "isolated_qualification":
        raise ValueError("extended candidate requires isolated_qualification usage")
    path = path.resolve()
    profile = checked_document(path, expected_sha256)
    header(profile, "bioetl_iuphar_extended_candidate_profile", versions=(2,))
    if (
        set(profile)
        != {
            "artifact",
            "schema_version",
            "data_version",
            "rule_version",
            "deterministic",
            "provenance_tracked",
            "curator_reviewed",
            "acceptance",
            "snapshot",
            "sources",
        }
        or profile.get("data_version") != "extended-v1"
        or profile.get("rule_version") != "ex-007-csv-literal-v2"
        or profile.get("deterministic") is not True
        or profile.get("provenance_tracked") is not True
        or profile.get("curator_reviewed") is not False
        or "acceptance" not in profile
        or profile["acceptance"] is not None
    ):
        raise ValueError("unsupported or accepted extended candidate")
    reference = profile.get("snapshot")
    if (
        not isinstance(reference, dict)
        or set(reference) != {"path", "sha256"}
        or reference.get("path") != "snapshot.json"
    ):
        raise ValueError("invalid extended candidate snapshot reference")
    snapshot_hash = require_sha256(reference.get("sha256"))
    snapshot_raw = checked_bytes(path.parent / "snapshot.json", snapshot_hash)
    sources = profile.get("sources")
    names = (_EXTENDED_FAMILY_CSV, _EXTENDED_TARGET_CSV)
    if not isinstance(sources, dict) or set(sources) != set(names):
        raise ValueError("invalid extended candidate source set")
    raw_sources = {}
    for name in names:
        source = sources[name]
        expected_path = f"../2026.3.1/sources/reviewed/{name}"
        if (
            not isinstance(source, dict)
            or set(source) != {"path", "sha256"}
            or source.get("path") != expected_path
        ):
            raise ValueError("invalid extended candidate source path")
        source_path = (path.parent / expected_path).resolve()
        expected_root = (path.parent.parent / "2026.3.1/sources/reviewed").resolve()
        if source_path.parent != expected_root:
            raise ValueError("extended candidate source escapes source directory")
        raw_sources[name] = checked_bytes(
            source_path, require_sha256(source.get("sha256"))
        )
    rebuilt = _rebuild_extended_candidate(raw_sources, sources)
    if snapshot_raw != rebuilt:
        raise ValueError("extended candidate differs from deterministic CSV rebuild")
    return IsolatedExtendedCandidate(
        snapshot_raw, require_sha256(expected_sha256), snapshot_hash
    )


def _add_extended_candidate_relations(
    facts: dict[tuple[str, ...], list[int]],
    row: dict[str, str],
    filename: str,
    number: int,
    *,
    family_source: bool,
) -> None:
    def add(kind: str, values: tuple[str, ...]) -> None:
        if all(values):
            facts.setdefault((kind, *values, filename), []).append(number)

    targets = [value.strip() for value in row["target_id"].split("|")]
    families = [value.strip() for value in row["family_id"].split("|")]
    if family_source:
        family_id = row["family_id"].strip()
        add("family", (family_id, row["family_name"].strip()))
        for parent in row["parent_family_id"].split("|"):
            add("family_edge", (family_id, parent.strip()))
    if len(targets) == 1 or len(families) == 1:
        for target_id in targets:
            for family_id in families:
                add("membership", (target_id, family_id))


def _collect_extended_candidate_facts(
    raw_sources: Mapping[str, bytes],
) -> tuple[dict[tuple[str, ...], list[int]], dict[tuple[str, ...], list[int]]]:
    """Collect literal relations and type evidence from the verified CSVs."""
    facts: dict[tuple[str, ...], list[int]] = {}
    ledger: dict[tuple[str, ...], list[int]] = {}
    headers = {
        _EXTENDED_FAMILY_CSV: (
            "family_id",
            "family_name",
            "family_name_backup",
            "parent_family_id",
            "subfamily_id",
            "target_id",
            "type",
            "type_index",
            "Type_name",
        ),
        _EXTENDED_TARGET_CSV: (
            "ensembl_gene",
            "entrez_gene",
            "Type_name",
            "type_index",
            "type",
            "target_name",
            "target_id",
            "synonyms",
            "swissprot",
            "subunit_id",
            "name",
            "HGNC_NAME",
            "HGNC_ID",
            "gene_name",
            "family_name",
            "family_id",
        ),
    }

    family, target = _EXTENDED_FAMILY_CSV, _EXTENDED_TARGET_CSV
    for filename in (family, target):
        stream = io.StringIO(raw_sources[filename].decode("utf-8-sig"), newline="")
        reader = csv.DictReader(stream, strict=True)
        if tuple(reader.fieldnames or ()) != headers[filename]:
            raise ValueError(f"unexpected CSV headers: {filename}")
        for number, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"invalid CSV record {number}: {filename}")
            ledger.setdefault(
                (
                    filename,
                    row["target_id"],
                    row["family_id"],
                    row["type"],
                    row["Type_name"],
                    row["type_index"],
                ),
                [],
            ).append(number)
            _add_extended_candidate_relations(
                facts, row, filename, number, family_source=filename == family
            )
    return facts, ledger


def _rebuild_extended_candidate(
    raw_sources: Mapping[str, bytes], sources: Mapping[str, object]
) -> bytes:
    """Independently reproduce the explicitly versioned literal CSV projection."""
    facts, ledger = _collect_extended_candidate_facts(raw_sources)
    fields = {
        "family": ("family_id", "name"),
        "family_edge": ("child_family_id", "parent_family_id"),
        "membership": ("target_id", "family_id"),
    }

    def provenance(filename: str, rows: list[int]) -> dict[str, object]:
        source = sources[filename]
        assert isinstance(source, dict)
        return {
            "source": source["path"],
            "source_sha256": source["sha256"],
            "source_records": rows,
            "rule_version": "ex-007-csv-literal-v2",
            "data_version": "extended-v1",
        }

    relations = []
    for key, rows in sorted(facts.items()):
        kind, *parts, filename = key
        relation: dict[str, object] = {
            "kind": kind,
            **dict(zip(fields[kind], parts, strict=True)),
        }
        if kind == "membership":
            relation.update(taxon=None, entity="target", component=None)
        relation["provenance"] = provenance(filename, rows)
        relations.append(relation)
    type_ledger = [
        {
            "target_id": target_id,
            "family_id": family_id,
            "type": type_value,
            "Type_name": type_name,
            "type_index": type_index,
            "status": "unresolved",
            "provenance": provenance(filename, rows),
        }
        for (
            filename,
            target_id,
            family_id,
            type_value,
            type_name,
            type_index,
        ), rows in sorted(ledger.items())
    ]
    snapshot = {
        "artifact": "bioetl_iuphar_extended_candidate_snapshot",
        "schema_version": 2,
        "data_version": "extended-v1",
        "acceptance": None,
        "deterministic": True,
        "provenance_tracked": True,
        "curator_reviewed": False,
        "source_record_numbering": "one-based CSV record number; header is record 1",
        "identity_edges": [],
        "coverage": [],
        "relations": relations,
        "type_ledger": type_ledger,
    }
    return (
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
