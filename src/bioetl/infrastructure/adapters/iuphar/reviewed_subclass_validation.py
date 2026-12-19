"""Row and registry validation for owner-approved subclass decisions."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from .reviewed_subclass_types import (
    ALLOWED_PARENTS,
    EC_SOURCE_FIELDS,
    EXPECTED_PACKETS,
    PROPOSED_ONLY_PACKETS,
    REQUIRED_FIELDS,
    RegistryManifest,
    ReviewDecision,
)


def optional_text(value: str | None) -> str | None:
    return value or None


def pipe_tuple(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split("|") if part.strip())


def _require_fields(row: dict[str, str]) -> None:
    for field in REQUIRED_FIELDS:
        if not row.get(field):
            raise ValueError(
                f"missing required field {field} for {row.get('target_id')}"
            )


def _require_identity(row: dict[str, str]) -> None:
    if not row["taxon"].strip() or not row["component_id"].strip():
        raise ValueError(f"identity fields empty for {row['target_id']}")
    if not row["accession"].strip():
        raise ValueError(f"accession empty for {row['target_id']}")


def _require_parent(row: dict[str, str]) -> None:
    if row["parent"] not in ALLOWED_PARENTS:
        raise ValueError(f"unknown parent {row['parent']} for {row['target_id']}")


def validate_decision(row: dict[str, str]) -> ReviewDecision:
    _require_fields(row)
    if row["operation"] != "FILL_MISSING":
        raise ValueError(f"only FILL_MISSING allowed, got {row['operation']}")
    _require_identity(row)
    _require_parent(row)
    return ReviewDecision(
        decision_id=row["decision_id"],
        target_id=row["target_id"],
        version=row["version"],
        previous_class=optional_text(row.get("previous_class")),
        previous_subclasses=pipe_tuple(row.get("previous_subclasses")),
        operation="FILL_MISSING",
        proposed_label=row["proposed_label"],
        canonical_label=row["canonical_label"],
        parent=row["parent"],
        target_type=row["target_type"],
        taxon=row["taxon"],
        component_id=row["component_id"],
        accession=row["accession"],
        form=optional_text(row.get("form")),
        source_snapshot_id=row["source_snapshot_id"],
        supersedes=optional_text(row.get("supersedes")),
        evidence_refs=pipe_tuple(row.get("evidence_refs")),
        evidence_sha256=pipe_tuple(row.get("evidence_sha256")),
        packet=row["packet"],
        source_field=row["source_field"],
        author=optional_text(row.get("author")),
        decided_at=optional_text(row.get("decided_at")),
        historical_label=optional_text(row.get("prior_user_subclass")),
        historical_review=row["review_decision"],
        in_l2c=row["in_l2c"] == "1",
        review_conflict=row["review_conflict"] == "1",
        ec_candidate=optional_text(row.get("ec_candidate")),
    )


def validate_row_count(rows: Sequence[dict[str, str]], total: int) -> None:
    if len(rows) != total:
        raise ValueError(f"row count {len(rows)} != manifest total {total}")


def validate_manifest_packets(manifest: RegistryManifest) -> None:
    if manifest.packets != EXPECTED_PACKETS:
        raise ValueError(f"packet distribution mismatch: {manifest.packets}")


def validate_unique_ids(ids: Sequence[str]) -> None:
    unique = set(ids)
    if len(ids) == len(unique):
        return
    duplicates = [key for key in unique if ids.count(key) > 1]
    raise ValueError(f"conflicting duplicate target_id: {duplicates[:5]}")


def validate_packet_counts(
    decisions: Sequence[ReviewDecision], packets: dict[str, int]
) -> None:
    counts = dict(Counter(decision.packet for decision in decisions))
    if counts != packets:
        raise ValueError(f"packet counts {counts} != manifest {packets}")


def validate_source_field(decision: ReviewDecision) -> None:
    if decision.packet == "EC_343":
        _require_ec_source_field(decision)
        return
    expected = _expected_source_field(decision.packet)
    if decision.source_field != expected:
        raise ValueError(
            f"source_field {decision.source_field} != {expected} for {decision.target_id}"
        )


def _require_ec_source_field(decision: ReviewDecision) -> None:
    if decision.source_field not in EC_SOURCE_FIELDS:
        raise ValueError(f"source_field mismatch for {decision.target_id}")


def _expected_source_field(packet: str) -> str:
    if packet in PROPOSED_ONLY_PACKETS:
        return "proposed_only"
    return "ec_class"


def validate_source_fields(decisions: Sequence[ReviewDecision]) -> None:
    for decision in decisions:
        validate_source_field(decision)


def validate_supersedes(decisions: Sequence[ReviewDecision]) -> None:
    for decision in decisions:
        _reject_self_supersedes(decision)


def _reject_self_supersedes(decision: ReviewDecision) -> None:
    if decision.supersedes is not None:
        raise ValueError(
            f"unbound supersedes in initial registry for {decision.target_id}"
        )
