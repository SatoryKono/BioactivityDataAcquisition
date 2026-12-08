# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
from __future__ import annotations

from pathlib import Path
import json
from types import SimpleNamespace

import pytest

from scripts.engineering.qa.report_module_coverage_inventory import (
    _SourceModuleSnapshot,
    _confined_existing_path,
    _load_inventory_mapping,
    _parse_coverage_xml,
    _module_is_declaration_only,
    _payload_for_check,
    _read_source_module_snapshots,
    _read_stable_source_module_snapshots,
    _refresh_existing_inventory_source_tree,
    _refresh_nonregressing_inventory_from_coverage,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("gate_exit", [1, 2])
def test_failed_regression_gate_preserves_published_inventory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gate_exit: int
) -> None:
    from scripts.engineering.qa import report_module_coverage_inventory as reporter

    published = tmp_path / "inventory.json"
    published.write_bytes(b'{"accepted":true}\n')
    before = published.read_bytes()
    monkeypatch.setattr(
        reporter,
        "_payload_for_check",
        lambda _: {"summary": {"source_module_count": 1}},
    )
    monkeypatch.setattr(reporter, "_load_module_coverage_gates", lambda *_: {})
    monkeypatch.setattr(
        reporter, "evaluate_module_coverage_gates", lambda *_, **__: ["regression"]
    )
    monkeypatch.setattr(reporter, "_report_gate_violations", lambda *_, **__: gate_exit)
    code = reporter.main(
        [
            "--repo-root",
            str(tmp_path),
            "--json-out",
            str(published),
            "--baseline-json",
            str(published),
            "--coverage-xml",
            str(tmp_path / "coverage.xml"),
            "--allow-missing-coverage-xml",
            "--enforce-module-thresholds",
            "block-regression",
        ]
    )
    assert code == gate_exit
    assert published.read_bytes() == before
    assert json.loads(published.read_bytes()) == {"accepted": True}


def test_confined_existing_path_returns_first_confined_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    existing = tmp_path / "inventory.json"
    existing.write_text("{}", encoding="utf-8")
    calls: list[Path] = []

    def _fake_confine(candidate: Path, *, repo_root: Path) -> Path:
        calls.append(candidate)
        if len(calls) > 1:
            pytest.fail("existing paths should not be confined twice")
        assert repo_root == tmp_path
        return existing

    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._confine_inventory_path",
        _fake_confine,
    )

    assert (
        _confined_existing_path(
            Path("reports/quality/inventory.json"), repo_root=tmp_path
        )
        == existing
    )
    assert calls == [Path("reports/quality/inventory.json")]


def test_load_inventory_mapping_reads_confined_path_without_reconfining(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    existing = tmp_path / "inventory.json"
    existing.write_text('{"ok": true}\n', encoding="utf-8")
    seen: list[Path] = []

    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._read_text",
        lambda path: seen.append(path) or existing.read_text(encoding="utf-8"),
    )

    assert _load_inventory_mapping(existing) == {"ok": True}
    assert seen == [existing]


def test_read_source_module_snapshots_skips_vanished_path(
    tmp_path: Path,
) -> None:
    present = tmp_path / "present.py"
    vanished = tmp_path / "vanished.py"
    present.write_text("x = 1\n", encoding="utf-8")
    vanished.write_text("y = 2\n", encoding="utf-8")
    vanished.unlink()

    snapshots, digest = _read_source_module_snapshots(
        [present, vanished],
        tmp_path,
    )

    assert digest
    assert [snapshot.repo_path for snapshot in snapshots] == ["present.py"]


def test_read_stable_source_module_snapshots_retries_until_digest_stabilizes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    present = tmp_path / "present.py"
    present.write_text("x = 1\n", encoding="utf-8")

    calls = iter(
        [
            ([SimpleNamespace(repo_path="present.py")], "digest-a"),
            ([SimpleNamespace(repo_path="present.py")], "digest-b"),
            ([SimpleNamespace(repo_path="present.py")], "digest-b"),
        ]
    )

    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._iter_source_modules",
        lambda repo_root: [present],
    )
    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._read_source_module_snapshots",
        lambda source_paths, repo_root: next(calls),
    )

    snapshots, digest = _read_stable_source_module_snapshots(tmp_path, max_attempts=3)

    assert [snapshot.repo_path for snapshot in snapshots] == ["present.py"]
    assert digest == "digest-b"


