"""RF-002 contracts exercised in the locked environment and the isolated wheel pilot."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
pilot = pytest.mark.skipif(
    os.environ.get("BIOETL_RF002_TOOLKIT") != "1",
    reason="requires the RF-002 wheel pilot",
)


def test_locked_imports_do_not_require_or_select_toolkit(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[4]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (root, root / "src")))}
    env.pop("BIOETL_RF002_TOOLKIT", None)
    program = (
        "import json, sys; from memory.fs_confine import canonicalize_memory_path; "
        "from scripts.engineering.common import cli_dispatch, file_merger, platform, repo_paths, report_outputs; "
        "print(json.dumps([canonicalize_memory_path.__module__, "
        "[key for key in sys.modules if key == 'research_devkit' or key.startswith('research_devkit.')]]))"
    )
    completed = subprocess.run(
        [sys.executable, "-B", "-c", program],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    confinement_module, toolkit_imports = json.loads(completed.stdout)
    assert confinement_module == "memory.fs_confine"
    assert toolkit_imports == []


@pilot
def test_installed_identities_and_memory_confinement(tmp_path: Path) -> None:
    from importlib.metadata import distribution

    import research_devkit
    from memory import fs_confine
    from research_devkit import cli_dispatch, confinement, file_merger, platform
    from scripts.engineering import common
    from scripts.engineering.common import cli_dispatch as router
    from scripts.engineering.common import file_merger as merger
    from scripts.engineering.common import platform as host

    assert distribution("toolkit").metadata["Name"] == "toolkit"
    assert (
        Path(research_devkit.__file__)
        .resolve()
        .is_relative_to(Path(sys.prefix).resolve())
    )
    assert common.ProjectContext is research_devkit.ProjectContext
    assert router.CommandSpec is cli_dispatch.CommandSpec
    assert host.PlatformKind is platform.PlatformKind
    assert merger.collect_files is file_merger.collect_files
    assert fs_confine.canonicalize_memory_path is confinement.canonicalize_memory_path
    with pytest.raises(ValueError, match="traversal"):
        fs_confine.canonicalize_memory_path(tmp_path / "sub/../item")
    with pytest.raises(FileNotFoundError):
        fs_confine.canonicalize_memory_path(
            tmp_path / "absent", root=None, must_exist=True
        )


@pilot
def test_consumer_authorizes_only_explicit_external_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.engineering.common import repo_paths, report_outputs

    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(repo_paths, "REPO_ROOT", repo)
    outside = tmp_path / "external.json"
    assert repo_paths.resolve_cli_path("a/../b") == repo / "b"
    assert repo_paths.resolve_output_path(outside) == outside
    with pytest.raises(ValueError):
        repo_paths.resolve_cli_path(outside)
    with pytest.raises(ValueError):
        repo_paths.resolve_output_path("../external.json")
    with pytest.raises(ValueError):
        repo_paths.resolve_output_path(outside, root=repo / "custom")
    markdown = repo / "summary.md"
    report_outputs.write_report_outputs(
        {"count": 1}, json_out=outside, md_out=markdown, markdown="one\n", root=repo
    )
    before = outside.read_bytes(), markdown.read_bytes()
    assert json.loads(before[0]) == {"count": 1}
    with pytest.raises(OSError):
        report_outputs.write_report_outputs(
            {}, json_out=outside, md_out=markdown / "child", markdown="two", root=repo
        )
    assert (outside.read_bytes(), markdown.read_bytes()) == before


@pilot
def test_router_preserves_pythonpath_argv_and_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.engineering.common import cli_dispatch as router
    from scripts.engineering.common import repo_paths

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "inherited"))
    (tmp_path / "child.py").write_text(
        "import json, os, sys\nfrom pathlib import Path\n"
        "Path('seen.json').write_text(json.dumps([sys.argv[1:], os.environ['PYTHONPATH']]))\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )
    commands = {"child": router.python_command("child.py", "prefix")}
    assert (
        router.dispatch_cli(
            ["child", "two words"], base_dir=tmp_path, commands=commands, help_text=""
        )
        == 7
    )
    argv, paths = json.loads((tmp_path / "seen.json").read_text())
    assert argv == ["prefix", "two words"]
    assert paths.split(os.pathsep) == [
        str(repo_paths.resolve_repo_root()),
        str(tmp_path / "inherited"),
    ]


@pilot
def test_merge_delegates_with_explicit_input_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.engineering.common import file_merger, repo_paths

    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("one\n", encoding="utf-8")
    monkeypatch.setattr(repo_paths, "REPO_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    files = file_merger.collect_files(Path("src"), {"py"}, set())
    count, size, by_extension = file_merger.merge_files(
        files, Path("out.md"), Path("src"), "utf-8"
    )
    assert (count, size, by_extension) == (1, 4, {"py": 1})
    assert "Path: a.py" in (tmp_path / "out.md").read_text(encoding="utf-8")
