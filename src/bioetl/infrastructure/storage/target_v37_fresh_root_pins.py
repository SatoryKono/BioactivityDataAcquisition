"""RF-113 release pins and four-table readback helpers for fresh-root baselines."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from typing import cast

from deltalake import DeltaTable

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    COMPOSITE_GOLD_CONTRACT,
    STANDALONE_CONTRACT,
    V40_REHEARSAL_ARTIFACT,
    FreshRootBaseline,
    ReleasePins,
)
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    V40DeploymentScope,
)

# Owner-approved CONTROL-ROLLBACK-SCOPE-2026-12-23. Receipt SHA-256:
# 20a159bf2b338e26b9ab44cc2326d75cf70fc15182336c4ca73a3c80a6f46ee0
# Limited native control rehearsal is not a full 10714/9142 legacy replay PASS.
_COHORT_1000_SHA256 = "d52a275a088e28cfbaca191c71d0fdb2f366c8a8f60a5d775d980cec152bc42d"  # pragma: allowlist secret
_COHORT_922_SHA256 = "e3edb3e5fb894fb5e415d9a1fbc7683768004bda0c585077b91ed204104f50cb"  # pragma: allowlist secret
_V40_ROLLBACK_COHORT_MISMATCH = "V40 rollback legacy table cohorts differ"
_CONTROL_ROLLBACK_COHORTS: Mapping[tuple[object, object], tuple[object, object]] = {
    ("chembl", "silver"): (1000, _COHORT_1000_SHA256),
    ("chembl", "gold"): (922, _COHORT_922_SHA256),
    ("composite", "silver"): (1000, _COHORT_1000_SHA256),
    ("composite", "gold"): (1000, _COHORT_1000_SHA256),
}
_READBACK_TEXT_FIELDS = (
    "delta_table_id",
    "delta_schema_sha256",
    "key_set_sha256",
    "content_sha256",
    "marker",
    "path",
    "path_sha256",
)


def key_set_digest(table: DeltaTable) -> str | None:
    """Hash the sorted business key set used for RF-113 readback compare."""
    names = frozenset(field.name for field in table.schema().fields)
    if "target_id" not in names:
        return None
    keys = {
        None if value is None else str(value)
        for value in table.to_pyarrow_table(columns=["target_id"])
        .column("target_id")
        .to_pylist()
    }
    if None in keys:
        raise ValueError("target_id key set must not contain nulls")
    payload = "\n".join(sorted(cast(set[str], keys))).encode()
    return sha256(payload).hexdigest()


def _referenced_sha256(document: Mapping[str, object], field: str) -> str:
    reference = document.get(field)
    if not isinstance(reference, Mapping):
        raise ValueError(f"candidate IUPHAR profile missing {field}")
    digest = reference.get("sha256")
    if not isinstance(digest, str) or not digest.strip():
        raise ValueError(f"candidate IUPHAR profile missing {field}.sha256")
    return digest


def _text_field(document: Mapping[str, object], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"candidate IUPHAR profile missing {field}")
    return value


def release_pins_from_document(
    document: Mapping[str, object], digest: str
) -> ReleasePins:
    """Build RF-113 identity pins from an already-loaded IUPHAR profile document."""
    return {
        "profile_sha256": digest,
        "acceptance_sha256": _referenced_sha256(document, "acceptance"),
        "snapshot_manifest_sha256": _referenced_sha256(document, "snapshot"),
        "rules_version": _text_field(document, "rules_version"),
        "matching_policy_version": _text_field(document, "matching_policy_version"),
        "classification_schema_version": _text_field(
            document, "classification_schema_version"
        ),
        "normalization_version": _text_field(document, "normalization_version"),
        "gold_family_approvals_sha256": _referenced_sha256(
            document, "gold_family_approvals"
        ),
        "table_contract": STANDALONE_CONTRACT,
        "composite_contract": COMPOSITE_GOLD_CONTRACT,
    }


def require_release_pins(baseline: FreshRootBaseline) -> ReleasePins:
    """Fail closed unless the candidate baseline carries RF-113 release pins."""
    pins = baseline.get("release_pins")
    if pins is None:
        raise ValueError("candidate baseline is missing RF-113 release pins")
    values = (
        pins["profile_sha256"],
        pins["acceptance_sha256"],
        pins["snapshot_manifest_sha256"],
        pins["rules_version"],
        pins["matching_policy_version"],
        pins["classification_schema_version"],
        pins["normalization_version"],
        pins["gold_family_approvals_sha256"],
        pins["table_contract"],
        pins["composite_contract"],
    )
    for field, value in zip(
        (
            "profile_sha256",
            "acceptance_sha256",
            "snapshot_manifest_sha256",
            "rules_version",
            "matching_policy_version",
            "classification_schema_version",
            "normalization_version",
            "gold_family_approvals_sha256",
            "table_contract",
            "composite_contract",
        ),
        values,
        strict=True,
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"candidate release pin missing: {field}")
    return pins


def readback_matches_baseline(
    expected: FreshRootBaseline, current: FreshRootBaseline
) -> None:
    """Require full four-table identity equality after interrupt or rollback."""
    if len(expected["tables"]) != 4 or len(current["tables"]) != 4:
        raise ValueError("readback must cover all four Target destinations")
    fields = (
        "owner",
        "layer",
        "delta_version",
        "delta_table_id",
        "delta_schema_sha256",
        "row_count",
        "marker",
        "path_sha256",
        "key_set_sha256",
        "content_sha256",
    )
    for before, after in zip(expected["tables"], current["tables"], strict=True):
        for field in fields:
            if before.get(field) != after.get(field):
                raise ValueError(
                    "four-table readback differs from the recovery baseline: "
                    f"{before['owner']}/{before['layer']}.{field}"
                )
    if expected.get("config_sha256") != current.get("config_sha256"):
        raise ValueError("configuration digest differs from the recovery baseline")
    if expected.get("release_pins") != current.get("release_pins"):
        raise ValueError("release pins differ from the recovery baseline")


def _verify_v40_baseline_pins(
    scope: V40DeploymentScope, baseline: dict[str, object], *, exact_paths: bool
) -> None:
    pins = scope.pins
    expected = {
        "artifact": V40_REHEARSAL_ARTIFACT,
        "standalone_contract": pins.table_contract,
        "composite_gold_contract": pins.composite_contract,
        "profile_sha256": pins.profile_sha256,
        "qualification_admission_sha256": pins.candidate_admission_sha256,
    }
    if exact_paths:
        expected.update(
            config_root=scope.config_root,
            data_root=scope.data_root,
            release_id=scope.release_id,
        )
    if any(baseline.get(key) != value for key, value in expected.items()):
        raise ValueError("V40 qualification baseline source or root pins differ")
    release_pins = {
        "profile_sha256": pins.profile_sha256,
        "acceptance_sha256": pins.acceptance_sha256,
        "snapshot_manifest_sha256": pins.snapshot_manifest_sha256,
        "rules_version": pins.rules_version,
        "matching_policy_version": pins.matching_policy_version,
        "classification_schema_version": pins.classification_schema_version,
        "normalization_version": pins.normalization_version,
        "gold_family_approvals_sha256": pins.reference_pins.get(
            "gold_family_approvals"
        ),
        "table_contract": pins.table_contract,
        "composite_contract": pins.composite_contract,
    }
    if None in release_pins.values() or baseline.get("release_pins") != release_pins:
        raise ValueError("V40 qualification baseline release pins differ")


def _verify_v40_baseline_tables(
    scope: V40DeploymentScope, tables: object, *, exact_paths: bool
) -> None:
    if (
        not isinstance(tables, list)
        or len(tables) != 4
        or not all(isinstance(table, dict) for table in tables)
    ):
        raise ValueError("V40 qualification baseline requires four tables")
    identity = {(table["owner"], table["layer"]): table for table in tables}
    for pin in scope.tables:
        actual = identity.get((pin.owner, pin.layer), {})
        expected = pin.model_dump()
        if not exact_paths:
            expected.pop("path")
        if (
            actual.get("exists") is not True
            or type(actual.get("delta_version")) is not int
            or type(actual.get("row_count")) is not int
            or any(actual.get(key) != value for key, value in expected.items())
        ):
            raise ValueError("V40 qualification/rollback table identity differs")


def verify_v40_qualification_baseline(
    scope: V40DeploymentScope, baseline: object, *, exact_paths: bool
) -> None:
    """Bind the native fresh-root readback to the exact external release scope."""
    if not isinstance(baseline, dict):
        raise ValueError("V40 native qualification baseline is missing")
    _verify_v40_baseline_pins(scope, baseline, exact_paths=exact_paths)
    _verify_v40_baseline_tables(scope, baseline.get("tables"), exact_paths=exact_paths)


def _table_cohorts(
    tables: object,
) -> dict[tuple[object, object], tuple[object, object]]:
    if not isinstance(tables, list):
        return {}
    return {
        (table.get("owner"), table.get("layer")): (
            table.get("row_count"),
            table.get("key_set_sha256"),
        )
        for table in tables
        if isinstance(table, dict)
    }


def _scope_cohorts(
    scope: V40DeploymentScope,
) -> dict[tuple[object, object], tuple[object, object]]:
    return {
        (pin.owner, pin.layer): (pin.row_count, pin.key_set_sha256)
        for pin in scope.tables
    }


def _require_readback_fields(table: Mapping[str, object], *, marker: str) -> None:
    if (
        table.get("exists") is not True
        or type(table.get("delta_version")) is not int
        or type(table.get("row_count")) is not int
        or table.get("marker") != marker
        or any(
            not isinstance(table.get(field), str) or not str(table.get(field)).strip()
            for field in _READBACK_TEXT_FIELDS
        )
    ):
        raise ValueError("V40 qualification/rollback table identity differs")


def _require_control_readback(tables: object, *, marker: str) -> None:
    if (
        not isinstance(tables, list)
        or len(tables) != 4
        or not all(isinstance(table, dict) for table in tables)
    ):
        raise ValueError("V40 qualification baseline requires four tables")
    identity = {(table["owner"], table["layer"]): table for table in tables}
    if set(identity) != set(_CONTROL_ROLLBACK_COHORTS):
        raise ValueError(_V40_ROLLBACK_COHORT_MISMATCH)
    for role, expected in _CONTROL_ROLLBACK_COHORTS.items():
        table = identity[role]
        _require_readback_fields(table, marker=marker)
        if (table.get("row_count"), table.get("key_set_sha256")) != expected:
            raise ValueError(_V40_ROLLBACK_COHORT_MISMATCH)


def _approved_control_rollback(candidate: object, legacy: object) -> bool:
    if not isinstance(candidate, dict) or not isinstance(legacy, dict):
        return False
    candidate_cohorts = _table_cohorts(candidate.get("tables"))
    return (
        candidate_cohorts == _CONTROL_ROLLBACK_COHORTS
        and _table_cohorts(legacy.get("tables")) == candidate_cohorts
    )


def _verify_v40_legacy_binding(
    scope: V40DeploymentScope,
    legacy: object,
    binding: object,
    *,
    expected_cohorts: Mapping[tuple[object, object], tuple[object, object]]
    | None = None,
) -> None:
    if not isinstance(legacy, dict) or (
        legacy.get("standalone_contract"),
        legacy.get("composite_gold_contract"),
    ) != (STANDALONE_CONTRACT, COMPOSITE_GOLD_CONTRACT):
        raise ValueError("V40 rollback legacy baseline is missing or invalid")
    if (
        not isinstance(binding, dict)
        or binding.get("production_cutover") is not False
        or (
            binding.get("artifact"),
            binding.get("config_root"),
            binding.get("data_root"),
        )
        != (V40_REHEARSAL_ARTIFACT, legacy.get("config_root"), legacy.get("data_root"))
    ):
        raise ValueError(
            "V40 rollback active binding does not select its legacy baseline"
        )
    tables = legacy.get("tables")
    if not isinstance(tables, list) or len(tables) != 4:
        raise ValueError("V40 rollback legacy baseline is incomplete")
    if _table_cohorts(tables) != (expected_cohorts or _scope_cohorts(scope)):
        raise ValueError(_V40_ROLLBACK_COHORT_MISMATCH)


def _verify_control_scope_rollback(
    scope: V40DeploymentScope, candidate: object, legacy: object, binding: object
) -> None:
    """Accept CONTROL-ROLLBACK-SCOPE-2026-12-23 without claiming full replay PASS."""
    if not isinstance(candidate, dict):
        raise ValueError("V40 native qualification baseline is missing")
    if not isinstance(legacy, dict):
        raise ValueError("V40 rollback legacy baseline is missing or invalid")
    _verify_v40_baseline_pins(scope, candidate, exact_paths=False)
    _verify_v40_legacy_binding(
        scope,
        legacy,
        binding,
        expected_cohorts=_CONTROL_ROLLBACK_COHORTS,
    )
    _require_control_readback(
        candidate.get("tables"), marker=EFFECTIVE_SUBCLASS_V4_VERSION
    )
    _require_control_readback(
        legacy.get("tables"),
        marker=EFFECTIVE_SUBCLASS_VERSION,
    )


def verify_v40_rollback_readback(
    scope: V40DeploymentScope, journal: object, binding: object
) -> None:
    """Require the completed qualification-only journal and restored legacy pointer."""
    if (
        not isinstance(journal, dict)
        or journal.get("production_cutover") is not False
        or (journal.get("artifact"), journal.get("phase"))
        != (V40_REHEARSAL_ARTIFACT, "rolled_back")
    ):
        raise ValueError(
            "V40 rollback requires the completed qualification-only journal"
        )
    candidate = journal.get("candidate_baseline")
    legacy = journal.get("legacy_baseline")
    candidate_cohorts = (
        _table_cohorts(candidate.get("tables")) if isinstance(candidate, dict) else {}
    )
    if candidate_cohorts == _scope_cohorts(scope):
        verify_v40_qualification_baseline(scope, candidate, exact_paths=False)
        _verify_v40_legacy_binding(scope, legacy, binding)
        return
    if _approved_control_rollback(candidate, legacy):
        _verify_control_scope_rollback(scope, candidate, legacy, binding)
        return
    verify_v40_qualification_baseline(scope, candidate, exact_paths=False)
    _verify_v40_legacy_binding(scope, legacy, binding)


__all__ = [
    "key_set_digest",
    "readback_matches_baseline",
    "release_pins_from_document",
    "require_release_pins",
]
