"""Keep candidate write admission separate from live target delivery."""

from contextlib import ExitStack
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.composite_target_replay_destinations import (
    bind_target_replay_destinations,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    assert_target_qualification_pair,
    assert_v40_qualification_recovery_paths,
    isolated_target_qualification_destinations,
    isolated_target_qualification_replay_destinations,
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


@pytest.mark.parametrize(
    ("physical", "gold_contract"), [("3.7.0", "1.7.0"), ("4.0.0", "2.0.0")]
)
def test_replay_is_bound_only_inside_parent_qualification(
    tmp_path, physical, gold_contract
):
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
        table_contract=physical,
    ):
        assert_target_qualification_pair(
            composite, table_contract=physical, composite=True
        )
        with ExitStack() as scope:
            bind_target_replay_destinations(
                scope, root, destination, gold_contract, replay, {}
            )
            assert_target_qualification_pair(
                replay, table_contract=physical, composite=True
            )
            assert_target_qualification_pair(
                standalone, table_contract=physical, composite=False
            )
            with pytest.raises(ValueError, match="bound pair"):
                assert_target_qualification_pair(
                    composite, table_contract=physical, composite=True
                )
        assert_target_qualification_pair(
            composite, table_contract=physical, composite=True
        )
        with pytest.raises(ValueError, match="inside the rehearsal root"):
            escaped = tmp_path / "escape"
            isolated = (
                escaped / "output/silver/target",
                escaped / "output/gold/target",
            )
            with isolated_target_qualification_replay_destinations(
                *isolated, destination=escaped, table_contract=physical
            ):
                pytest.fail("an outside replay pair was admitted")


def test_qualification_rejects_invalid_contract_and_overlapping_sinks(tmp_path):
    root = tmp_path / "reports/local/v4"
    root.mkdir(parents=True)
    standalone = (root / "silver/chembl/target", root / "gold/chembl/target")
    with (
        pytest.raises(ValueError, match="Unsupported target qualification contract"),
        isolated_target_qualification_destinations(
            workspace=tmp_path,
            rehearsal_root=root,
            standalone=standalone,
            table_contract="3.6.0",
        ),
    ):
        pytest.fail("an unsupported contract was admitted")
    with (
        pytest.raises(ValueError, match="disjoint target destinations"),
        isolated_target_qualification_destinations(
            workspace=tmp_path,
            rehearsal_root=root,
            standalone=standalone,
            composite=(standalone[0], root / "gold/composite/target"),
        ),
    ):
        pytest.fail("overlapping writer destinations were admitted")


def test_qualification_rejects_redirected_table_destination(tmp_path):
    root = tmp_path / "reports/local/v4"
    root.mkdir(parents=True)
    actual = root / "actual"
    actual.mkdir()
    redirected = root / "redirected"
    try:
        redirected.symlink_to(actual, target_is_directory=True)
    except OSError:
        pytest.skip("symlink privileges unavailable")
    with (
        pytest.raises(ValueError, match="redirected table destinations"),
        isolated_target_qualification_destinations(
            workspace=tmp_path,
            rehearsal_root=root,
            standalone=(redirected, root / "gold/chembl/target"),
        ),
    ):
        pytest.fail("redirected table was admitted")


def test_unbound_v40_replay_and_recovery_fail_closed_but_legacy_replay_is_unchanged(
    tmp_path,
):
    destination = tmp_path / "replay"
    pair = (destination / "output/silver/target", destination / "output/gold/target")
    with isolated_target_qualification_replay_destinations(
        *pair, destination=destination, table_contract="3.7.0"
    ):
        assert not target_qualification_active(table_contract="3.7.0", composite=True)
    with (
        pytest.raises(ValueError, match="isolated qualification root"),
        isolated_target_qualification_replay_destinations(
            *pair, destination=destination, table_contract="4.0.0"
        ),
    ):
        pytest.fail("unbound replay was admitted")
    with pytest.raises(ValueError, match="isolated occurrence"):
        assert_v40_qualification_recovery_paths(
            tmp_path / "evidence", tmp_path / "recovery"
        )


def test_replay_requires_parent_composite_and_exact_output_layers(tmp_path):
    root = tmp_path / "reports/local/v4"
    root.mkdir(parents=True)
    standalone = (root / "silver/chembl/target", root / "gold/chembl/target")
    composite = (root / "silver/composite/target", root / "gold/composite/target")
    destination = root / "replay"
    valid_pair = (
        destination / "output/silver/target",
        destination / "output/gold/target",
    )
    with isolated_target_qualification_destinations(
        workspace=tmp_path, rehearsal_root=root, standalone=standalone
    ):
        with (
            pytest.raises(ValueError, match="parent Composite qualification pair"),
            isolated_target_qualification_replay_destinations(
                *valid_pair, destination=destination, table_contract="4.0.0"
            ),
        ):
            pytest.fail("replay without a parent pair was admitted")
    with isolated_target_qualification_destinations(
        workspace=tmp_path,
        rehearsal_root=root,
        standalone=standalone,
        composite=composite,
    ):
        with (
            pytest.raises(ValueError, match="under its output layer"),
            isolated_target_qualification_replay_destinations(
                destination / "output/silver",
                valid_pair[1],
                destination=destination,
                table_contract="4.0.0",
            ),
        ):
            pytest.fail("writer outside the exact output layer was admitted")
