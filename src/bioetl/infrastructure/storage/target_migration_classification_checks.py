"""Classification and FK-closure checks for target migration candidates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.profiles.base import NormalizationProfile
from bioetl.domain.normalization.profiles.chembl_target import CHEMBL_TARGET_PROFILE
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
)
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.evidence_store import (
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_models import LoadedIupharProfile
from bioetl.infrastructure.storage.target_fk_restoration_plan import (
    ADMISSIBLE_ABSENCE_REASONS,
    ASSAY_TARGET_CLOSURE_ERROR,
    BLOCKING_ABSENCE_REASONS,
    TargetAbsenceFinding,
    TargetFKRestorationPlan,
    TargetRecoveryInput,
    canonical_row_sha256,
    classify_target_absence,
    current_assay_target_ids,
    current_target_ids,
    plan_target_fk_restoration,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    by_id,
    hash_input,
    read_delta,
    scoped_target_hash,
)
from iuphar_target_class.bioetl_input import target_input_eligibility
from iuphar_target_class.identity_channels import (
    candidate_business_fields,
    candidate_replay_enabled,
)
from iuphar_target_class.reference_annotations import (
    ExactScopeReference,
    resolve_reference_projection,
)


def verify_candidate_hashes(
    rows: Sequence[Mapping[str, object]],
    include_fields: tuple[str, ...],
    profile: NormalizationProfile | None = None,
) -> None:
    """Reject arbitrary or stale candidate hashes, including classification drift."""
    selected = profile or target_v31_normalization_profile()
    for row in rows:
        if row.get("content_hash") != scoped_target_hash(row, include_fields, selected):
            raise ValueError("candidate V31 content hash verification failed")


def classification_fields(contract: str) -> tuple[str, ...]:
    """Return the additive columns owned by the selected physical contract."""
    return target_classification_fields_for_version(contract)


def classification_input(
    row: Mapping[str, object],
    fields: tuple[str, ...],
    *,
    replay_version: str | None = None,
) -> dict[str, object]:
    """Use the Silver allowlist for candidates and preserve historical alias handling."""
    if candidate_replay_enabled(replay_version):
        return candidate_business_fields(row)
    derived = set(fields) | set(target_classification_fields_for_version("3.3.0"))
    return {key: value for key, value in hash_input(row).items() if key not in derived}


def candidate_input_row_id(target_id: str) -> str:
    """Use the same row identity the candidate builder stored."""
    return "candidate:" + target_id


def _classify_candidate_rows(
    adapter: IupharTargetClassificationAdapter,
    store: LocalTargetClassificationEvidenceStore,
    old_silver: Sequence[dict[str, object]],
    old_gold: Sequence[dict[str, object]],
    columns: tuple[str, ...],
    fields: tuple[str, ...],
    normalization: NormalizationProfile,
    *,
    run_id: str,
    run_started_at: str,
    refresh_v31: bool,
) -> tuple[
    dict[str, dict[str, str | None]],
    list[dict[str, object]],
    list[dict[str, object]],
    list[str],
]:
    """Classify frozen Silver rows and project them onto Gold rows."""
    projections: dict[str, dict[str, str | None]] = {}
    new_silver: list[dict[str, object]] = []
    row_ids: list[str] = []
    for row in old_silver:
        identity = str(row["target_id"])
        result = adapter.classify_record(
            classification_input(row, columns),
            input_row_id=candidate_input_row_id(identity),
            run_id=run_id,
            run_started_at=run_started_at,
        )
        projected = {name: result.projection[name] for name in columns}
        projections[identity] = projected
        updated = {**row, **projected}
        updated["content_hash"] = scoped_target_hash(updated, fields, normalization)
        new_silver.append(updated)
        store.publish_result(result, run_id=run_id, batch_id="frozen-silver")
        row_ids.append(result.input_row_id)
    new_gold: list[dict[str, object]] = []
    for row in old_gold:
        if refresh_v31 and row.get("_is_current") is False:
            new_gold.append(row)
            continue
        updated = {**row, **projections[str(row["target_id"])]}
        updated["content_hash"] = scoped_target_hash(updated, fields, normalization)
        new_gold.append(updated)
    return projections, new_silver, new_gold, row_ids


def _refresh_mutable_fields(
    previous: Mapping[str, object],
    classification: frozenset[str],
) -> frozenset[str]:
    """Closed Gold rows stay byte-identical; current rows reclassify."""
    if previous.get("_is_current") is False:
        return frozenset()
    return frozenset({"content_hash"}) | classification


def _compare_single_row(
    key: tuple[str, int | None],
    previous: Mapping[str, object],
    current: Mapping[str, object],
    *,
    legacy_include_fields: tuple[str, ...],
    source_fields: tuple[str, ...],
    source_profile: NormalizationProfile,
    classification: frozenset[str],
    refresh_v31: bool,
) -> None:
    """Check one frozen row against its candidate, including V31 hashes."""
    mutable = frozenset({"content_hash"})
    if refresh_v31:
        mutable = _refresh_mutable_fields(previous, classification)
    _assert_legacy_values(str(key), previous, current, mutable_fields=mutable)
    old_hash = scoped_target_hash(previous, source_fields, source_profile)
    if refresh_v31:
        old_legacy_hash = scoped_target_hash(
            previous, legacy_include_fields, CHEMBL_TARGET_PROFILE
        )
    else:
        old_legacy_hash = old_hash
    new_legacy_hash = scoped_target_hash(
        current, legacy_include_fields, CHEMBL_TARGET_PROFILE
    )
    if old_hash != previous.get("content_hash") or old_legacy_hash != new_legacy_hash:
        raise ValueError(
            "source V31 hash equivalence failed"
            if refresh_v31
            else "legacy 3.0 hash equivalence failed"
        )


def _assert_restored_values(
    key: str,
    published: Mapping[str, object],
    current: Mapping[str, object],
    *,
    contract: str,
) -> None:
    """Keep a published restoration intact apart from its candidate hash and classification."""
    for field, value in published.items():
        if field == "content_hash":
            continue
        if (
            field not in current
            or type(current[field]) is not type(value)
            or current[field] != value
        ):
            raise ValueError(f"restored target changed: {key}/{field}")
    unexpected = set(current) - set(published) - set(classification_fields(contract))
    if unexpected:
        raise ValueError(f"restored target gained unexpected fields: {key}")


def _assert_legacy_values(
    key: str,
    previous: Mapping[str, object],
    current: Mapping[str, object],
    *,
    mutable_fields: frozenset[str] = frozenset({"content_hash"}),
) -> None:
    """Preserve every old physical value, including storage/runtime metadata."""
    if previous.get("entity_id") != current.get("entity_id"):
        raise ValueError(f"candidate changed legacy entity_id: {key}")
    for field, value in previous.items():
        if field in mutable_fields:
            continue
        if (
            field not in current
            or type(current[field]) is not type(value)
            or current[field] != value
        ):
            kind = "technical" if field.startswith("_") else "business"
            raise ValueError(f"candidate changed legacy {kind} field: {key}/{field}")


def verify_source_classifications(
    layers: Mapping[str, list[dict[str, object]]],
    profile: LoadedIupharProfile,
    contract: str = "3.1.0",
    *,
    preserve_closed_gold: bool = False,
    replay_version: str | None = None,
) -> None:
    """Reclassify Silver and verify the corresponding Gold projection.

    An initial migration projects Silver's classification onto every Gold version.
    A V31 refresh verifies the projection for current Gold versions.
    """
    adapter = IupharTargetClassificationAdapter(profile, table_contract=contract)
    fields = classification_fields(contract)
    projections: dict[str, Mapping[str, str | None]] = {}
    for (target_id, _version), row in by_id(layers["silver"]).items():
        result = adapter.classify_record(
            classification_input(row, fields, replay_version=replay_version),
            input_row_id=candidate_input_row_id(target_id),
            run_id="migration-validation",
            run_started_at="1970-01-01T00:00:00+00:00",
        )
        assert_classification_projection(row, result.projection, fields=fields)
        previous = projections.get(target_id)
        if previous is not None and dict(previous) != dict(result.projection):
            raise ValueError(
                "candidate Silver versions disagree on admitted classification"
            )
        projections[target_id] = result.projection
    for (target_id, _version), row in by_id(layers["gold"]).items():
        if preserve_closed_gold and row.get("_is_current") is False:
            continue
        expected = projections.get(target_id)
        if expected is None:
            raise ValueError("candidate Gold target has no classified Silver source")
        assert_classification_projection(row, expected, fields=fields)


def verify_v33_reference_projections(
    layers: Mapping[str, list[dict[str, object]]],
    profile: LoadedIupharProfile,
    *,
    preserve_closed_gold: bool = False,
) -> None:
    """Check candidate scalars against the pinned reference and Silver source.

    This verifies the four persisted family/type values, not the biological
    correctness of the matched identity or the acceptance of the reference.
    """
    reference = profile.extended_reference
    if (
        reference is not None
        and reference.snapshot_id != profile.snapshot.snapshot.snapshot_id
    ):
        raise ValueError("independent reference projection snapshot mismatch")
    fields = (
        "iuphar_match_status",
        "iuphar_target_id",
        *TARGET_CLASSIFICATION_V33_FIELDS,
    )
    projections: dict[str, tuple[object, ...]] = {}
    for (target_id, _), row in by_id(layers["silver"]).items():
        actual = _reference_projection_values(row, fields)
        _verify_reference_projection(row, actual, profile, reference)
        previous = projections.setdefault(target_id, actual)
        if previous != actual:
            raise ValueError(
                "independent reference projection differs between Silver versions"
            )
    for (target_id, _), row in by_id(layers["gold"]).items():
        if preserve_closed_gold and row.get("_is_current") is False:
            continue
        if projections.get(target_id) != _reference_projection_values(row, fields):
            raise ValueError("independent reference projection differs in Gold")


def _matched_reference_taxon(
    row: Mapping[str, object],
    matched: object,
    profile: LoadedIupharProfile,
) -> str | None:
    if not isinstance(matched, str) or not matched:
        raise ValueError("independent reference projection requires a target ID")
    taxon, reason = target_input_eligibility(
        classification_input(row, classification_fields("3.3.0")),
        profile.snapshot.species_taxon_ids,
        policy=profile.matching_policy_version,
    )
    if reason is not None:
        raise ValueError("independent reference projection scope is unverified")
    if taxon is None:
        return _unambiguous_snapshot_taxon(profile, matched)
    return taxon


def _reference_target_id(status: object, matched: object) -> str | None:
    if status == "matched" and isinstance(matched, str):
        return matched
    return None


def _verify_reference_projection(
    row: Mapping[str, object],
    actual: tuple[object, ...],
    profile: LoadedIupharProfile,
    reference: ExactScopeReference | None,
) -> None:
    """Check one Silver row against the profile's independently pinned reference."""
    if reference is None:
        if any(value is not None for value in actual[2:]):
            raise ValueError("independent reference projection is unavailable")
        return
    status, matched = actual[:2]
    if status == "matched":
        taxon = _matched_reference_taxon(row, matched, profile)
    else:
        if matched is not None:
            raise ValueError("independent reference projection has an unmatched ID")
        taxon = None
    expected = resolve_reference_projection(
        reference,
        target_id=_reference_target_id(status, matched),
        taxon=taxon,
        entity="protein",
    )
    if actual[2:] != (
        expected.family_name,
        expected.family_id,
        expected.type_name,
        expected.type_index,
    ):
        raise ValueError(
            "independent reference projection does not match the pinned reference"
        )


