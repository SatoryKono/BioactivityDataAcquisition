"""Candidate family annotations with exact component and release provenance."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Literal

from .hierarchy import build_family_paths, is_synthetic_local_family_id
from .primary_component import project_primary_component
from .stage0.io import canonical_json_bytes

if TYPE_CHECKING:
    from .pipeline import BatchResult, IndexedSnapshot, RowResult

Level = Literal["family", "ancestor"]


@dataclass(frozen=True, slots=True, order=True)
class FamilyAssertion:
    """A reviewed, exact-scope assertion from a declared release."""

    target_id: str
    taxon: str
    accession: str
    component_id: str
    family_id: str
    graph_release: str
    rule_version: str
    source: str
    source_release: str
    evidence: str
    level: Level

    def __post_init__(self) -> None:
        if self.level not in ("family", "ancestor") or any(
            not isinstance(value, str) or not value.strip()
            for value in asdict(self).values()
        ):
            raise ValueError("family assertion requires level and exact-scope evidence")
        if is_synthetic_local_family_id(self.family_id):
            raise ValueError(
                "candidate graph assertion requires a reference family key"
            )


def parse_family_assertions(
    content: bytes, *, expected_sha256: str
) -> tuple[FamilyAssertion, ...]:
    """Load the frozen, versioned assertion input for a qualification run."""
    if sha256(content).hexdigest() != expected_sha256:
        raise ValueError("family assertion document digest mismatch")
    document = json.loads(content)
    if not isinstance(document, dict) or set(document) != {"version", "assertions"}:
        raise ValueError("invalid family assertion document")
    if document["version"] != "1.0.0" or not isinstance(document["assertions"], list):
        raise ValueError("unsupported family assertion document")
    try:
        return tuple(
            sorted({FamilyAssertion(**item) for item in document["assertions"]})
        )
    except TypeError as error:
        raise ValueError("invalid family assertion fields") from error


def _scope(row: RowResult) -> tuple[tuple[str, str, str, str] | None, str]:
    if row.validated.target_kind != "protein":
        return None, "candidate_requires_protein_entity"
    raw = row.validated.raw_fields
    target_id = raw.get("target_chembl_id")
    serialized = raw.get("source_business_data")
    if not target_id or not serialized:
        return None, "missing_source_business"
    try:
        business = json.loads(serialized)
    except ValueError:
        return None, "invalid_source_business"
    if not isinstance(business, dict) or business.get("target_id") != target_id:
        return None, "target_identity_mismatch"
    component = project_primary_component(business, taxon=row.validated.taxon)
    if component.features is None:
        return None, component.reason or "missing_primary_component"
    features = component.features
    return (target_id, features.taxon, features.accession, features.component_id), ""


def _decision(
    row: RowResult,
    snapshot: IndexedSnapshot,
    assertions: tuple[FamilyAssertion, ...],
) -> dict[str, object]:
    base: dict[str, object] = {
        "input_row_id": row.validated.input_row_id,
        "target_id": row.validated.raw_fields.get("target_chembl_id"),
        "graph_release": snapshot.mapping_version,
        "taxon": row.validated.taxon,
        "source_row_sha256": row.result.row_sha256,
    }
    if row.result.match_status in {"ambiguous", "identity_conflict"}:
        return {
            **base,
            "status": "conflicting",
            "reason": row.result.match_status,
            "target_candidates": sorted(row.result.candidate_target_ids),
            "evidence": sorted(row.result.match_evidence_ids),
        }
    if row.result.match_status == "contract_error":
        return {**base, "status": "unassigned", "reason": "contract_error"}
    if (
        row.validated.target_kind != "complex"
        and row.result.matched_target_id in snapshot.complex_ids
    ):
        return {
            **base,
            "status": "unassigned",
            "reason": "complex_annotation_for_protein",
            "provider_target_id": row.result.matched_target_id,
            "provider_release": row.provider_release,
        }
    provider = _official_decision(row, base)
    if provider is not None:
        return provider
    return _candidate_decision(row, snapshot, assertions, base)


def _official_decision(
    row: RowResult, base: dict[str, object]
) -> dict[str, object] | None:
    official = (
        tuple(
            path
            for path in row.direct.paths
            if not is_synthetic_local_family_id(path.family_id)
        )
        if row.direct is not None and row.result.match_status == "matched"
        else ()
    )
    if row.direct and row.direct.annotation_status == "conflicting":
        annotation = row.annotation
        return {
            **base,
            "status": "conflicting",
            "reason": "conflicting_provider_annotation",
            "provider_target_id": row.result.matched_target_id,
            "provider_release": row.provider_release,
            "provider_payload_sha256": annotation.payload_sha256
            if annotation
            else None,
            "source_type": annotation.type_raw if annotation else None,
            "source_type_name": annotation.iuphar_type_name if annotation else None,
            "source_family_ids": sorted(annotation.family_ids) if annotation else [],
            "paths": [asdict(path) for path in official],
        }
    if official:
        return {
            **base,
            "status": "official",
            "level": "family",
            "source": "GtoPdb",
            "provider_release": row.provider_release,
            "provider_target_id": row.result.matched_target_id,
            "rule_version": row.result.iuphar_mapping_version,
            "evidence": sorted(row.result.match_evidence_ids),
            "paths": [asdict(path) for path in official],
        }
    return None


def _candidate_decision(
    row: RowResult,
    snapshot: IndexedSnapshot,
    assertions: tuple[FamilyAssertion, ...],
    base: dict[str, object],
) -> dict[str, object]:
    key, reason = _scope(row)
    if key is None:
        return {**base, "status": "unassigned", "reason": reason}
    evidence = sorted(
        {
            item
            for item in assertions
            if (item.target_id, item.taxon, item.accession, item.component_id) == key
            and item.graph_release == snapshot.mapping_version
        }
    )
    if not evidence:
        return {**base, "status": "unassigned", "reason": "no_bound_family_assertion"}
    candidates = {(item.family_id, item.level) for item in evidence}
    sources = [asdict(item) for item in evidence]
    if len(candidates) != 1:
        return {
            **base,
            "status": "conflicting",
            "reason": "competing_assertions",
            "evidence": sources,
        }
    family_id, level = next(iter(candidates))
    graph = tuple(node for nodes in snapshot.families.values() for node in nodes)
    paths = build_family_paths(graph, (family_id,))
    if not isinstance(paths, tuple) or not paths:
        return {
            **base,
            "status": "unassigned",
            "reason": "family_not_valid_in_graph",
            "evidence": sources,
        }
    return {
        **base,
        "status": "candidate",
        "level": level,
        "reference_family_id": family_id,
        "paths": [asdict(path) for path in paths],
        "evidence": sources,
    }


def resolve_candidate_family(
    row: RowResult,
    snapshot: IndexedSnapshot,
    assertions: tuple[FamilyAssertion, ...] = (),
) -> dict[str, object]:
    """Evaluate one row against the same graph and release used for its match."""
    if row.result.snapshot_id != snapshot.snapshot_id:
        raise ValueError("result and family graph snapshot differ")
    if row.result.input_validation_status != "invalid_input" and (
        row.provider_release != snapshot.mapping_version
        or row.result.iuphar_mapping_version not in {None, snapshot.mapping_version}
    ):
        raise ValueError("result and family graph release differ")
    return _decision(row, snapshot, assertions)


def render_family_candidate_companion(
    batch: BatchResult,
    snapshot: IndexedSnapshot,
    assertions: tuple[FamilyAssertion, ...],
) -> bytes:
    """Serialize the optional candidate result without mutating kernel outputs."""
    return canonical_json_bytes(
        {
            "version": "1.0.0",
            "snapshot_id": snapshot.snapshot_id,
            "rows": [
                resolve_candidate_family(row, snapshot, assertions)
                for row in sorted(
                    batch.rows, key=lambda item: item.validated.input_row_id
                )
            ],
        }
    )
