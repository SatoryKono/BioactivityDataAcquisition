"""CONTROL-ROLLBACK-SCOPE-2026-12-23 admission for V40 operational rollback."""

from __future__ import annotations

from copy import deepcopy

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_pins import (
    verify_v40_qualification_baseline,
    verify_v40_rollback_readback,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    V40_REHEARSAL_ARTIFACT,
)
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    V40DeploymentScope,
)

pytestmark = pytest.mark.unit

_DIGEST = "a" * 64
_REVISION = "b" * 40
_CONTROL = {
    ("chembl", "silver"): (
        1000,
        "d52a275a088e28cfbaca191c71d0fdb2f366c8a8f60a5d775d980cec152bc42d",
    ),
    ("chembl", "gold"): (
        922,
        "e3edb3e5fb894fb5e415d9a1fbc7683768004bda0c585077b91ed204104f50cb",
    ),
    ("composite", "silver"): (
        1000,
        "d52a275a088e28cfbaca191c71d0fdb2f366c8a8f60a5d775d980cec152bc42d",
    ),
    ("composite", "gold"): (
        1000,
        "d52a275a088e28cfbaca191c71d0fdb2f366c8a8f60a5d775d980cec152bc42d",
    ),
}
_FULL = {
    ("chembl", "silver"): (10714, "c" * 64),
    ("chembl", "gold"): (9142, "d" * 64),
    ("composite", "silver"): (10714, "e" * 64),
    ("composite", "gold"): (9142, "f" * 64),
}


def _pins() -> dict[str, object]:
    return {
        "profile_sha256": _DIGEST,
        "acceptance_sha256": _DIGEST,
        "snapshot_manifest_sha256": _DIGEST,
        "reference_pins": {"gold_family_approvals": _DIGEST},
        "candidate_admission_sha256": _DIGEST,
        "family_catalog_sha256": _DIGEST,
        "correction_rules": "tc-rf-203-correction-1.1.0",
        "rules_version": "rules",
        "matching_policy_version": "match",
        "classification_schema_version": "schema",
        "normalization_version": "norm",
        "table_contract": "4.0.0",
        "composite_contract": "2.0.0",
    }


def _table(
    owner: str,
    layer: str,
    *,
    rows: int,
    keys: str,
    marker: str,
    uuid_suffix: str,
) -> dict[str, object]:
    return {
        "owner": owner,
        "layer": layer,
        "path": f"/tmp/{owner}/{layer}",
        "exists": True,
        "delta_version": 0,
        "delta_table_id": f"00000000-0000-4000-8000-0000000000{uuid_suffix}",
        "delta_schema_sha256": _DIGEST,
        "row_count": rows,
        "marker": marker,
        "path_sha256": _DIGEST,
        "key_set_sha256": keys,
        "content_sha256": _DIGEST,
    }


def _tables(
    cohorts: dict[tuple[str, str], tuple[int, str]], *, marker: str, uuid_base: int
) -> list[dict[str, object]]:
    rows = []
    for index, ((owner, layer), (count, keys)) in enumerate(cohorts.items()):
        rows.append(
            _table(
                owner,
                layer,
                rows=count,
                keys=keys,
                marker=marker,
                uuid_suffix=f"{uuid_base + index:02d}",
            )
        )
    return rows


def _scope(cohorts: dict[tuple[str, str], tuple[int, str]]) -> V40DeploymentScope:
    return V40DeploymentScope.model_validate(
        {
            "release_id": "synthetic-control-scope",
            "candidate_revision": _REVISION,
            "config_root": "/tmp/candidate/configs",
            "data_root": "/tmp/candidate/data",
            "legacy_config_root": "/tmp/legacy/configs",
            "legacy_data_root": "/tmp/legacy/data",
            "profile_manifest": "/tmp/candidate/configs/profile.json",
            "standalone_config_sha256": _DIGEST,
            "composite_config_sha256": _DIGEST,
            "pins": _pins(),
            "tables": [
                {
                    key: value
                    for key, value in table.items()
                    if key not in {"exists", "path_sha256"}
                }
                for table in _tables(
                    cohorts, marker=EFFECTIVE_SUBCLASS_V4_VERSION, uuid_base=10
                )
            ],
        }
    )


def _baseline(
    *,
    candidate: bool,
    cohorts: dict[tuple[str, str], tuple[int, str]],
    config_root: str,
    data_root: str,
) -> dict[str, object]:
    pins = _pins()
    release_pins = {
        "profile_sha256": pins["profile_sha256"],
        "acceptance_sha256": pins["acceptance_sha256"],
        "snapshot_manifest_sha256": pins["snapshot_manifest_sha256"],
        "rules_version": pins["rules_version"],
        "matching_policy_version": pins["matching_policy_version"],
        "classification_schema_version": pins["classification_schema_version"],
        "normalization_version": pins["normalization_version"],
        "gold_family_approvals_sha256": pins["reference_pins"]["gold_family_approvals"],
        "table_contract": pins["table_contract"],
        "composite_contract": pins["composite_contract"],
    }
    baseline: dict[str, object] = {
        "artifact": V40_REHEARSAL_ARTIFACT,
        "standalone_contract": "4.0.0" if candidate else "3.7.0",
        "composite_gold_contract": "2.0.0" if candidate else "1.7.0",
        "profile_sha256": pins["profile_sha256"],
        "qualification_admission_sha256": pins["candidate_admission_sha256"],
        "config_root": config_root,
        "data_root": data_root,
        "release_pins": release_pins,
        "tables": _tables(
            cohorts,
            marker=(
                EFFECTIVE_SUBCLASS_V4_VERSION
                if candidate
                else EFFECTIVE_SUBCLASS_VERSION
            ),
            uuid_base=20 if candidate else 30,
        ),
    }
    return baseline