def test_refresh_existing_inventory_reuses_stable_snapshot_digest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "src" / "bioetl" / "present.py"
    source_path.parent.mkdir(parents=True)
    source_path.write_text("x = 1\n", encoding="utf-8")
    snapshot = _SourceModuleSnapshot(
        path=source_path,
        repo_path="src/bioetl/present.py",
        source_lines=1,
        declaration_only=False,
    )

    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._read_stable_source_module_snapshots",
        lambda repo_root: ([snapshot], "stable-digest"),
    )
    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._build_hotspot_family_coverage",
        lambda rows, *, repo_root: {},
    )
    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory.compute_source_tree_sha256",
        lambda *, repo_root: pytest.fail(
            "source hash should come from stable snapshot read"
        ),
    )

    refreshed = _refresh_existing_inventory_source_tree(
        {
            "modules": [
                {
                    "module": "bioetl.present",
                    "path": "src/bioetl/present.py",
                    "source_lines": 999,
                    "coverage_status": "fully_covered",
                    "coverage_percent": 100.0,
                    "executable_lines": 1,
                    "covered_lines": 1,
                    "missing_lines": 0,
                }
            ],
            "summary": {"source_tree_sha256": "stale-summary-digest"},
            "source_tree_sha256": "old-digest",
        },
        repo_root=tmp_path,
    )

    assert refreshed["source_tree_sha256"] == "stable-digest"
    assert refreshed["modules"][0]["source_lines"] == 999
    assert refreshed["rows"] == refreshed["modules"]
    assert refreshed["summary"]["source_module_count"] == 1
    assert refreshed["summary"]["status_counts"]["fully_covered"] == 1
    assert refreshed["summary"]["unmeasured_module_count"] == 0
    assert refreshed["summary"]["uncovered_module_count"] == 0


def test_refresh_existing_inventory_prunes_removed_source_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._read_stable_source_module_snapshots",
        lambda repo_root: ([], "stable-digest"),
    )
    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._build_hotspot_family_coverage",
        lambda rows, *, repo_root: {},
    )

    refreshed = _refresh_existing_inventory_source_tree(
        {
            "modules": [
                {
                    "path": "src/bioetl/removed.py",
                    "coverage_status": "fully_covered",
                }
            ],
            "summary": {},
        },
        repo_root=tmp_path,
    )

    assert refreshed["modules"] == []
    assert refreshed["rows"] == []
    assert refreshed["summary"]["source_module_count"] == 0


def test_source_only_check_rejects_inventory_missing_a_new_module(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.engineering.qa import report_module_coverage_inventory as reporter

    source = tmp_path / "src" / "bioetl"
    source.mkdir(parents=True)
    (source / "present.py").write_text("value = 1\n", encoding="utf-8")
    measured_row = {
        "path": "src/bioetl/present.py",
        "coverage_status": "fully_covered",
        "coverage_percent": 100.0,
    }
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"modules": [measured_row]}), encoding="utf-8")
    monkeypatch.setattr(reporter, "_build_hotspot_family_coverage", lambda *_, **__: {})
    args = [
        "--repo-root",
        str(tmp_path),
        "--json-out",
        str(inventory),
        "--coverage-xml",
        str(tmp_path / "missing.xml"),
        "--allow-missing-coverage-xml",
    ]

    assert reporter.main(args) == 0
    assert reporter.main([*args, "--check"]) == 0
    (source / "new_module.py").write_text("new_value = 2\n", encoding="utf-8")

    assert reporter.main(args) == 0
    rebound = inventory.read_bytes()
    assert json.loads(rebound)["modules"] == [measured_row]
    assert reporter.main([*args, "--check"]) == 1
    assert "src/bioetl/new_module.py" in capsys.readouterr().out
    assert inventory.read_bytes() == rebound


def test_refresh_nonregressing_inventory_preserves_lower_accepted_measurements(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory._build_hotspot_family_coverage",
        lambda rows, *, repo_root: {},
    )
    measured = {
        "module": "bioetl.measured",
        "path": "src/bioetl/measured.py",
        "coverage_status": "partially_covered",
        "coverage_percent": 90.0,
        "executable_lines": 10,
        "covered_lines": 9,
        "missing_lines": 1,
    }
    current = {
        "coverage_xml_path": "reports/coverage/accepted.xml",
        "coverage_xml_sha256": "accepted-sha",
        "measurement_mode": "coverage_xml",
        "modules": [
            measured,
            {
                "module": "bioetl.new",
                "path": "src/bioetl/new.py",
                "coverage_status": "unmeasured",
                "coverage_percent": None,
                "executable_lines": None,
                "covered_lines": None,
                "missing_lines": None,
            },
            {
                "module": "bioetl.improved",
                "path": "src/bioetl/improved.py",
                "coverage_status": "partially_covered",
                "coverage_percent": 80.0,
                "executable_lines": 10,
                "covered_lines": 8,
                "missing_lines": 2,
            },
        ],
        "summary": {},
    }
    candidate = {
        "coverage_xml_path": "reports/coverage/coverage.xml",
        "coverage_xml_sha256": "additive-sha",
        "source_tree_sha256": "current-tree",
        "modules": [
            {**measured, "coverage_percent": 80.0, "covered_lines": 8},
            {
                "module": "bioetl.new",
                "path": "src/bioetl/new.py",
                "coverage_status": "fully_covered",
                "coverage_percent": 100.0,
                "executable_lines": 2,
                "covered_lines": 2,
                "missing_lines": 0,
            },
            {
                "module": "bioetl.improved",
                "path": "src/bioetl/improved.py",
                "coverage_status": "partially_covered",
                "coverage_percent": 90.0,
                "executable_lines": 10,
                "covered_lines": 9,
                "missing_lines": 1,
            },
        ],
    }

    refreshed = _refresh_nonregressing_inventory_from_coverage(
        current, candidate, repo_root=tmp_path
    )

    assert refreshed["modules"][0] == measured
    assert refreshed["modules"][1]["coverage_percent"] == 100.0
    assert refreshed["modules"][2]["coverage_percent"] == 90.0
    assert refreshed["coverage_xml_sha256"] == "accepted-sha"
    assert refreshed["additive_coverage_xml_sha256"] == "additive-sha"
    assert refreshed["additive_measured_module_count"] == 2
    assert refreshed["source_tree_sha256"] == "current-tree"
    assert refreshed["summary"]["unmeasured_module_count"] == 0


