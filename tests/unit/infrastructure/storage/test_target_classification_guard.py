"""Real Delta schemas prevent destructive writes across target profiles."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pyarrow as pa
import pytest
from deltalake import write_deltalake
from iuphar_target_class.reviewed_enzyme_evidence import REVIEWED_ENZYME_SOURCE_FILES

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
)
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.storage import target_classification_guard as guard
from bioetl.infrastructure.storage.composite_target_replay_destinations import (
    bind_target_replay_destinations,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_target_table_compatibility,
    classification_profile_name,
    contract_version_for_profile,
    get_target_table_profile,
)
from bioetl.infrastructure.storage.target_classification_table import open_target_table
from bioetl.infrastructure.storage.target_contract_transition import (
    contract_version_for_profile as shared_contract_version_for_profile,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("profile", "contract"), [("V30", "3.0.0"), ("V37", "3.7.0"), ("V40", "4.0.0")]
)
def test_profile_contract_remains_shared_with_migration_leaf(profile, contract):
    assert contract_version_for_profile is shared_contract_version_for_profile
    assert shared_contract_version_for_profile(profile) == contract
    with pytest.raises(ValueError, match="unsupported target table profile"):
        shared_contract_version_for_profile("V41")


def _table(path: Path, fields: tuple[str, ...] = ()) -> None:
    write_deltalake(
        str(path),
        pa.table({name: ["fixture"] for name in ("target_id", *fields)}),
    )


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_legacy_modes_accept_real_v30_tables(tmp_path: Path, mode: str) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _table(silver)
    _table(gold)
    assert_target_table_compatibility(silver_path=silver, gold_path=gold, mode=mode)


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_legacy_mode_refuses_enriched_gold_before_clear(
    tmp_path: Path, mode: str
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _table(silver)
    _table(gold, TARGET_CLASSIFICATION_FIELDS)
    with pytest.raises(ValueError, match="physical rollback"):
        assert_target_table_compatibility(silver_path=silver, gold_path=gold, mode=mode)
    assert (silver / "_delta_log").is_dir()
    assert (gold / "_delta_log").is_dir()


def test_enrich_requires_migration_for_real_v30_table(tmp_path: Path) -> None:
    _table(tmp_path / "silver")
    with pytest.raises(ValueError, match="complete-cohort migration"):
        assert_target_table_compatibility(
            silver_path=tmp_path / "silver", gold_path=tmp_path / "gold", mode="enrich"
        )


def test_enrich_accepts_complete_v31_and_empty_candidate_destinations(
    tmp_path: Path,
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    assert_target_table_compatibility(silver_path=silver, gold_path=gold, mode="enrich")
    _table(silver, TARGET_CLASSIFICATION_FIELDS)
    _table(gold, TARGET_CLASSIFICATION_FIELDS)
    assert_target_table_compatibility(silver_path=silver, gold_path=gold, mode="enrich")


def test_profile_inspection_refuses_mixed_pair_and_supports_partial_run(
    tmp_path: Path,
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == "empty"
    _table(silver)
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == "V30"
    _table(gold, TARGET_CLASSIFICATION_FIELDS)
    with pytest.raises(ValueError, match="mixed V30/V31"):
        get_target_table_profile(silver_path=silver, gold_path=gold)


def test_v32_fields_do_not_become_an_implicit_v31_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard, "TARGET_CLASSIFICATION_V32_FIELDS", ("iuphar_subclass",))
    fields = frozenset((*TARGET_CLASSIFICATION_FIELDS, "iuphar_subclass"))
    assert classification_profile_name(fields) == "V32"
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _table(silver, (*TARGET_CLASSIFICATION_FIELDS, "iuphar_subclass"))
    _table(gold, (*TARGET_CLASSIFICATION_FIELDS, "iuphar_subclass"))
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == "V32"
    with pytest.raises(ValueError, match="cannot write an existing V32"):
        assert_target_table_compatibility(
            silver_path=silver, gold_path=gold, mode="enrich"
        )


def test_partial_v32_contract_requires_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        guard,
        "TARGET_CLASSIFICATION_V32_FIELDS",
        ("iuphar_subclass", "iuphar_family_id"),
    )
    fields = frozenset((*TARGET_CLASSIFICATION_FIELDS, "iuphar_subclass"))
    with pytest.raises(ValueError, match="incomplete target classification"):
        classification_profile_name(fields)


def test_partial_schema_and_unrecognised_directory_require_recovery(
    tmp_path: Path,
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _table(silver, (TARGET_CLASSIFICATION_FIELDS[0],))
    with pytest.raises(ValueError, match="incomplete target classification"):
        assert_target_table_compatibility(
            silver_path=silver, gold_path=gold, mode="enrich"
        )
    other = tmp_path / "unrecognised"
    other.mkdir()
    (other / "precious.bin").write_bytes(b"preserve")
    with pytest.raises(ValueError, match="unrecognised target directory"):
        assert_target_table_compatibility(silver_path=other, gold_path=gold, mode="off")
    assert (other / "precious.bin").read_bytes() == b"preserve"


def test_v32_contract_refuses_existing_v30_and_v31_tables(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy"
    current = tmp_path / "current"
    detailed_root = tmp_path / "detailed"
    for root, fields in (
        (legacy, ()),
        (current, TARGET_CLASSIFICATION_FIELDS),
        (
            detailed_root,
            (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS),
        ),
    ):
        _table(root / "silver", fields)
        _table(root / "gold", fields)
    for root in (legacy, current):
        with pytest.raises(ValueError, match="migration is a later task"):
            assert_target_table_compatibility(
                silver_path=root / "silver",
                gold_path=root / "gold",
                mode="enrich",
                table_contract="3.2.0",
            )
    assert_target_table_compatibility(
        silver_path=detailed_root / "silver",
        gold_path=detailed_root / "gold",
        mode="enrich",
        table_contract="3.2.0",
    )
    with pytest.raises(ValueError, match="cannot write an existing V32"):
        assert_target_table_compatibility(
            silver_path=detailed_root / "silver",
            gold_path=detailed_root / "gold",
            mode="enrich",
        )
    with pytest.raises(ValueError, match="physical rollback"):
        assert_target_table_compatibility(
            silver_path=detailed_root / "silver",
            gold_path=detailed_root / "gold",
            mode="off",
        )


@pytest.mark.parametrize("profile", ["V30", "V31", "V32", "V33"])
@pytest.mark.parametrize("destructive", [False, True])
def test_v33_contract_checks_real_physical_tables(
    tmp_path: Path, profile: str, destructive: bool
) -> None:
    fields = {
        "V30": (),
        "V31": TARGET_CLASSIFICATION_FIELDS,
        "V32": (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS),
        "V33": (
            *TARGET_CLASSIFICATION_FIELDS,
            *TARGET_CLASSIFICATION_DETAIL_FIELDS,
            *guard.TARGET_CLASSIFICATION_V33_FIELDS,
        ),
    }[profile]
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _table(silver, fields)
    _table(gold, fields)
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == profile
    assert contract_version_for_profile(profile) == f"3.{profile[-1]}.0"
    kwargs = {
        "silver_path": silver,
        "gold_path": gold,
        "mode": "enrich",
        "table_contract": "3.3.0",
        "destructive": destructive,
    }
    if profile == "V33" and not destructive:
        assert_target_table_compatibility(**kwargs)
    else:
        with pytest.raises(ValueError, match="migration"):
            assert_target_table_compatibility(**kwargs)
    assert (silver / "_delta_log").is_dir() and (gold / "_delta_log").is_dir()


@pytest.mark.parametrize(
    "mode,contract",
    [("off", None), ("shadow", None), ("enrich", "3.1.0"), ("enrich", "3.2.0")],
)
def test_older_contracts_cannot_write_v33(
    tmp_path: Path, mode: str, contract: str | None
) -> None:
    fields = (
        *TARGET_CLASSIFICATION_FIELDS,
        *TARGET_CLASSIFICATION_DETAIL_FIELDS,
        *guard.TARGET_CLASSIFICATION_V33_FIELDS,
    )
    _table(tmp_path / "gold", fields)
    with pytest.raises(ValueError, match="V33"):
        assert_target_table_compatibility(
            silver_path=tmp_path / "silver",
            gold_path=tmp_path / "gold",
            mode=mode,
            table_contract=contract,
            destructive=True,
        )


@pytest.mark.parametrize(
    "fields",
    [
        (
            *TARGET_CLASSIFICATION_FIELDS,
            *TARGET_CLASSIFICATION_DETAIL_FIELDS,
            guard.TARGET_CLASSIFICATION_V33_FIELDS[0],
        ),
        (*TARGET_CLASSIFICATION_FIELDS, *guard.TARGET_CLASSIFICATION_V33_FIELDS),
    ],
)
def test_incomplete_v33_requires_recovery(fields: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="incomplete target classification"):
        classification_profile_name(frozenset(fields))


@pytest.mark.parametrize(
    "missing",
    (
        *TARGET_CLASSIFICATION_FIELDS,
        *TARGET_CLASSIFICATION_DETAIL_FIELDS,
        *guard.TARGET_CLASSIFICATION_V33_FIELDS,
    ),
)
@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_v33_rejects_each_missing_column_before_destructive_write(
    tmp_path: Path, missing: str, layer: str
) -> None:
    fields = (
        *TARGET_CLASSIFICATION_FIELDS,
        *TARGET_CLASSIFICATION_DETAIL_FIELDS,
        *guard.TARGET_CLASSIFICATION_V33_FIELDS,
    )
    assert len(fields) == 24
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _table(
        silver,
        tuple(field for field in fields if layer != "silver" or field != missing),
    )
    _table(
        gold, tuple(field for field in fields if layer != "gold" or field != missing)
    )
    with pytest.raises(ValueError, match="incomplete target classification"):
        assert_target_table_compatibility(
            silver_path=silver,
            gold_path=gold,
            mode="enrich",
            table_contract="3.3.0",
            destructive=False,
        )
    assert (silver / "_delta_log").is_dir()
    assert (gold / "_delta_log").is_dir()


def test_v33_accepts_empty_destinations_and_rejects_mixed_profiles(
    tmp_path: Path,
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    assert_target_table_compatibility(
        silver_path=silver,
        gold_path=gold,
        mode="enrich",
        table_contract="3.3.0",
        destructive=True,
    )
    _table(
        silver, (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS)
    )
    _table(
        gold,
        (
            *TARGET_CLASSIFICATION_FIELDS,
            *TARGET_CLASSIFICATION_DETAIL_FIELDS,
            *guard.TARGET_CLASSIFICATION_V33_FIELDS,
        ),
    )
    with pytest.raises(ValueError, match="mixed V32/V33"):
        get_target_table_profile(silver_path=silver, gold_path=gold)


def test_v34_compatibility_is_checked_before_writing_either_destination(
    tmp_path: Path,
) -> None:
    v33 = (
        *TARGET_CLASSIFICATION_FIELDS,
        *TARGET_CLASSIFICATION_DETAIL_FIELDS,
        *guard.TARGET_CLASSIFICATION_V33_FIELDS,
    )
    v34 = (*v33, *guard.TARGET_CLASSIFICATION_V34_FIELDS)
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    kwargs = {"silver_path": silver, "gold_path": gold, "mode": "enrich"}
    assert_target_table_compatibility(**kwargs, table_contract="3.4.0")
    _table(silver, v34)
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == "V34"
    assert contract_version_for_profile("V34") == "3.4.0"
    assert_target_table_compatibility(**kwargs, table_contract="3.4.0")
    with pytest.raises(ValueError, match="before destructive writes"):
        assert_target_table_compatibility(
            **kwargs, table_contract="3.4.0", destructive=True
        )
    for older in ("3.1.0", "3.2.0", "3.3.0"):
        with pytest.raises(ValueError, match="V34 target requires physical rollback"):
            assert_target_table_compatibility(**kwargs, table_contract=older)
    with pytest.raises(ValueError, match="V34 target requires physical rollback"):
        assert_target_table_compatibility(
            silver_path=silver, gold_path=gold, mode="off"
        )
    _table(gold, v33)
    with pytest.raises(ValueError, match="mixed V33/V34"):
        get_target_table_profile(silver_path=silver, gold_path=gold)
    with pytest.raises(
        ValueError, match="requires an empty destination or an existing V34"
    ):
        assert_target_table_compatibility(**kwargs, table_contract="3.4.0")
    for name in v34:
        with pytest.raises(ValueError, match="incomplete target classification"):
            classification_profile_name(frozenset(v34) - {name})


def test_ec_contract_rejects_partial_columns_and_cross_version_writes(
    tmp_path: Path,
) -> None:
    from bioetl.domain.config.target_classification import (
        target_classification_fields_for_version,
    )

    previous = target_classification_fields_for_version("3.4.0")
    current = target_classification_fields_for_version("3.5.0")
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    options = {"silver_path": silver, "gold_path": gold, "mode": "enrich"}
    assert_target_table_compatibility(**options, table_contract="3.5.0")
    _table(silver, current)
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == "V35"
    assert contract_version_for_profile("V35") == "3.5.0"
    assert_target_table_compatibility(**options, table_contract="3.5.0")
    with pytest.raises(ValueError, match="before destructive writes"):
        assert_target_table_compatibility(
            **options, table_contract="3.5.0", destructive=True
        )
    for older in ("3.1.0", "3.2.0", "3.3.0", "3.4.0"):
        with pytest.raises(ValueError, match="V35 target requires physical rollback"):
            assert_target_table_compatibility(**options, table_contract=older)
    _table(gold, previous)
    with pytest.raises(ValueError, match="mixed V34/V35"):
        get_target_table_profile(silver_path=silver, gold_path=gold)
    with pytest.raises(
        ValueError, match="requires an empty destination or an existing V35"
    ):
        assert_target_table_compatibility(**options, table_contract="3.5.0")
    for name in current:
        with pytest.raises(ValueError, match="incomplete target classification"):
            classification_profile_name(frozenset(current) - {name})


def _v36_table(
    path: Path, marker: str | None = ENZYME_SUBCLASS_PROJECTION_VERSION
) -> None:
    from bioetl.domain.config.target_classification import (
        target_classification_fields_for_version,
    )

    fields = target_classification_fields_for_version("3.6.0")
    values = {name: pa.array(["fixture"], type=pa.string()) for name in fields}
    (column,) = guard.TARGET_CLASSIFICATION_V36_FIELDS
    values[column] = pa.array([marker], type=pa.string())
    write_deltalake(str(path), pa.table(values))


@pytest.fixture
def v36_occurrence(tmp_path: Path) -> Path:
    root = tmp_path / "reports" / "local" / "candidate"
    root.mkdir(parents=True)
    return root


def test_v36_blocks_unbound_and_swapped_destinations(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    silver, gold = (v36_occurrence / name for name in ("silver", "gold"))
    options = {
        "silver_path": silver,
        "gold_path": gold,
        "mode": "enrich",
        "table_contract": "3.6.0",
    }
    with pytest.raises(ValueError, match="isolated target destination binding"):
        assert_target_table_compatibility(**options)
    with guard.isolated_target_v36_destinations(
        workspace=tmp_path, rehearsal_root=v36_occurrence, standalone=(silver, gold)
    ):
        assert not guard.isolated_target_v36_source_root().exists()
        assert_target_table_compatibility(**options)
        with pytest.raises(ValueError, match="differ from the bound pair"):
            assert_target_table_compatibility(
                **{**options, "silver_path": gold, "gold_path": silver}
            )
        with pytest.raises(ValueError, match="stay inside"):
            assert_target_table_compatibility(
                **{**options, "gold_path": tmp_path / "working-gold"}
            )
    with pytest.raises(ValueError, match="isolated target destination binding"):
        assert_target_table_compatibility(**options)
    assert not any(path.exists() for path in (silver, gold))


@pytest.mark.parametrize("marker", ["0.0.0", "2.1.0", None])
def test_v36_rejects_unknown_and_unset_physical_marker(
    tmp_path: Path, v36_occurrence: Path, marker: str | None
) -> None:
    silver, gold = (v36_occurrence / name for name in ("silver", "gold"))
    _v36_table(silver, marker)
    _v36_table(gold)
    options = {
        "silver_path": silver,
        "gold_path": gold,
        "mode": "enrich",
        "table_contract": "3.6.0",
    }
    with guard.isolated_target_v36_destinations(
        workspace=tmp_path, rehearsal_root=v36_occurrence, standalone=(silver, gold)
    ):
        with pytest.raises(ValueError, match="unknown projection version"):
            assert_target_table_compatibility(**options)
    with pytest.raises(ValueError, match="unknown projection version"):
        get_target_table_profile(silver_path=silver, gold_path=gold)


def test_v36_and_v35_cannot_write_each_others_destinations(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    from bioetl.domain.config.target_classification import (
        target_classification_fields_for_version,
    )

    silver, gold = (v36_occurrence / name for name in ("silver", "gold"))
    _v36_table(silver)
    options = {"silver_path": silver, "gold_path": gold, "mode": "enrich"}
    assert get_target_table_profile(silver_path=silver, gold_path=gold) == "V36"
    assert contract_version_for_profile("V36") == "3.6.0"
    with pytest.raises(ValueError, match="V36 target requires physical rollback"):
        assert_target_table_compatibility(**options, table_contract="3.5.0")
    with guard.isolated_target_v36_destinations(
        workspace=tmp_path, rehearsal_root=v36_occurrence, standalone=(silver, gold)
    ):
        assert_target_table_compatibility(**options, table_contract="3.6.0")
        with pytest.raises(ValueError, match="before destructive writes"):
            assert_target_table_compatibility(
                **options, table_contract="3.6.0", destructive=True
            )
        _table(gold, target_classification_fields_for_version("3.5.0"))
        with pytest.raises(ValueError, match="existing V36"):
            assert_target_table_compatibility(**options, table_contract="3.6.0")
    with pytest.raises(ValueError, match="mixed V35/V36"):
        get_target_table_profile(silver_path=silver, gold_path=gold)


@pytest.mark.parametrize(
    ("stage", "resolver", "expected"),
    [
        (None, None, "classification stage"),
        (None, Mock(), "classification stage"),
        (SimpleNamespace(), None, "destination resolver"),
    ],
)
def test_v37_composite_builder_requires_stage_and_resolver(
    stage: object, resolver: object, expected: str
) -> None:
    from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
        _bind_target_destination_guard,
    )

    config = SimpleNamespace(gold_contract_version="1.7.0")
    storage = SimpleNamespace(merged_transaction_targets=resolver)
    with pytest.raises(ValueError, match=expected):
        _bind_target_destination_guard(config, storage, stage)


def _v37_composite_table(
    path: Path, *, marker: str | None, missing: str | None = None
) -> None:
    from bioetl.domain.contracts.gold.composite_target_v170 import (
        CompositeTargetGoldSchemaV170,
    )
    from bioetl.domain.config.target_classification import (
        target_classification_fields_for_version,
    )

    schema = CompositeTargetGoldSchemaV170.to_schema().columns
    fields = {
        name: pa.array(["fixture"], type=pa.string())
        for name in target_classification_fields_for_version("3.7.0")
        if name in schema and name != missing
    }
    fields[EFFECTIVE_SUBCLASS_MARKER] = pa.array([marker], type=pa.string())
    write_deltalake(str(path), pa.table(fields))


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_v37_composite_refuses_unlogged_and_incomplete_pairs(
    tmp_path: Path, layer: str
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    existing = tmp_path / layer
    existing.mkdir()
    options = {
        "silver_path": silver,
        "gold_path": gold,
        "gold_contract_version": "1.7.0",
    }
    guard.assert_composite_target_table_compatibility(**options)
    invalid = existing / "not-delta"
    invalid.touch()
    with pytest.raises(ValueError, match="unrecognised target directory") as error:
        guard.assert_composite_target_table_compatibility(**options)
    assert f"{layer.title()} destination:" in error.value.__notes__[0]
    invalid.unlink()
    _v37_composite_table(existing, marker=EFFECTIVE_SUBCLASS_VERSION)
    with pytest.raises(ValueError, match="requires a complete Silver/Gold"):
        guard.assert_composite_target_table_compatibility(**options)
    other = silver if layer == "gold" else gold
    _v37_composite_table(other, marker=EFFECTIVE_SUBCLASS_VERSION)
    guard.assert_composite_target_table_compatibility(**options)


@pytest.mark.parametrize(
    ("marker", "missing", "expected"),
    [
        (None, None, "unknown projection version"),
        ("stale", None, "unknown projection version"),
        (EFFECTIVE_SUBCLASS_VERSION, "target_subclass_evidence", "existing V37"),
    ],
)
def test_v37_composite_refuses_invalid_decisions(
    tmp_path: Path, marker: str | None, missing: str | None, expected: str
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    _v37_composite_table(silver, marker=EFFECTIVE_SUBCLASS_VERSION)
    _v37_composite_table(gold, marker=marker, missing=missing)
    with pytest.raises(ValueError, match=expected) as error:
        guard.assert_composite_target_table_compatibility(
            silver_path=silver, gold_path=gold, gold_contract_version="1.7.0"
        )
    assert "Gold destination:" in error.value.__notes__[0]


@pytest.mark.parametrize("version", ["1.1.0", "1.2.0", "1.3.0", "1.4.0", "1.5.0"])
def test_composite_historical_contracts_still_accept_unlogged_paths(
    tmp_path: Path, version: str
) -> None:
    silver, gold = tmp_path / "silver", tmp_path / "gold"
    silver.mkdir()
    (silver / "auxiliary").touch()
    guard.assert_composite_target_table_compatibility(
        silver_path=silver, gold_path=gold, gold_contract_version=version
    )


def test_v36_composite_checks_both_existing_outputs(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    silver, gold = (v36_occurrence / name for name in ("silver", "gold"))
    options = {"silver_path": silver, "gold_path": gold}
    check = guard.assert_composite_target_table_compatibility
    with pytest.raises(ValueError, match="isolated target destination binding"):
        check(**options, gold_contract_version="1.6.0")
    with guard.isolated_target_v36_destinations(
        workspace=tmp_path, rehearsal_root=v36_occurrence, composite=(silver, gold)
    ):
        check(**options, gold_contract_version="1.6.0")
        _v36_table(silver)
        check(**options, gold_contract_version="1.6.0")
        with pytest.raises(ValueError, match="requires Gold contract 1.6.0"):
            check(**options, gold_contract_version="1.5.0")
        _table(gold, guard.TARGET_CLASSIFICATION_V35_FIELDS)
        with pytest.raises(ValueError, match="existing V36"):
            check(**options, gold_contract_version="1.6.0")


def test_v36_does_not_share_storage_with_reviewed_sources(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    with pytest.raises(ValueError, match="disjoint"):
        with guard.isolated_target_v36_destinations(
            workspace=tmp_path,
            rehearsal_root=v36_occurrence,
            standalone=(
                v36_occurrence / "reviewed-enzyme-sources",
                v36_occurrence / "gold",
            ),
        ):
            pytest.fail("overlapping destination admitted")


def test_v36_composite_resolves_actual_writer_pair_and_rechecks_its_seal(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
        _bind_target_destination_guard,
    )
    from bioetl.domain.types.merged_transaction import MergedTransactionTargets

    silver, gold = (v36_occurrence / name for name in ("actual-silver", "actual-gold"))
    names = {"silver_table": "composite/target", "gold_table": "composite/target"}
    actual = MergedTransactionTargets(
        silver_uri=str(silver), gold_uri=str(gold), **names
    )
    wrong = MergedTransactionTargets(
        silver_uri=str(silver), gold_uri=str(v36_occurrence / "other-gold"), **names
    )
    storage = SimpleNamespace(merged_transaction_targets=Mock(return_value=actual))
    stage = SimpleNamespace(bind_destination_validator=Mock())
    config = SimpleNamespace(
        gold_contract_version="1.6.0",
        merge=SimpleNamespace(
            output_silver_path="silver/composite/target",
            output_gold_path="gold/composite/target",
        ),
    )
    with pytest.raises(ValueError, match="isolated target destination binding"):
        _bind_target_destination_guard(config, storage, stage)
    stage.bind_destination_validator.assert_not_called()
    with guard.isolated_target_v36_destinations(
        workspace=tmp_path, rehearsal_root=v36_occurrence, composite=(silver, gold)
    ):
        _bind_target_destination_guard(config, storage, stage)
        storage.merged_transaction_targets.assert_called_with(*names.values())
        validate = stage.bind_destination_validator.call_args.args[0]
        validate(actual)
        with pytest.raises(ValueError, match="differ from the bound pair"):
            validate(wrong)


def test_v36_composite_replay_binds_only_child_outputs_and_bundle_evidence(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    parent = (v36_occurrence / "silver", v36_occurrence / "gold")
    bundle = v36_occurrence / "report" / "replay"
    destination = bundle / "verification"
    replay = tuple(
        destination / "output" / layer / "composite" / "target"
        for layer in ("silver", "gold")
    )
    artifacts = bundle / "reviewed-enzyme-sources"

    def check(pair: tuple[Path, ...]) -> None:
        guard.assert_composite_target_table_compatibility(
            silver_path=pair[0], gold_path=pair[1], gold_contract_version="1.6.0"
        )

    with pytest.raises(ValueError, match="isolated target destination binding"):
        with guard.isolated_target_v36_replay_destinations(
            *replay, destination=destination
        ):
            pytest.fail("unbound replay admitted")

    with guard.isolated_target_v36_destinations(
        workspace=tmp_path, rehearsal_root=v36_occurrence, composite=parent
    ):
        with guard.isolated_target_v36_replay_destinations(
            *replay, destination=destination
        ):
            check(replay)
            assert guard.isolated_target_v36_source_root() == (
                v36_occurrence / "reviewed-enzyme-sources"
            )
            with pytest.raises(ValueError, match="differ from the bound pair"):
                check(parent)
        artifacts.mkdir(parents=True, exist_ok=True)
        reviewed_file = REVIEWED_ENZYME_SOURCE_FILES[0]
        (artifacts / reviewed_file).write_text("fixture", encoding="utf-8")
        targets = (replay[0], replay[1])
        with (
            pytest.raises(ValueError, match="missing or unbound"),
            ExitStack() as rejected_scope,
        ):
            bind_target_replay_destinations(
                rejected_scope, bundle, destination, "1.6.0", targets, {}
            )
        with ExitStack() as scope:
            bind_target_replay_destinations(
                scope,
                bundle,
                destination,
                "1.6.0",
                targets,
                {f"reviewed-enzyme-sources/{reviewed_file}": {}},
            )
            check(replay)
            assert guard.isolated_target_v36_source_root() == artifacts
        check(parent)
        assert guard.isolated_target_v36_source_root() == (
            v36_occurrence / "reviewed-enzyme-sources"
        )
        with pytest.raises(ValueError, match="differ from the bound pair"):
            check(replay)


def test_v36_composite_replay_rejects_outside_and_overlapping_output_roots(
    tmp_path: Path, v36_occurrence: Path
) -> None:
    parent_silver, parent_gold = (v36_occurrence / name for name in ("silver", "gold"))
    with guard.isolated_target_v36_destinations(
        workspace=tmp_path,
        rehearsal_root=v36_occurrence,
        composite=(parent_silver, parent_gold),
    ):
        for destination, error in (
            (tmp_path / "working", "stay inside"),
            (parent_gold / "replay", "disjoint"),
            (v36_occurrence / "reviewed-enzyme-sources", "disjoint"),
        ):
            with pytest.raises(ValueError, match=error):
                with guard.isolated_target_v36_replay_destinations(
                    destination / "output" / "silver" / "composite" / "target",
                    destination / "output" / "gold" / "composite" / "target",
                    destination=destination,
                ):
                    pytest.fail("unsafe replay path admitted")
        destination = v36_occurrence / "replay" / "verification"
        with pytest.raises(ValueError, match="under its output layer"):
            with guard.isolated_target_v36_replay_destinations(
                parent_silver,
                destination / "output" / "gold" / "composite" / "target",
                destination=destination,
            ):
                pytest.fail("parent writer routed to replay")


def _empty_table(
    path: Path, fields: tuple[str, ...], *, marker_int: bool = False
) -> None:
    schema_fields: list[pa.Field] = [pa.field("target_id", pa.string())]
    for name in fields:
        dtype = (
            pa.int64()
            if marker_int and name == "effective_subclass_projection_version"
            else pa.string()
        )
        schema_fields.append(pa.field(name, dtype))
    schema = pa.schema(schema_fields)
    empty = pa.Table.from_arrays(
        [pa.array([], type=field.type) for field in schema],
        schema=schema,
    )
    write_deltalake(str(path), empty)


def test_empty_delta_tables_validate_schema_marker_and_partial_pair(
    tmp_path: Path,
) -> None:
    from bioetl.domain.config.target_classification import (
        target_classification_fields_for_version,
    )

    v37_fields = tuple(sorted(target_classification_fields_for_version("3.7.0")))
    silver, gold = tmp_path / "ok-silver", tmp_path / "ok-gold"
    _empty_table(silver, v37_fields)
    _empty_table(gold, v37_fields)
    guard.assert_composite_target_table_compatibility(
        silver_path=silver, gold_path=gold, gold_contract_version="1.7.0"
    )

    # Partial pair: single empty Silver table fails closed
    partial_silver, missing_gold = tmp_path / "p-silver", tmp_path / "p-gold"
    _empty_table(partial_silver, v37_fields)
    with pytest.raises(ValueError, match="complete Silver/Gold destination pair"):
        guard.assert_composite_target_table_compatibility(
            silver_path=partial_silver,
            gold_path=missing_gold,
            gold_contract_version="1.7.0",
        )

    # Wrong marker type (int64) on empty Delta table fails with destination note
    bad_silver, bad_gold = tmp_path / "int-silver", tmp_path / "int-gold"
    _empty_table(bad_silver, v37_fields, marker_int=True)
    _empty_table(bad_gold, v37_fields)
    with pytest.raises(
        ValueError, match="V37 projection version column must contain strings"
    ) as int_exc:
        guard.assert_composite_target_table_compatibility(
            silver_path=bad_silver,
            gold_path=bad_gold,
            gold_contract_version="1.7.0",
        )
    assert any("silver" in note.lower() for note in int_exc.value.__notes__)

    # Missing V37 columns on empty Delta table fails with destination note
    v36_fields = (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS)
    v36_silver, v36_gold = tmp_path / "v36-silver", tmp_path / "v36-gold"
    _empty_table(v36_silver, v36_fields)
    _empty_table(v36_gold, v36_fields)
    with pytest.raises(ValueError, match="1.7.0"):
        guard.assert_composite_target_table_compatibility(
            silver_path=v36_silver,
            gold_path=v36_gold,
            gold_contract_version="1.7.0",
        )

    # Empty _delta_log directory without commits raises ValueError with destination note
    corrupt_silver, corrupt_gold = tmp_path / "c-silver", tmp_path / "c-gold"
    (corrupt_silver / "_delta_log").mkdir(parents=True)
    _empty_table(corrupt_gold, v37_fields)
    with pytest.raises(
        ValueError, match="unreadable Delta target directory"
    ) as corrupt_exc:
        guard.assert_composite_target_table_compatibility(
            silver_path=corrupt_silver,
            gold_path=corrupt_gold,
            gold_contract_version="1.7.0",
        )
    assert any("silver" in note.lower() for note in corrupt_exc.value.__notes__)


@pytest.mark.parametrize("policy_matches", (True, False))
def test_composite_v40_projection_requires_effective_subclass_v4_policy(
    tmp_path: Path, policy_matches: bool
) -> None:
    table_path = tmp_path / "composite"
    policy = (
        EFFECTIVE_SUBCLASS_V4_POLICY_SHA256 if policy_matches else "different-policy"
    )
    write_deltalake(
        str(table_path),
        pa.table(
            {
                "target_id": ["fixture"],
                EFFECTIVE_SUBCLASS_MARKER: [EFFECTIVE_SUBCLASS_V4_VERSION],
                EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: [policy],
            }
        ),
    )
    opened = open_target_table(table_path)
    assert opened is not None
    if policy_matches:
        opened.validate_composite_projection_version("2.0.0")
    else:
        with pytest.raises(ValueError, match="V40 target table contains an unknown"):
            opened.validate_composite_projection_version("2.0.0")
