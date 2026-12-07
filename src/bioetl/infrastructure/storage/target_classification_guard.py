"""Prevent legacy backfill clear from destroying an enriched target table."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
    resolve_physical_table_contract,
)

_StoredProfile = Literal["V30", "V31", "V32", "V33", "V34", "V35"]
_TargetProfile = Literal["empty"] | _StoredProfile

TARGET_CLASSIFICATION_V32_FIELDS = TARGET_CLASSIFICATION_DETAIL_FIELDS
_PROFILE_CONTRACT_VERSIONS = {
    "V30": "3.0.0",
    "V31": "3.1.0",
    "V32": "3.2.0",
    "V33": "3.3.0",
    "V34": "3.4.0",
    "V35": "3.5.0",
}
_INCOMPLETE_CLASSIFICATION = (
    "incomplete target classification schema; recovery required"
)


def classification_profile_name(fields: frozenset[str]) -> _StoredProfile:
    """Resolve the latest complete additive layer and reject any partial layer."""
    layers: tuple[tuple[_StoredProfile, tuple[str, ...]], ...] = (
        ("V31", TARGET_CLASSIFICATION_FIELDS),
        ("V32", TARGET_CLASSIFICATION_V32_FIELDS),
        ("V33", TARGET_CLASSIFICATION_V33_FIELDS),
        ("V34", TARGET_CLASSIFICATION_V34_FIELDS),
        ("V35", TARGET_CLASSIFICATION_V35_FIELDS),
    )
    profile: _StoredProfile = "V30"
    required: set[str] = set()
    for version, columns in layers:
        required.update(columns)
        if not fields.isdisjoint(columns):
            if not fields.issuperset(required):
                raise ValueError(_INCOMPLETE_CLASSIFICATION)
            profile = version
    return profile


def contract_version_for_profile(profile: str) -> str:
    """Return the hash/table contract bound to one physical profile name."""
    try:
        return _PROFILE_CONTRACT_VERSIONS[profile]
    except KeyError as error:
        raise ValueError("unsupported target table profile") from error


def get_target_table_profile(*, silver_path: Path, gold_path: Path) -> _TargetProfile:
    """Inspect both destinations without constructing or mutating writers."""
    profiles: set[_StoredProfile] = set()
    for path in (silver_path, gold_path):
        fields = _target_table_fields(path)
        if fields is None:
            continue
        profiles.add(classification_profile_name(fields))
    if len(profiles) > 1:
        if profiles == {"V30", "V31"}:
            raise ValueError("mixed V30/V31 target destinations; recovery required")
        joined = "/".join(sorted(profiles))
        raise ValueError(f"mixed {joined} target destinations; recovery required")
    return next(iter(profiles), "empty")


def assert_target_table_compatibility(
    *,
    silver_path: Path,
    gold_path: Path,
    mode: str,
    destructive: bool = False,
    table_contract: str | None = None,
) -> None:
    """Check both existing tables before the runner can clear either one.

    Empty candidate destinations are allowed. Contract changes require migration.
    off/shadow against an enriched table requires a real rollback.
    """
    contract = resolve_physical_table_contract(mode, table_contract)
    for path in (silver_path, gold_path):
        fields = _target_table_fields(path)
        if fields is not None:
            _assert_target_schema_compatibility(fields, contract, destructive)


def _target_table_fields(path: Path) -> frozenset[str] | None:
    """Return an existing Delta schema; empty candidate destinations are allowed."""
    from deltalake import DeltaTable

    if not path.exists() or not any(path.iterdir()):
        return None
    if not (path / "_delta_log").is_dir():
        raise ValueError("unrecognised target directory; refusing pre-backfill clear")
    return frozenset(field.name for field in DeltaTable(str(path)).schema().fields)


def _assert_legacy_contract(profile: str, table_contract: str) -> None:
    if table_contract == "3.0.0" and profile != "V30":
        raise ValueError(
            f"{profile} target requires physical rollback before legacy writes"
        )
    if table_contract == "3.1.0" and profile == "V30":
        raise ValueError("V30 target requires complete-cohort migration before enrich")
    if table_contract == "3.1.0" and profile in {"V32", "V33"}:
        raise ValueError(
            f"physical table contract 3.1.0 cannot write an existing {profile} target table"
        )


def _assert_v32_contract(profile: str, table_contract: str) -> None:
    if table_contract != "3.2.0":
        return
    if profile in {"V30", "V31"}:
        raise ValueError(
            "physical table contract 3.2.0 requires an empty destination or an existing "
            "V32 table; migration is a later task"
        )
    if profile == "V33":
        raise ValueError(
            "physical table contract 3.2.0 cannot write an existing V33 target table"
        )


def _assert_scoped_contract(profile: str, table_contract: str) -> None:
    expected = {"3.3.0": "V33", "3.4.0": "V34", "3.5.0": "V35"}.get(table_contract)
    if expected is not None and profile != expected:
        raise ValueError(
            f"physical table contract {table_contract} requires an empty destination or an existing "
            f"{expected} table; migration is a later task"
        )


def _assert_destructive_profile(profile: str, destructive: bool) -> None:
    if destructive and profile in {"V31", "V32", "V33", "V34", "V35"}:
        raise ValueError(
            f"{profile} target requires staged complete-cohort migration before destructive writes"
        )


def _assert_target_schema_compatibility(
    fields: frozenset[str], table_contract: str, destructive: bool
) -> None:
    """Require one coherent contract and preserve existing enriched tables."""
    profile = classification_profile_name(fields)
    if profile in {"V34", "V35"} and table_contract not in {
        contract_version_for_profile(profile),
        "3.5.0",
    }:
        raise ValueError(
            f"{profile} target requires physical rollback before writing contract {table_contract}"
        )
    _assert_legacy_contract(profile, table_contract)
    _assert_v32_contract(profile, table_contract)
    _assert_scoped_contract(profile, table_contract)
    _assert_destructive_profile(profile, destructive)


__all__ = [
    "TARGET_CLASSIFICATION_FIELDS",
    "TARGET_CLASSIFICATION_V32_FIELDS",
    "assert_target_table_compatibility",
    "classification_profile_name",
    "contract_version_for_profile",
    "get_target_table_profile",
]