def _unambiguous_snapshot_taxon(profile: LoadedIupharProfile, target_id: str) -> str:
    """Use the pinned provider scope only when it has one possible taxon."""
    snapshot = profile.snapshot.snapshot
    if snapshot.species_annotations:
        annotations = [
            annotation
            for (identity, _), annotation in snapshot.species_annotations.items()
            if identity == target_id
        ]
    else:
        annotation = snapshot.annotations.get(target_id)
        annotations = [annotation] if annotation is not None else []
    if len(annotations) != 1 or not annotations[0].taxon:
        raise ValueError("independent reference projection scope is unverified")
    return annotations[0].taxon


def _reference_projection_values(
    row: Mapping[str, object], fields: tuple[str, ...]
) -> tuple[object, ...]:
    if any(field not in row for field in fields):
        raise ValueError("independent reference projection fields are missing")
    return tuple(row[field] for field in fields)


def assert_classification_projection(
    row: Mapping[str, object],
    expected: Mapping[str, str | None],
    *,
    fields: tuple[str, ...] | None = None,
) -> None:
    """Keep direct, local and effective fields equal to the admitted classifier."""
    for field in fields or classification_fields(
        "3.2.0"
        if any(name in expected for name in TARGET_CLASSIFICATION_DETAIL_FIELDS)
        else "3.1.0"
    ):
        if field not in expected or field not in row or row[field] != expected[field]:
            raise ValueError(
                f"candidate classification differs from admitted source: {field}"
            )


