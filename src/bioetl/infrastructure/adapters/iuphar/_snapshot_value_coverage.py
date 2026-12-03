"""Verify bounded HGNC value claims against the complete pinned source closure.

This is a qualification-only contract. Missing source identity is uncertainty,
not evidence that an excluded target cannot collide with a claimed value.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

from iuphar_target_class.identifier_normalization import (
    approved_symbol_key,
    parse_approved_symbol,
)
from iuphar_target_class.reference_catalog import Scope
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._manifest import header, object_document, sha256
from ._official_target_projection import project_official_export
from ._official_targets_csv import (
    ACQUISITION_TARGETS_SOURCE,
    _official_record,
    _read_export,
)
from ._snapshot_review_validation import _FAMILY_CSV, _TARGET_CSV
from .supplemental_csv import parse_supplemental_csv

if TYPE_CHECKING:
    from ._snapshot_extended_review import ReviewedReferenceCatalog
    from .snapshot_evidence import SourceEvidence
    from .supplemental_csv import SupplementalRecord

_HUMAN_HGNC = Scope("hgnc", "name", "9606", "target")
_HUMAN_ANCHORS = {
    "swissprot": "Human SwissProt",
    "entrez_gene": "Human Entrez Gene",
    "ensembl_gene": "Human Ensembl Gene",
}
_MAX_SOURCE_BYTES = 32 * 1024 * 1024
_MAX_SOURCE_LINES = 100_000
_MAX_CLAIMS = 10_000
_MAX_SCAN_WORK = 1_000_000
_ProjectedTargets = dict[tuple[str, str], dict[str, str | None]]


class _ScanBudget:
    """Bound normalization, source-row visits, and indexed fan-out together."""

    def __init__(self) -> None:
        self.remaining = _MAX_SCAN_WORK

    def spend(self, amount: int) -> None:
        self.remaining -= amount
        if self.remaining < 0:
            raise ValueError("schema 4 source scan resource_limit")

    def text(self, value: str) -> None:
        # Long source fields can otherwise be normalized repeatedly per link.
        self.spend(1 + len(value) // 128)


def validate_value_coverage_bounds(
    doc: Mapping[str, object], sources: Mapping[str, bytes]
) -> None:
    """Reject excessive input before building CSV or claim indexes."""
    if set(sources) != {_TARGET_CSV, _FAMILY_CSV, ACQUISITION_TARGETS_SOURCE}:
        raise ValueError("schema 4 requires the complete pinned source set")
    if any(
        not isinstance(raw, bytes) or len(raw) > _MAX_SOURCE_BYTES
        for raw in sources.values()
    ):
        raise ValueError("schema 4 source resource_limit")
    # Bound CSV record allocation before parsing. Counting quoted newlines too
    # is conservative; CRLF counts as one line break rather than two.
    if (
        sum(
            raw.count(b"\n") + raw.count(b"\r") - raw.count(b"\r\n") + 1
            for raw in sources.values()
        )
        > _MAX_SOURCE_LINES
    ):
        raise ValueError("schema 4 source resource_limit")
    limits = doc.get("limits")
    records = limits.get("max_records") if isinstance(limits, dict) else None
    if type(records) is not int or records < 1:
        raise ValueError("schema 4 requires positive record limits")
    for name in (
        "coverage",
        "identity_edges",
        "memberships",
        "family_graph",
        "type_assertions",
        "ledger",
        "family_definitions",
        "type_pairs",
    ):
        rows = doc.get(name)
        # Search limits apply per exact lookup. The other relations include
        # whole-graph/dictionary consumers with their own global record limits.
        ceiling = (
            _MAX_CLAIMS
            if name in {"coverage", "identity_edges"}
            else min(records, _MAX_CLAIMS)
        )
        if not isinstance(rows, list) or len(rows) > ceiling:
            raise ValueError("schema 4 reviewed facts resource_limit")
    total_values = 0
    for row in cast("list[object]", doc["coverage"]):
        if isinstance(row, dict) and isinstance(row.get("covered_values"), list):
            total_values += len(row["covered_values"])
    if total_values > _MAX_CLAIMS:
        raise ValueError("schema 4 covered values resource_limit")


def _symbols(value: str, budget: _ScanBudget) -> set[str]:
    # Split before and after normalization so a malformed/encoded separator
    # cannot hide a collision in either source.
    budget.text(value)
    budget.spend(value.count("|"))
    result = set()
    for raw in value.split("|"):
        normalized = approved_symbol_key(raw)
        budget.spend(1 + normalized.count("|"))
        for part in normalized.split("|"):
            budget.text(part)
            result.add(approved_symbol_key(part))
    return result


def _symbol_key(value: str, budget: _ScanBudget) -> str:
    budget.text(value)
    return approved_symbol_key(value)


def _hgnc_ids(value: str, budget: _ScanBudget) -> set[str]:
    # Consider prefixed and list-shaped observations as potential conflicts;
    # the later source checks still require the exact supported ID format.
    budget.text(value)
    budget.spend(value.count("|"))
    result = set()
    for raw in value.split("|"):
        normalized = approved_symbol_key(raw)
        budget.spend(1 + normalized.count("|"))
        for part in normalized.split("|"):
            budget.text(part)
            token = part.strip().removeprefix("HGNC:").strip()
            if token:
                result.add(
                    (token.lstrip("0") or "0")
                    if token.isascii() and token.isdecimal()
                    else token
                )
    return result


def _claims(catalog: ReviewedReferenceCatalog, budget: _ScanBudget) -> set[str]:
    values: set[str] = set()
    for claim in catalog.coverage:
        budget.spend(1)
        if claim.scope != _HUMAN_HGNC or not claim.complete or not claim.covered_values:
            raise ValueError(
                "schema 4 supports only complete, nonempty human HGNC value claims"
            )
        for value in claim.covered_values:
            budget.text(value)
            symbol = parse_approved_symbol(value)
            if (
                symbol.value is None
                or len(symbol.value) > 128
                or symbol.value in values
            ):
                raise ValueError("invalid or duplicate covered HGNC value")
            values.add(symbol.value)
    if not values or catalog.ledger:
        raise ValueError("schema 4 requires value claims and no unverified ledger")
    return values


def _validate_evidence_acquisition(
    sources: Mapping[str, bytes],
    evidence: SourceEvidence,
) -> dict[str, object]:
    """Bind acquisition and coverage metadata to their exact source bytes."""
    if sources[ACQUISITION_TARGETS_SOURCE] != evidence.raw_artifacts.get("targets_csv"):
        raise ValueError("reviewed acquisition differs from verified evidence")
    if any(
        len(raw) > 8 * 1024 * 1024
        for raw in (evidence.acquisition_bytes, evidence.coverage_bytes)
    ):
        raise ValueError("schema 4 evidence resource_limit")
    if (
        sha256(evidence.acquisition_bytes) != evidence.acquisition_sha256
        or sha256(evidence.coverage_bytes) != evidence.coverage_sha256
    ):
        raise ValueError("source evidence digest mismatch")
    acquired = object_document(evidence.acquisition_bytes)
    covered = object_document(evidence.coverage_bytes)
    header(acquired, "bioetl_iuphar_acquisition")
    header(covered, "bioetl_iuphar_coverage")
    artifacts = acquired.get("raw_artifacts")
    target = artifacts.get("targets_csv") if isinstance(artifacts, dict) else None
    raw_targets = sources[ACQUISITION_TARGETS_SOURCE]
    if (
        not isinstance(target, dict)
        or target.get("sha256") != sha256(raw_targets)
        or type(target.get("byte_count")) is not int
        or target["byte_count"] != len(raw_targets)
        or acquired.get("source_format") != evidence.source_format
        or acquired.get("provider_release") != evidence.provider_release
        or covered.get("acquisition_sha256") != evidence.acquisition_sha256
    ):
        raise ValueError("source evidence acquisition differs from pinned bytes")
    return covered


def _validate_evidence_scope(
    covered: dict[str, object], evidence: SourceEvidence
) -> None:
    """Bind the in-memory scope and its review to the pinned coverage."""
    scope = covered.get("scope")
    if not isinstance(scope, dict) or canonical_json_bytes(
        scope
    ) != canonical_json_bytes(dict(evidence.scope)):
        raise ValueError("source evidence scope differs from pinned bytes")
    reference = covered.get("review")
    if not isinstance(reference, dict) or not isinstance(reference.get("path"), str):
        raise ValueError("source evidence scope review is missing")
    review_raw = evidence.coverage_files.get(Path(reference["path"]).as_posix())
    if (
        not isinstance(review_raw, bytes)
        or len(review_raw) > 8 * 1024 * 1024
        or sha256(review_raw) != reference.get("sha256")
    ):
        raise ValueError("source evidence scope review differs from pinned bytes")
    reviewed_scope = object_document(review_raw)
    header(reviewed_scope, "bioetl_iuphar_scope_review")
    if reviewed_scope.get(
        "acquisition_sha256"
    ) != evidence.acquisition_sha256 or reviewed_scope.get("scope_sha256") != sha256(
        canonical_json_bytes(scope)
    ):
        raise ValueError("source evidence scope review does not bind this scope")


def _validate_official_target(
    value: str, row: dict[str, str], projected: _ProjectedTargets, budget: _ScanBudget
) -> None:
    """Require an unambiguous projected human target for a claimed symbol."""
    target = row["Target id"]
    variant = projected.get((target, "9606"))
    hgnc_id = row.get("HGNC id", "")
    if (
        _symbols(row["HGNC symbol"], budget) != {value}
        or not hgnc_id.isascii()
        or not hgnc_id.isdecimal()
        or hgnc_id.startswith("0")
        or not row.get("Human SwissProt")
        or row.get("Subunit id")
        or row.get("Subunit name")
        or variant is None
        or _symbol_key(variant["geneSymbol"] or "", budget) != value
    ):
        raise ValueError("HGNC source target is excluded, ambiguous, or not human")


def _validate_supplemental_rows(
    value: str,
    rows: list[dict[str, str]],
    extra: list[Mapping[str, str]],
    budget: _ScanBudget,
) -> None:
    """Reject supplemental observations inconsistent with official targets."""
    ids = {row["Target id"]: row["HGNC id"] for row in rows}
    official_by_id = {row["Target id"]: row for row in rows}
    for row in extra:
        budget.text(row["target_id"])
        budget.text(row["HGNC_ID"])
        if (
            row["target_id"] not in ids
            or row["HGNC_ID"] != ids[row["target_id"]]
            or _symbol_key(row["gene_name"], budget) != value
            or row["subunit_id"]
            or _symbols(row["HGNC_NAME"], budget) != {value}
            or any(
                (_symbols(row[field], budget) - {""})
                - (
                    _symbols(
                        official_by_id[row["target_id"]].get(source_field, ""), budget
                    )
                    - {""}
                )
                for field, source_field in _HUMAN_ANCHORS.items()
            )
        ):
            raise ValueError("supplemental HGNC alternative is unresolved")


def _official_occurrences(
    official: list[dict[str, str]],
    records: Sequence[SupplementalRecord],
    values: set[str],
    max_records: int,
    budget: _ScanBudget,
) -> dict[str, list[dict[str, str]]]:
    """Find claimed symbols without discarding excluded or uncertain targets."""
    occurrences: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in official:
        symbols = _symbols(row.get("HGNC symbol", ""), budget)
        # A blank or malformed identity could hide any value, even for an
        # excluded target. Its omission is not a reviewed negative decision.
        if not symbols or any(parse_approved_symbol(s).value != s for s in symbols):
            raise ValueError(
                "official target lacks complete HGNC identity; coverage unproven"
            )
        for symbol in symbols & values:
            occurrences[symbol].append(row)
            if len(occurrences[symbol]) > max_records:
                raise ValueError("HGNC source records resource_limit")

    # Excluded complexes or supplemental subunits can hide an alternative even
    # when their top-level symbol differs. These sources do not prove its scope.
    budget.spend(len(official) + len(records))
    if any(row.get("Subunit id") or row.get("Subunit name") for row in official) or any(
        record.fields["subunit_id"] for record in records
    ):
        raise ValueError("source subunit uncertainty; coverage unproven")
    return occurrences


def _expand_official_occurrences(
    official: list[dict[str, str]],
    occurrences: dict[str, list[dict[str, str]]],
    max_records: int,
    budget: _ScanBudget,
) -> tuple[dict[str, set[str]], dict[tuple[str, str], set[str]]]:
    """Index shared HGNC IDs and human anchors as possible alternatives."""
    ids_to_values: dict[str, set[str]] = defaultdict(set)
    anchors_to_values: dict[tuple[str, str], set[str]] = defaultdict(set)
    for symbol, rows in occurrences.items():
        for row in rows:
            for hgnc_id in _hgnc_ids(row.get("HGNC id", ""), budget):
                ids_to_values[hgnc_id].add(symbol)
            for field, source_field in _HUMAN_ANCHORS.items():
                for token in _symbols(row.get(source_field, ""), budget) - {""}:
                    anchors_to_values[field, token].add(symbol)
    for row in official:
        symbols = _symbols(row["HGNC symbol"], budget)
        related: set[str] = set()
        for hgnc_id in _hgnc_ids(row.get("HGNC id", ""), budget):
            linked = ids_to_values.get(hgnc_id, set())
            budget.spend(len(linked))
            related.update(linked)
        for field, source_field in _HUMAN_ANCHORS.items():
            for token in _symbols(row.get(source_field, ""), budget) - {""}:
                linked = anchors_to_values.get((field, token), set())
                budget.spend(len(linked))
                related.update(linked)
        budget.spend(len(related))
        for symbol in related - symbols:
            occurrences[symbol].append(row)
            if len(occurrences[symbol]) > max_records:
                raise ValueError("HGNC source records resource_limit")
    return ids_to_values, anchors_to_values


def _supplemental_occurrences(
    records: Sequence[SupplementalRecord],
    values: set[str],
    ids_to_values: dict[str, set[str]],
    anchors_to_values: dict[tuple[str, str], set[str]],
    occurrences: dict[str, list[dict[str, str]]],
    max_records: int,
    budget: _ScanBudget,
) -> dict[str, list[Mapping[str, str]]]:
    """Find every supplemental record linked by a claimed identity or anchor."""
    supplemental: dict[str, list[Mapping[str, str]]] = defaultdict(list)
    for record in records:
        symbols = _symbols(record.fields["HGNC_NAME"], budget)
        if not symbols or any(parse_approved_symbol(s).value != s for s in symbols):
            raise ValueError(
                "supplemental target lacks complete HGNC identity; coverage unproven"
            )
        related = (symbols | _symbols(record.fields["gene_name"], budget)) & values
        for hgnc_id in _hgnc_ids(record.fields["HGNC_ID"], budget):
            linked = ids_to_values.get(hgnc_id, set())
            budget.spend(len(linked))
            related.update(linked)
        for field in _HUMAN_ANCHORS:
            for token in _symbols(record.fields[field], budget) - {""}:
                linked = anchors_to_values.get((field, token), set())
                budget.spend(len(linked))
                related.update(linked)
        budget.spend(len(related))
        for symbol in related:
            supplemental[symbol].append(record.fields)
            if (
                len(occurrences.get(symbol, ())) + len(supplemental[symbol])
                > max_records
            ):
                raise ValueError("HGNC source records resource_limit")
    return supplemental


def _validate_provenance(
    official: list[dict[str, str]],
    identity_rows: list[dict[str, object]],
    coverage_rows: list[dict[str, object]],
    budget: _ScanBudget,
) -> None:
    """Bind each claim and human HGNC edge to its exact official record."""
    for item in (
        *coverage_rows,
        *(
            r
            for r in identity_rows
            if r["scope"]
            == {
                "namespace": "hgnc",
                "field": "name",
                "taxon": "9606",
                "entity": "target",
                "component": None,
            }
        ),
    ):
        provenance = cast("dict[str, object]", item["provenance"])
        cited = _official_record(item, official)
        if provenance["source"] != ACQUISITION_TARGETS_SOURCE or cited is None:
            raise ValueError("HGNC claim requires an official source record")
        item_values = cast("list[str]", item.get("covered_values", [item.get("value")]))
        if not (
            _symbols(cited["HGNC symbol"], budget)
            & {_symbol_key(v, budget) for v in item_values}
        ):
            raise ValueError("HGNC provenance does not identify a claimed value")
        if "target_id" in item and item["target_id"] != cited["Target id"]:
            raise ValueError("HGNC edge provenance identifies another target")


def _declared_targets(
    catalog: ReviewedReferenceCatalog, values: set[str], budget: _ScanBudget
) -> dict[str, set[str]]:
    """Collect only declared human HGNC edges within the verified claims."""
    declared: dict[str, set[str]] = defaultdict(set)
    counts: dict[str, int] = defaultdict(int)
    for edge in catalog.identity_edges:
        budget.spend(1)
        if edge.scope != _HUMAN_HGNC:
            if edge.scope.namespace == "hgnc":
                raise ValueError(
                    "HGNC identity requires the verified human target scope"
                )
            continue
        value = _symbol_key(edge.value, budget)
        if value not in values:
            raise ValueError("HGNC edge is outside verified value claims")
        counts[value] += 1
        if counts[value] > catalog.limits.max_records:
            raise ValueError("HGNC reviewed records resource_limit")
        declared[value].add(edge.target_id)
    return declared


def validate_value_coverage(
    doc: dict[str, object],
    catalog: ReviewedReferenceCatalog,
    sources: Mapping[str, bytes],
    evidence: SourceEvidence,
) -> None:
    """Recompute every alternative, including excluded and unprojected targets."""
    validate_value_coverage_bounds(doc, sources)
    covered = _validate_evidence_acquisition(sources, evidence)
    _validate_evidence_scope(covered, evidence)
    budget = _ScanBudget()
    values = _claims(catalog, budget)
    declared = _declared_targets(catalog, values, budget)
    identity_rows = cast("list[dict[str, object]]", doc["identity_edges"])
    coverage_rows = cast("list[dict[str, object]]", doc["coverage"])
    official = _read_export(
        sources[ACQUISITION_TARGETS_SOURCE], evidence.provider_release
    )
    hgnc_scope = {
        "namespace": "hgnc",
        "field": "name",
        "taxon": "9606",
        "entity": "target",
        "component": None,
    }
    other_edges = sum(row["scope"] != hgnc_scope for row in identity_rows)
    memberships = len(cast("list[object]", doc["memberships"]))
    # Candidate compilation still scans official rows and reviewed assertions
    # for each non-HGNC edge/membership. Count raw rows, including duplicates;
    # HGNC edges use the indexed occurrence verification below instead.
    other_facts = other_edges + memberships
    if (len(official) + other_facts) * other_facts > _MAX_SCAN_WORK:
        raise ValueError("schema 4 source scan resource_limit")
    projection = project_official_export(evidence)
    projected = {
        (item["targetId"], item["taxonId"]): item
        for item in json.loads(projection.targets)
    }
    parsed = {
        name: parse_supplemental_csv(sources[name], name)
        for name in (_TARGET_CSV, _FAMILY_CSV)
    }
    records = parsed[_TARGET_CSV].records
    occurrences = _official_occurrences(
        official, records, values, catalog.limits.max_records, budget
    )
    ids_to_values, anchors_to_values = _expand_official_occurrences(
        official, occurrences, catalog.limits.max_records, budget
    )
    supplemental = _supplemental_occurrences(
        records,
        values,
        ids_to_values,
        anchors_to_values,
        occurrences,
        catalog.limits.max_records,
        budget,
    )

    for value in values:
        rows, extra = occurrences[value], supplemental[value]
        if len(rows) + len(extra) > catalog.limits.max_records:
            raise ValueError("HGNC source records resource_limit")
        targets = {row["Target id"] for row in rows}
        if not targets or len(targets) > catalog.limits.max_candidates:
            raise ValueError("HGNC targets missing or resource_limit")
        if declared[value] != targets:
            raise ValueError("HGNC claim omits or invents a source target")
        for row in rows:
            _validate_official_target(value, row, projected, budget)
        _validate_supplemental_rows(value, rows, extra, budget)

    _validate_provenance(official, identity_rows, coverage_rows, budget)