def _journal(
    candidate: dict[str, object], legacy: dict[str, object]
) -> dict[str, object]:
    return {
        "artifact": V40_REHEARSAL_ARTIFACT,
        "phase": "rolled_back",
        "production_cutover": False,
        "candidate_baseline": candidate,
        "legacy_baseline": legacy,
    }


def _binding(legacy: dict[str, object]) -> dict[str, object]:
    return {
        "artifact": V40_REHEARSAL_ARTIFACT,
        "production_cutover": False,
        "config_root": legacy["config_root"],
        "data_root": legacy["data_root"],
    }


def test_full_scope_accepts_approved_control_rollback_journal() -> None:
    scope = _scope(_FULL)
    candidate = _baseline(
        candidate=True,
        cohorts=_CONTROL,
        config_root="/tmp/control/candidate/configs",
        data_root="/tmp/control/candidate/data",
    )
    legacy = _baseline(
        candidate=False,
        cohorts=_CONTROL,
        config_root="/tmp/control/legacy/configs",
        data_root="/tmp/control/legacy/data",
    )
    verify_v40_rollback_readback(scope, _journal(candidate, legacy), _binding(legacy))
    with pytest.raises(ValueError, match="table identity differs"):
        verify_v40_qualification_baseline(scope, candidate, exact_paths=False)


def test_same_cohort_rollback_still_requires_scope_tables() -> None:
    scope = _scope(_FULL)
    candidate = _baseline(
        candidate=True,
        cohorts=_FULL,
        config_root=scope.config_root,
        data_root=scope.data_root,
    )
    candidate["tables"] = [
        {
            **table,
            "path": pin.path,
            "delta_table_id": pin.delta_table_id,
            "delta_schema_sha256": pin.delta_schema_sha256,
            "content_sha256": pin.content_sha256,
            "marker": pin.marker,
        }
        for table, pin in zip(candidate["tables"], scope.tables, strict=True)
    ]
    legacy = _baseline(
        candidate=False,
        cohorts=_FULL,
        config_root=scope.legacy_config_root,
        data_root=scope.legacy_data_root,
    )
    verify_v40_rollback_readback(scope, _journal(candidate, legacy), _binding(legacy))

    # The same cohort and schema cannot authorize a different physical table.
    candidate["tables"][0]["delta_table_id"] = "unapproved-table"
    with pytest.raises(ValueError, match="table identity differs"):
        verify_v40_rollback_readback(
            scope, _journal(candidate, legacy), _binding(legacy)
        )


@pytest.mark.parametrize(
    "mutate",
    [
        "uuid",
        "version",
        "content",
        "keys",
        "legacy_keys",
        "wrong_count",
    ],
)
def test_control_rollback_keeps_identity_and_cohort_checks(mutate: str) -> None:
    scope = _scope(_FULL)
    candidate = _baseline(
        candidate=True,
        cohorts=_CONTROL,
        config_root="/tmp/control/candidate/configs",
        data_root="/tmp/control/candidate/data",
    )
    legacy = _baseline(
        candidate=False,
        cohorts=_CONTROL,
        config_root="/tmp/control/legacy/configs",
        data_root="/tmp/control/legacy/data",
    )
    if mutate == "uuid":
        candidate["tables"][0]["delta_table_id"] = ""
    elif mutate == "version":
        candidate["tables"][0]["delta_version"] = "0"
    elif mutate == "content":
        candidate["tables"][0]["content_sha256"] = ""
    elif mutate == "keys":
        candidate["tables"][0]["key_set_sha256"] = "0" * 64
    elif mutate == "legacy_keys":
        legacy["tables"][0]["key_set_sha256"] = "0" * 64
    else:
        candidate["tables"][0]["row_count"] = 1001
        legacy["tables"][0]["row_count"] = 1001
    with pytest.raises(ValueError):
        verify_v40_rollback_readback(
            scope, _journal(candidate, legacy), _binding(legacy)
        )


def test_control_rollback_does_not_accept_full_replay_claim() -> None:
    scope = _scope(_FULL)
    candidate = _baseline(
        candidate=True,
        cohorts=_CONTROL,
        config_root="/tmp/control/candidate/configs",
        data_root="/tmp/control/candidate/data",
    )
    legacy = _baseline(
        candidate=False,
        cohorts=_FULL,
        config_root="/tmp/control/legacy/configs",
        data_root="/tmp/control/legacy/data",
    )
    with pytest.raises(ValueError, match="table identity differs"):
        verify_v40_rollback_readback(
            scope, _journal(candidate, legacy), _binding(legacy)
        )
    journal = _journal(deepcopy(candidate), deepcopy(legacy))
    journal["production_cutover"] = True
    with pytest.raises(ValueError, match="qualification-only journal"):
        verify_v40_rollback_readback(scope, journal, _binding(legacy))
