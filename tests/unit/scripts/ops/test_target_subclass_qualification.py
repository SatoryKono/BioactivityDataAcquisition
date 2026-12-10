"""Checks for the isolated target subclass qualification entrypoint."""

from datetime import date
from pathlib import Path

import pytest

from bioetl.interfaces.cli.main import cli
from scripts.ops import target_classification_migration as runner

pytestmark = pytest.mark.unit


pytestmark = pytest.mark.unit


@pytest.fixture
def attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(runner, "REPO_ROOT", tmp_path)
    attempt_root = tmp_path / "reports/local/attempt"
    (attempt_root / "data/output/bronze").mkdir(parents=True)
    target = attempt_root / "configs/entities/chembl/target.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        "pipeline:\n  target_classification:\n    mode: enrich\n"
        '    table_contract: "3.6.0"\n',
        encoding="utf-8",
    )
    composite = attempt_root / "configs/composites/target.yaml"
    composite.parent.mkdir()
    composite.write_text(
        'composite:\n  gold_contract_version: "1.6.0"\n', encoding="utf-8"
    )
    for key in (
        "BIOETL_CONFIGS_ROOT",
        "BIOETL_DATA_DIR",
        "BIOETL_REPORT_ROOT",
        "BIOETL_ARCHIVE_ROOT",
    ):
        monkeypatch.setenv(key, "test-default")
    return attempt_root


@pytest.mark.parametrize(
    ("kind", "entry"),
    [
        ("workflow", ["workflow", "run", "chembl_target"]),
        ("composite", ["run-composite", "--composite", "target"]),
    ],
)
def test_launch_uses_cached_bronze_and_only_attempt_paths(
    attempt: Path, monkeypatch: pytest.MonkeyPatch, kind: str, entry: list[str]
) -> None:
    import os

    def execute(*, args: list[str], standalone_mode: bool) -> int:
        assert not standalone_mode
        assert args[: len(entry)] == entry
        assert args[args.index("--limit") + 1] == "1000"
        assert args[args.index("--cached-bronze-date") + 1] == "2026-12-08"
        assert "--use-cached-bronze" in args
        assert ("--cached-bronze-dependencies" in args) == (kind == "composite")
        for key, relative in (
            ("BIOETL_CONFIGS_ROOT", "configs"),
            ("BIOETL_DATA_DIR", "data"),
            ("BIOETL_REPORT_ROOT", "run-reports"),
            ("BIOETL_ARCHIVE_ROOT", "archive"),
        ):
            assert Path(os.environ[key]) == attempt / relative
        return 0

    monkeypatch.setattr(cli, "main", execute)
    assert (
        runner.main(
            [
                "qualify-subclasses",
                kind,
                "--attempt-root",
                str(attempt),
                "--bronze-date",
                "2026-12-08",
            ]
        )
        == 0
    )
    with pytest.raises(FileExistsError):
        runner._run_subclass_qualification(kind, attempt, date(2026, 12, 8))


def test_refuses_an_attempt_outside_reports_local(
    tmp_path: Path, attempt: Path
) -> None:
    del attempt
    outside = tmp_path / "data" / "attempt"
    outside.mkdir(parents=True)
    with pytest.raises(ValueError, match="dedicated reports/local occurrence"):
        runner._run_subclass_qualification("workflow", outside, date(2026, 12, 8))


def test_v37_qualification_omits_limit_and_requires_gold_17(
    attempt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = attempt / "configs/entities/chembl/target.yaml"
    target.write_text(
        "pipeline:\n  target_classification:\n    mode: enrich\n"
        '    table_contract: "3.7.0"\n',
        encoding="utf-8",
    )
    composite = attempt / "configs/composites/target.yaml"
    composite.write_text(
        'composite:\n  gold_contract_version: "1.7.0"\n', encoding="utf-8"
    )
    seen: list[str] = []

    def execute(*, args: list[str], standalone_mode: bool) -> int:
        del standalone_mode
        seen.extend(args)
        assert "--limit" not in args
        assert args[args.index("--cached-bronze-date") + 1] == "2026-12-08"
        return 0

    monkeypatch.setattr(cli, "main", execute)
    assert (
        runner.main(
            [
                "qualify-subclasses",
                "composite",
                "--attempt-root",
                str(attempt),
                "--bronze-date",
                "2026-12-08",
            ]
        )
        == 0
    )
    assert seen[:2] == ["run-composite", "--composite"]