def assert_candidate_cohort_closure(
    paths: dict[str, Path], gold_rows: Sequence[Mapping[str, object]]
) -> None:
    """Require every final assay FK, preserving additional Gold targets."""
    assay_targets = current_assay_target_ids(read_delta(paths["assay"]))
    if not assay_targets.issubset(current_target_ids(gold_rows)):
        raise ValueError(ASSAY_TARGET_CLOSURE_ERROR)


_ABSENCE_REASONS = frozenset(
    {"limited_sample", "incomplete_load", "selection_filter", "contract_mismatch"}
)


def reject_unverified_fk_addition(record: Mapping[str, object]) -> None:
    """Refuse a placeholder or an unresolved contract row. Nothing is written."""
    if record.get("placeholder") or not record.get("source_sha256"):
        raise ValueError("unverified target addition")
    reason = record.get("absence_reason")
    if reason not in _ABSENCE_REASONS:
        raise ValueError("target absence reason is not recorded")
    if reason == "contract_mismatch" and record.get("contract_decision") != "resolved":
        raise ValueError("unresolved target contract mismatch")


__all__ = [
    "ADMISSIBLE_ABSENCE_REASONS",
    "ASSAY_TARGET_CLOSURE_ERROR",
    "BLOCKING_ABSENCE_REASONS",
    "TargetAbsenceFinding",
    "TargetFKRestorationPlan",
    "TargetRecoveryInput",
    "assert_candidate_cohort_closure",
    "assert_classification_projection",
    "candidate_input_row_id",
    "canonical_row_sha256",
    "classification_fields",
    "classification_input",
    "classify_target_absence",
    "current_assay_target_ids",
    "current_target_ids",
    "plan_target_fk_restoration",
    "reject_unverified_fk_addition",
    "verify_candidate_hashes",
    "verify_source_classifications",
    "verify_v33_reference_projections",
]
