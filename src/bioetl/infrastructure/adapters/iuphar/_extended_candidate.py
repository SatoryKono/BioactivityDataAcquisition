"""Verify isolated, unreviewed extended candidates."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
    resolve_reference_annotations,
    validate_reference_projection,
)
from iuphar_target_class.reference_catalog import (
    FamilyEdge,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
)

from ._extended_candidate_rebuild import (
    _EXTENDED_FAMILY_CSV,
    _EXTENDED_TARGET_CSV,
    _rebuild_extended_candidate,
)
from ._extended_candidate_scope import scoped_snapshot
from ._manifest import checked_bytes, checked_document, header, require_sha256
from .supplemental_csv import parse_supplemental_csv


@dataclass(frozen=True, slots=True)
class IsolatedExtendedCandidate:
    """Unreviewed CSV facts, not a production profile or accepted reference."""

    snapshot_bytes: bytes
    profile_sha256: str
    snapshot_sha256: str
    reference: AcceptedReference
    target_ids: tuple[str, ...] | None = None


def _candidate_facts(
    snapshot: bytes, limits: Limits
) -> tuple[list[FamilyDefinition], list[FamilyEdge], list[Membership]]:
    families: list[FamilyDefinition] = []
    edges: list[FamilyEdge] = []
    memberships: list[Membership] = []
    for relation in json.loads(snapshot)["relations"]:
        provenance = relation["provenance"]
        for row in provenance["source_records"]:
            if len(families) + len(edges) + len(memberships) >= limits.max_records:
                raise ValueError("extended candidate reference resource_limit")
            # Snapshot record numbers include the header; reviewed-input
            # provenance numbers only data records, as does supplemental_csv.
            origin = Provenance(
                provenance["source"],
                str(row - 1),
                provenance["source_sha256"],
                "unreviewed:" + provenance["rule_version"],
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
    return families, edges, memberships


def _check_projection(ref: AcceptedReference, target: str) -> None:
    projection = resolve_reference_annotations(
        (target,), ref, taxon=None, entity="target"
    )
    if projection.status in {"invalid_graph", "invalid_dictionary", "resource_limit"}:
        raise ValueError("extended candidate reference " + projection.status)
    validate_reference_projection(projection, ref)


def _verified_reference(snapshot: bytes, limits: Limits) -> AcceptedReference:
    families, edges, memberships = _candidate_facts(snapshot, limits)
    catalog = ReferenceCatalog((), tuple(memberships), tuple(edges), (), (), (), limits)
    reference = AcceptedReference("extended-v1", catalog, tuple(families))
    if (
        len(catalog.memberships) + len(catalog.family_graph) + len(families)
        > limits.max_records
    ):
        raise ValueError("extended candidate reference resource_limit")
    if not catalog.memberships:
        raise ValueError("extended candidate has no membership projection")

    # One full-catalog check validates every graph edge, including disconnected ones.
    _check_projection(reference, catalog.memberships[0].target_id)
    by_target = defaultdict(list)
    by_family = defaultdict(list)
    by_child = defaultdict(list)
    for membership in catalog.memberships:
        by_target[membership.target_id].append(membership)
    for family in families:
        by_family[family.family_id].append(family)
    for edge in catalog.family_graph:
        by_child[edge.child_family_id].append(edge)
    # A target's projection depends only on its memberships and their ancestors.
    # Narrowing the already-checked graph avoids rescanning all targets per target.
    for target, rows in by_target.items():
        pending = [row.family_id for row in rows]
        visited = set()
        local_edges = []
        while pending:
            node = pending.pop()
            if node in visited:
                continue
            visited.add(node)
            local_edges.extend(by_child[node])
            pending.extend(edge.parent_family_id for edge in by_child[node])
        local_families = tuple(f for node in visited for f in by_family[node])
        local_catalog = ReferenceCatalog(
            (), tuple(rows), tuple(local_edges), (), (), (), limits
        )
        _check_projection(
            AcceptedReference(reference.version, local_catalog, local_families), target
        )
    return reference


def _validate_profile(profile: Mapping[str, object]) -> None:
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


def _load_snapshot(path: Path, profile: Mapping[str, object]) -> tuple[bytes, str]:
    reference = profile.get("snapshot")
    if (
        not isinstance(reference, dict)
        or set(reference) != {"path", "sha256"}
        or reference.get("path") != "snapshot.json"
    ):
        raise ValueError("invalid extended candidate snapshot reference")
    snapshot_hash = require_sha256(reference.get("sha256"))
    snapshot_raw = checked_bytes(path.parent / "snapshot.json", snapshot_hash)
    return snapshot_raw, snapshot_hash


def _load_sources(
    path: Path, profile: Mapping[str, object]
) -> tuple[dict[str, bytes], Mapping[str, object]]:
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
        # DictReader skips blank records but reviewed-input numbering does not.
        # Reject such files before translating the candidate's record numbers.
        parse_supplemental_csv(raw_sources[name], name)
    return raw_sources, sources


def load_isolated_extended_candidate(
    path: Path,
    expected_sha256: str,
    *,
    usage: str,
    limits: Limits,
    target_ids: tuple[str, ...] | None = None,
) -> IsolatedExtendedCandidate:
    """Verify the EX-007 literal candidate for isolated qualification only.

    The reference is a computational container, not curator acceptance or
    production admission. Limits must be supplied by the caller. If targets are
    specified, only their memberships and complete ancestor closure are checked;
    the returned scope does not qualify other targets or disconnected graph nodes.
    Snapshot bytes retain header-inclusive source record numbers; the reference
    uses one-based data record numbers compatible with reviewed inputs.
    """
    if usage != "isolated_qualification":
        raise ValueError("extended candidate requires isolated_qualification usage")
    path = path.resolve()
    profile = checked_document(path, expected_sha256)
    header(profile, "bioetl_iuphar_extended_candidate_profile", versions=(2,))
    _validate_profile(profile)
    snapshot_raw, snapshot_hash = _load_snapshot(path, profile)
    raw_sources, sources = _load_sources(path, profile)
    rebuilt = _rebuild_extended_candidate(raw_sources, sources)
    if snapshot_raw != rebuilt:
        raise ValueError("extended candidate differs from deterministic CSV rebuild")
    scoped = (
        scoped_snapshot(snapshot_raw, target_ids, limits)
        if target_ids is not None
        else snapshot_raw
    )
    reference = _verified_reference(scoped, limits)
    return IsolatedExtendedCandidate(
        snapshot_raw,
        require_sha256(expected_sha256),
        snapshot_hash,
        reference,
        tuple(sorted(target_ids)) if target_ids is not None else None,
    )
