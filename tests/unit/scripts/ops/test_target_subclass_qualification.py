"""Checks for the isolated target subclass qualification entrypoint."""

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
import yaml

from bioetl.infrastructure.storage.target_v40_qualification import (
    assert_target_qualification_pair,
    target_qualification_active,
)
from bioetl.interfaces.cli.main import cli
from scripts.ops import target_classification_migration as runner

pytestmark = pytest.mark.unit


@pytest.fixture
def v4_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copy real pinned inputs into a small independent workspace."""
    source = runner.REPO_ROOT / "configs"
    configs = tmp_path / "configs"
    for rel in (
        runner._TARGET,
        runner._COMPOSITE,
        Path(runner._CANDIDATE_V4) / "admission-v1.json",
        Path(runner._CANDIDATE_V4) / "qualification-v1.json",
    ):
        (configs / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, configs / rel)
    profile = Path("reference/iuphar/2026.3.1")
    shutil.copytree(source / profile, configs / profile)
    monkeypatch.setattr(runner, "REPO_ROOT", tmp_path)
    root = tmp_path / "reports/local/candidate"
    root.mkdir(parents=True)
    return root


def test_stage_v4_explicit_pair_and_preserve_defaults(v4_workspace: Path) -> None:
    default = runner.REPO_ROOT / "configs"
    before = {
        p: (default / p).read_bytes() for p in (runner._TARGET, runner._COMPOSITE)
    }
    args = ["prepare-v4-config", "--attempt-root", str(v4_workspace)]
    assert runner.main(args) == 0
    staged = v4_workspace / "configs"
    assert runner._qualification_table_contract("workflow", staged) == "4.0.0"
    assert runner._qualification_table_contract("composite", staged) == "4.0.0"
    assert runner._qualification_table_contract("composite", default) == "3.7.0"
    expected = yaml.safe_load(before[runner._TARGET])
    expected["pipeline"]["target_classification"]["table_contract"] = "4.0.0"
    assert yaml.safe_load((staged / runner._TARGET).read_bytes()) == expected
    expected = yaml.safe_load(before[runner._COMPOSITE])
    expected["composite"]["gold_contract_version"] = "2.0.0"
    assert yaml.safe_load((staged / runner._COMPOSITE).read_bytes()) == expected
    assert all((default / p).read_bytes() == raw for p, raw in before.items())
    with pytest.raises(SystemExit) as exc:
        runner.main(args)
    assert exc.value.code == 2


@pytest.mark.parametrize("tamper", ["target", "gold", "hash", "admission", "outside"])
def test_stage_v4_rejects_unbound_config(
    v4_workspace: Path, tamper: str, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = runner.REPO_ROOT / "configs" / runner._CANDIDATE_V4
    path = folder / "qualification-v1.json"
    data = json.loads(path.read_bytes())
    root = v4_workspace
    expected = "pinned legacy"
    if tamper == "target":
        data["target_classification"]["table_contract"] = "3.7.0"
    elif tamper == "gold":
        data["gold_contract_version"] = "1.7.0"
        expected = "Composite contract differs"
    elif tamper == "hash":
        data["target_classification"]["snapshot_manifest_sha256"] = "0" * 64
    elif tamper == "admission":
        (folder / "admission-v1.json").write_bytes(b"{}")
        expected = "admission SHA-256 mismatch"
    else:
        root = runner.REPO_ROOT / "data"
        root.mkdir()
        expected = "dedicated reports/local occurrence"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        runner.main(["prepare-v4-config", "--attempt-root", str(root)])
    assert exc.value.code == 2
    assert expected in capsys.readouterr().err
    assert not list(root.iterdir())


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


_EVIDENCE = (
    Path(__file__).resolve().parents[4] / "reports" / "evidence" / "target-gold-v13"
)


@pytest.mark.parametrize("kind", ["workflow", "composite"])
def test_v37_full_cache_qualification_is_not_a_sample(kind: str) -> None:
    args = runner._qualification_command(kind, "3.7.0", date(2026, 12, 16))
    assert "--limit" not in args
    assert "--sample" not in args
    assert "--use-cached-bronze" in args
    assert args[args.index("--cached-bronze-date") + 1] == "2026-12-16"


@pytest.mark.parametrize(
    ("physical", "kind", "limited"),
    [
        ("3.6.0", "workflow", True),
        ("3.6.0", "composite", True),
        ("3.7.0", "workflow", False),
        ("3.7.0", "composite", False),
        ("4.0.0", "workflow", True),
        ("4.0.0", "composite", True),
    ],
)
def test_rf117_qualification_command_matrix(
    physical: str, kind: str, limited: bool
) -> None:
    """Lock AUD-005: four limited commands and two full-cache commands."""
    args = runner._qualification_command(kind, physical, date(2026, 12, 18))
    assert ("--limit" in args) is limited
    if limited:
        assert args[args.index("--limit") + 1] == "1000"
    assert "--use-cached-bronze" in args
    assert args[args.index("--cached-bronze-date") + 1] == "2026-12-18"
    # Absence of --limit is not a full-qualification certificate.
    assert "full_qualification" not in " ".join(args)


@pytest.mark.parametrize("kind", ["workflow", "composite"])
@pytest.mark.parametrize("physical", ["3.5.0", "5.0.0", "unknown"])
def test_rf117_unknown_physical_rejected_in_both_modes(
    kind: str, physical: str
) -> None:
    with pytest.raises(ValueError, match="physical target 3.6.0, 3.7.0 or 4.0.0"):
        runner._qualification_command(kind, physical, date(2026, 12, 18))


@pytest.mark.parametrize("kind", ["workflow", "composite"])
def test_v40_full_cohort_runs_only_in_isolated_candidate_destinations(
    attempt: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    (attempt / "configs/entities/chembl/target.yaml").write_text(
        "pipeline:\n  target_classification:\n    mode: enrich\n"
        '    table_contract: "4.0.0"\n',
        encoding="utf-8",
    )
    (attempt / "configs/composites/target.yaml").write_text(
        'composite:\n  gold_contract_version: "2.0.0"\n', encoding="utf-8"
    )
    composite = kind == "composite"
    owner = "composite" if composite else "chembl"
    destinations = (
        attempt / "data/output/silver" / owner / "target",
        attempt / "data/output/gold" / owner / "target",
    )
    executed: list[list[str]] = []

    def execute(*, args: list[str], standalone_mode: bool) -> int:
        assert not standalone_mode
        assert "--limit" not in args and "--sample" not in args
        assert "--use-cached-bronze" in args
        assert args[args.index("--cached-bronze-date") + 1] == "2026-12-08"
        assert target_qualification_active(table_contract="4.0.0", composite=composite)
        assert_target_qualification_pair(
            destinations, table_contract="4.0.0", composite=composite
        )
        executed.append(args)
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
                "--full-cohort",
            ]
        )
        == 0
    )
    assert len(executed) == 1
    assert not target_qualification_active(table_contract="4.0.0", composite=composite)


def test_v36_rehearsal_cannot_opt_into_full_cohort(attempt: Path) -> None:
    with pytest.raises(ValueError, match="Full-cohort qualification requires"):
        runner._run_subclass_qualification(
            "workflow", attempt, date(2026, 12, 8), full_cohort=True
        )
    assert not (attempt / ".target-subclass-qualification").exists()


@pytest.mark.parametrize("kind", ["workflow", "composite"])
def test_rf117_unknown_table_contract_rejected(attempt: Path, kind: str) -> None:
    target = attempt / "configs/entities/chembl/target.yaml"
    target.write_text(
        "pipeline:\n  target_classification:\n    mode: enrich\n"
        '    table_contract: "9.9.9"\n',
        encoding="utf-8",
    )
    (attempt / "configs/composites/target.yaml").write_text(
        'composite:\n  gold_contract_version: "1.7.0"\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="3.6.0, 3.7.0 or 4.0.0"):
        runner._qualification_table_contract(kind, attempt / "configs")


def test_rf117_mismatched_composite_gold_rejected(attempt: Path) -> None:
    target = attempt / "configs/entities/chembl/target.yaml"
    target.write_text(
        "pipeline:\n  target_classification:\n    mode: enrich\n"
        '    table_contract: "3.7.0"\n',
        encoding="utf-8",
    )
    (attempt / "configs/composites/target.yaml").write_text(
        'composite:\n  gold_contract_version: "2.0.0"\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Gold 1.7.0"):
        runner._qualification_table_contract("composite", attempt / "configs")


def test_rf005b_bounded_acceptance_does_not_admit_candidate_writers() -> None:
    report = json.loads((_EVIDENCE / "rf005b-qualification.json").read_bytes())
    profiles = json.loads((_EVIDENCE / "rf004c-regression.json").read_bytes())[
        "profiles"
    ]
    for name in ("enzyme", "family", "joint1"):
        receipt = report["rf008"][name]
        assert receipt["qualification_profile_sha256"] == profiles[name]["sha256"]
        assert receipt["reference_cases_accepted"]
        assert not receipt["biological_accuracy_accepted"]
        assert receipt["extension_overlap"] == 0
    candidate = report["writers"]["matrix"]["candidate"]
    assert candidate["profile"] == profiles["joint1"]["sha256"]
    for pipeline in ("chembl_target", "composite_target"):
        assert candidate[pipeline] != "ADMITTED"
    for attempt in report["preflight"].values():
        assert attempt["profile"] == candidate["profile"]
        assert attempt["exit_code"] != 0
        assert attempt["new_target_tables"] == 0
    assert report["decision"] == "NO-GO"
    assert report["production_writes"] == 0


def test_rf005b_full_replays_separate_shadow_from_physical_coverage() -> None:
    report = json.loads((_EVIDENCE / "rf005b-qualification.json").read_bytes())
    baseline = json.loads((_EVIDENCE / "qualification.json").read_bytes())["baseline"]
    for mode in ("shadow", "recovery"):
        left, right = report["full_runs"][mode]
        assert left["gold"]["id"] != right["gold"]["id"]
        assert left["silver"]["id"] != right["silver"]["id"]
        assert left["classification_digest"] == right["classification_digest"]
        for attempt in (left, right):
            assert (
                attempt["gold"]["target_hash"] == baseline["sorted_target_id_lf_sha256"]
            )
            assert attempt["gold"]["current"] == baseline["denominator"]
            assert not attempt["changed_parent"]
            assert not attempt["lost"]
            assert "--limit" not in attempt["command"]
            physical = mode == "recovery"
            assert attempt["classification_stored_in_delta"] is physical
            if physical:
                assert attempt["coverage"] == baseline["effective_subclasses"]
            else:
                assert (
                    attempt["profile"]
                    == report["writers"]["matrix"]["candidate"]["profile"]
                )
                assert attempt["coverage"]["specific"] == 5531
    assert report["composite"]["different"] == {}
    assert report["composite"]["l2c_overlap"] == []
    for scenario in report["rollback"]["exercises"].values():
        assert scenario["state"] == "rolled_back"
        assert scenario["trees_equal"]


def test_composite_cli_systemexit_still_writes_owner_audit(
    attempt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Composite CLI sys.exit must not skip the isolated owner audit."""

    @contextmanager
    def fake_owner(*_args: object, **_kwargs: object) -> Iterator[object]:
        yield object()

    def execute(*, args: list[str], standalone_mode: bool) -> int:
        del args, standalone_mode
        raise SystemExit(0)

    def write_audit(
        root: Path,
        scope: object,
        pins: tuple[str, str],
        exit_code: int,
        kind: str,
        scope_pins: tuple[str, str] | None = None,
        reserve_pins: tuple[str, str] | None = None,
    ) -> None:
        del scope, pins, kind, scope_pins, reserve_pins
        (root / "owner-admission-audit.json").write_text(
            json.dumps({"exit_code": exit_code}) + "\n", encoding="utf-8"
        )

    monkeypatch.setattr(cli, "main", execute)
    monkeypatch.setattr(runner, "_owner_qualification_context", fake_owner)
    monkeypatch.setattr(runner, "_write_owner_qualification_audit", write_audit)
    assert (
        runner._run_subclass_qualification(
            "composite",
            attempt,
            date(2026, 12, 8),
            owner_pins=("a" * 64, "b" * 64),
        )
        == 0
    )
    payload = json.loads(
        (attempt / "owner-admission-audit.json").read_text(encoding="utf-8")
    )
    assert payload["exit_code"] == 0