def test_module_is_declaration_only_treats_private_attrs_surface_as_non_runtime() -> (
    None
):
    source = (
        '"""Typed attrs."""\n'
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from x import Y\n"
        "class _Attrs:\n"
        "    __slots__ = ('a',)\n"
        "    a: int\n"
        "__all__ = ['_Attrs']\n"
    )

    assert _module_is_declaration_only(source) is True


def test_module_is_declaration_only_rejects_runtime_behavior() -> None:
    source = "def build() -> int:\n    return 1\n"

    assert _module_is_declaration_only(source) is False


def test_coverage_xml_prefers_bioetl_source_for_ambiguous_root_module(
    tmp_path: Path,
) -> None:
    scripts_init = tmp_path / "scripts" / "__init__.py"
    bioetl_init = tmp_path / "src" / "bioetl" / "__init__.py"
    coverage_xml = tmp_path / "reports" / "coverage" / "coverage.xml"
    scripts_init.parent.mkdir(parents=True)
    bioetl_init.parent.mkdir(parents=True)
    coverage_xml.parent.mkdir(parents=True)
    scripts_init.write_text("# package\n", encoding="utf-8")
    bioetl_init.write_text(
        '"""BioETL."""\n\n__version__ = "1.0"\n',
        encoding="utf-8",
    )
    coverage_xml.write_text(
        """<?xml version="1.0" ?>
<coverage>
  <sources>
    <source>scripts</source>
    <source>src/bioetl</source>
  </sources>
  <packages>
    <package name=".">
      <classes>
        <class name="__init__.py" filename="__init__.py">
          <lines><line number="3" hits="1"/></lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
""",
        encoding="utf-8",
    )

    coverage_by_path = _parse_coverage_xml(coverage_xml, repo_root=tmp_path)

    assert coverage_by_path == {
        "src/bioetl/__init__.py": {
            "executable_lines": 1,
            "covered_lines": 1,
            "missing_lines": 0,
        }
    }


def test_refresh_from_coverage_xml_preserves_baseline_snapshot_date(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    baseline = tmp_path / "module-coverage-inventory.json"
    baseline.write_text('{"snapshot_date": "2026-09-09"}\n', encoding="utf-8")
    captured: dict[str, str | None] = {}

    def _fake_build(*, repo_root: Path, coverage_xml: Path, snapshot_date: str | None):
        captured["snapshot_date"] = snapshot_date
        return {"snapshot_date": snapshot_date}

    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory.build_module_coverage_inventory",
        _fake_build,
    )
    payload = _payload_for_check(
        SimpleNamespace(
            json_out=tmp_path / "module-coverage-inventory.candidate.json",
            refresh_nonregressing_from_coverage_xml=False,
            refresh_from_coverage_xml=True,
            snapshot_date=None,
            check=False,
            baseline_json=baseline,
            repo_root=tmp_path,
            coverage_xml=tmp_path / "coverage.xml",
        )
    )

    assert captured["snapshot_date"] == "2026-09-09"
    assert payload["snapshot_date"] == "2026-09-09"


def test_check_mode_uses_json_out_snapshot_date_not_baseline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    baseline = tmp_path / "module-coverage-inventory.baseline.json"
    committed = tmp_path / "module-coverage-inventory.json"
    baseline.write_text('{"snapshot_date": "2026-09-09"}\n', encoding="utf-8")
    committed.write_text('{"snapshot_date": "2026-09-10"}\n', encoding="utf-8")
    captured: dict[str, str | None] = {}

    def _fake_build(*, repo_root: Path, coverage_xml: Path, snapshot_date: str | None):
        captured["snapshot_date"] = snapshot_date
        return {"snapshot_date": snapshot_date}

    monkeypatch.setattr(
        "scripts.engineering.qa.report_module_coverage_inventory.build_module_coverage_inventory",
        _fake_build,
    )
    payload = _payload_for_check(
        SimpleNamespace(
            json_out=committed,
            refresh_nonregressing_from_coverage_xml=False,
            refresh_from_coverage_xml=True,
            snapshot_date=None,
            check=True,
            baseline_json=baseline,
            repo_root=tmp_path,
            coverage_xml=tmp_path / "coverage.xml",
        )
    )

    assert captured["snapshot_date"] == "2026-09-10"
    assert payload["snapshot_date"] == "2026-09-10"
