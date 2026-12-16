"""Keep candidate write admission separate from live target delivery."""

from contextlib import ExitStack
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.composite_target_replay_destinations import (
    bind_target_replay_destinations,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    assert_target_qualification_pair,
    isolated_target_qualification_destinations,
    isolated_target_v40_replay_destinations,
    target_qualification_active,
)

pytestmark = pytest.mark.unit


def test_v4_qualification_is_scoped_and_restores_context(tmp_path):
    root = tmp_path / "reports/local/v4"
    root.mkdir(parents=True)
    pair = (root / "silver/chembl/target", root / "gold/chembl/target")
    assert not target_qualification_active(table_contract="4.0.0", composite=False)
    with isolated_target_qualification_destinations(
        workspace=tmp_path, rehearsal_root=root, standalone=pair
    ):
        assert target_qualification_active(table_contract="4.0.0", composite=False)
        assert_target_qualification_pair(pair, table_contract="4.0.0", composite=False)
        with pytest.raises(ValueError, match="no approved Composite pair"):
            target_qualification_active(table_contract="4.0.0", composite=True)
        with pytest.raises(ValueError, match="bound pair"):
            assert_target_qualification_pair(
                (pair[0], tmp_path / "outside"), table_contract="4.0.0", composite=False
            )
    assert not target_qualification_active(table_contract="4.0.0", composite=False)


def test_v4_qualification_refuses_outside_root(tmp_path):
    root = tmp_path / "reports/local/v4"
    root.mkdir(parents=True)
    with (
        pytest.raises(ValueError, match="inside the rehearsal root"),
        isolated_target_qualification_destinations(
            workspace=tmp_path,
            rehearsal_root=root,
            standalone=(root / "silver", tmp_path / "outside"),
        ),
    ):
        pytest.fail("an invalid qualification pair was admitted")


def test_v4_qualification_rejects_relative_or_dotdot_before_nesting(tmp_path):
    root = (tmp_path / "reports/local/v4").resolve()
    root.mkdir(parents=True)
    with (
        pytest.raises(ValueError, match="absolute destinations without"),
        isolated_target_qualification_destinations(
            workspace=tmp_path.resolve(),
            rehearsal_root=root,
            standalone=(
                Path("relative/silver"),
                root / "gold/chembl/target",
            ),
        ),
    ):
        pytest.fail("a relative destination was admitted")
    with (
        pytest.raises(ValueError, match="absolute destinations without"),
        isolated_target_qualification_destinations(
            workspace=tmp_path.resolve(),
            rehearsal_root=root,
            standalone=(
                root / "silver" / ".." / "escape",
                root / "gold/chembl/target",
            ),
        ),
    ):
        pytest.fail("a '..' destination was admitted")


def test_v4_replay_is_bound_only_inside_parent_qualification(tmp_path):
    root = tmp_path / "reports/local/v4"
    root.mkdir(parents=True)
    standalone = (root / "silver/chembl/target", root / "gold/chembl/target")
    composite = (root / "silver/composite/target", root / "gold/composite/target")
    destination = root / "replay"
    replay = (destination / "output/silver/target", destination / "output/gold/target")
    with isolated_target_qualification_destinations(
        workspace=tmp_path,
        rehearsal_root=root,
        standalone=standalone,
        composite=composite,
    ):
        assert_target_qualification_pair(
            composite, table_contract="4.0.0", composite=True
        )
        with ExitStack() as scope:
            bind_target_replay_destinations(
                scope, root, destination, "2.0.0", replay, {}
            )
            assert_target_qualification_pair(
                replay, table_contract="4.0.0", composite=True
            )
            assert_target_qualification_pair(
                standalone, table_contract="4.0.0", composite=False
            )
            with pytest.raises(ValueError, match="bound pair"):
                assert_target_qualification_pair(
                    composite, table_contract="4.0.0", composite=True
                )
        assert_target_qualification_pair(
            composite, table_contract="4.0.0", composite=True
        )
        with pytest.raises(ValueError, match="inside the rehearsal root"):
            escaped = tmp_path / "escape"
            isolated = (
                escaped / "output/silver/target",
                escaped / "output/gold/target",
            )
            with isolated_target_v40_replay_destinations(
                *isolated, destination=escaped
            ):
                pytest.fail("an outside replay pair was admitted")
