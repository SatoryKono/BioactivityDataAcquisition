"""CLI wiring for preservation-only offline target candidates."""

from __future__ import annotations

import json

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
