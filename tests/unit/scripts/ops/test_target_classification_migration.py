"""CLI wiring for preservation-only offline target candidates."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from scripts.ops import target_classification_migration as cli

pytestmark = pytest.mark.unit


@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "resolve_configs_root", lambda: tmp_path / "configs")
    names = (
        "silver",
        "gold",
        "assay",
        "config",
        "candidate_silver",
        "candidate_gold",
        "candidate_config",
        "backup",
    )
    path = tmp_path / "plan.json"
    path.write_text(
        json.dumps(
            {
                "paths": {
                    "workspace": str(tmp_path),
                    **{n: str(tmp_path / n) for n in names},
                },
                "legacy_include_fields": ["target_id"],
                "source_profile": "V30",
                "destination_profile": "V31",
            }
        )
    )
    return path


@pytest.mark.parametrize("present", [True, False])
def test_prepare_forwards_optional_candidate(plan, monkeypatch, present):
    seen = {}
    monkeypatch.setattr(cli, "bind_target_deployment", lambda _: None)

    def prepare(paths, **kwargs):
        seen.update(kwargs)
        return {"phase": "prepared"}

    monkeypatch.setattr(cli, "prepare_target_migration", prepare)
    arguments = ["prepare", "--plan", str(plan)]
    if present:
        arguments += [
            "--offline-candidate",
            "offline/profile.json",
            "--offline-candidate-sha256",
            "a" * 64,
        ]
    assert cli.main(arguments) == 0
    if present:
        assert seen["offline_candidate"] == (
            plan.parent / "offline/profile.json",
            "a" * 64,
        )
    else:
        assert "offline_candidate" not in seen


@pytest.mark.parametrize(
    "arguments",
    [
        ["--offline-candidate", "candidate.json"],
        ["--offline-candidate-sha256", "a" * 64],
        [
            "--offline-candidate",
            "candidate.json",
            "--offline-candidate-sha256",
            "A" * 64,
        ],
        ["--offline-candidate", "candidate.json", "--offline-candidate-sha256", ""],
    ],
)
def test_prepare_rejects_incomplete_or_invalid_pair(arguments, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["prepare", *arguments])
    assert error.value.code == 2
    assert "--offline-candidate" in capsys.readouterr().err


@pytest.mark.parametrize(
    "action",
    ["freeze-inputs", "build-candidates", "promote", "rollback", "contour-report"],
)
def test_other_actions_reject_candidate_arguments(action, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(
            [action, "--offline-candidate", "x", "--offline-candidate-sha256", "a" * 64]
        )
    assert error.value.code == 2
    assert "only to prepare" in capsys.readouterr().err


@pytest.mark.parametrize("candidate", ["../outside.json", "/outside.json"])
def test_prepare_rejects_candidate_outside_workspace(plan, monkeypatch, candidate):
    monkeypatch.setattr(
        cli, "prepare_target_migration", lambda *a, **kw: pytest.fail("called prepare")
    )
    with pytest.raises(ValueError, match="outside"):
        cli.main(
            [
                "prepare",
                "--plan",
                str(plan),
                "--offline-candidate",
                candidate,
                "--offline-candidate-sha256",
                "a" * 64,
            ]
        )


def test_prepare_rejects_symlink_escape(plan, monkeypatch):
    (plan.parent / "link").symlink_to(plan.parent.parent, target_is_directory=True)
    monkeypatch.setattr(
        cli, "prepare_target_migration", lambda *a, **kw: pytest.fail("called prepare")
    )
    with pytest.raises(ValueError, match="outside"):
        cli.main(
            [
                "prepare",
                "--plan",
                str(plan),
                "--offline-candidate",
                "link/profile.json",
                "--offline-candidate-sha256",
                "a" * 64,
            ]
        )


@pytest.fixture
def v33_plan(plan):
    document = json.loads(plan.read_text())
    document.update(source_profile="V31", destination_profile="V33")
    plan.write_text(json.dumps(document))
    return plan


def _rehearsal_arguments(plan):
    return [
        "rehearsal-build-composite",
        "--plan",
        str(plan),
        "--rehearsal-root",
        "reports/local/example",
        "--rehearsal-configs",
        "reports/local/example/configs",
        "--rehearsal-data",
        "reports/local/example/data",
        "--replay-bundle",
        "bundles/target",
        "--replay-sha256",
        "a" * 64,
        "--max-replay-rows",
        "10",
        "--output",
        "reports/local/example/replay",
    ]


def test_rehearsal_cli_binds_isolated_settings_and_forwards_replay(
    v33_plan, monkeypatch, capsys
):
    observed = {}
    binding = object()

    def bind(paths, *, rehearsal_root, configs_root, settings):
        observed["binding"] = (paths, rehearsal_root, configs_root, settings)
        return binding

    async def replay(bundle, digest, output, *, paths, deployment, max_rows):
        observed["replay"] = (bundle, digest, output, paths, deployment, max_rows)
        return {"status": "isolated"}

    monkeypatch.setattr(cli, "bind_target_rehearsal", bind)
    monkeypatch.setattr(cli, "build_target_rehearsal_from_replay", replay)
    assert cli.main(_rehearsal_arguments(v33_plan)) == 0
    paths, root, configs, settings = observed["binding"]
    assert root == v33_plan.parent / "reports/local/example"
    assert configs == root / "configs"
    assert settings.test_mode is True
    assert settings.data_dir == root / "data"
    assert settings.model_config["env_file"] is None
    assert observed["replay"] == (
        v33_plan.parent / "bundles/target",
        "a" * 64,
        root / "replay",
        paths,
        binding,
        10,
    )
    assert json.loads(capsys.readouterr().out) == {"status": "isolated"}


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("--replay-sha256", "A" * 64),
        ("--replay-sha256", "bad"),
        ("--max-replay-rows", "0"),
        ("--max-replay-rows", "-1"),
    ],
)
def test_rehearsal_cli_rejects_invalid_limits_and_digest(v33_plan, option, value):
    arguments = _rehearsal_arguments(v33_plan)
    arguments[arguments.index(option) + 1] = value
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)
    assert error.value.code == 2


@pytest.mark.parametrize("option", ["--replay-bundle", "--output", "--rehearsal-data"])
def test_rehearsal_cli_rejects_paths_outside_workspace(v33_plan, option, monkeypatch):
    monkeypatch.setattr(
        cli, "bind_target_rehearsal", lambda *a, **kw: pytest.fail("called binding")
    )
    arguments = _rehearsal_arguments(v33_plan)
    arguments[arguments.index(option) + 1] = "../outside"
    with pytest.raises(ValueError, match="outside"):
        cli.main(arguments)


def test_rehearsal_cli_rejects_symlink_escape(v33_plan, monkeypatch):
    (v33_plan.parent / "link").symlink_to(
        v33_plan.parent.parent, target_is_directory=True
    )
    monkeypatch.setattr(
        cli, "bind_target_rehearsal", lambda *a, **kw: pytest.fail("called binding")
    )
    arguments = _rehearsal_arguments(v33_plan)
    arguments[arguments.index("--output") + 1] = "link/output"
    with pytest.raises(ValueError, match="outside"):
        cli.main(arguments)


def test_rehearsal_cli_rejects_unrelated_options(v33_plan):
    with pytest.raises(SystemExit) as error:
        cli.main([*_rehearsal_arguments(v33_plan), "--restoration-manifest", "unused"])
    assert error.value.code == 2


def test_rehearsal_cycle_rejects_replay_arguments(v33_plan):
    with pytest.raises(SystemExit) as error:
        cli.main(["rehearsal-cycle", "--plan", str(v33_plan), "--replay-bundle", "x"])
    assert error.value.code == 2


def test_rehearsal_cycle_rejects_non_v33_transition(plan, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["rehearsal-cycle", "--plan", str(plan)])
    assert error.value.code == 2
    assert "requires a V33 destination" in capsys.readouterr().err


def test_live_promotion_still_rejects_v33(v33_plan, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["promote", "--plan", str(v33_plan)])
    assert error.value.code == 2
    assert (
        "unsupported target migration transition V31 -> V33" in capsys.readouterr().err
    )


@pytest.mark.parametrize(
    "primary", [RuntimeError("promotion failed"), KeyboardInterrupt()]
)
def test_rehearsal_cycle_preserves_failure_if_rollback_fails(
    tmp_path, monkeypatch, primary
):
    paths = SimpleNamespace(backup=tmp_path)
    journal = tmp_path / cli._JOURNAL_JSON
    journal.write_text('{"phase": "promoting"}', encoding="utf-8")

    def promote(*args, **kwargs):
        raise primary

    def rollback(*args, **kwargs):
        raise OSError("restore failed")

    monkeypatch.setattr(cli, "prepare_target_migration", lambda *a, **kw: {})
    monkeypatch.setattr(cli, "promote_target_migration", promote)
    monkeypatch.setattr(cli, "rollback_target_migration", rollback)
    with pytest.raises(type(primary)) as error:
        cli._run_rehearsal_cycle(paths, None, (), "V31", "V33")
    assert error.value is primary
    assert "OSError: restore failed" in primary.__notes__[0]
    assert str(journal) in primary.__notes__[0]
