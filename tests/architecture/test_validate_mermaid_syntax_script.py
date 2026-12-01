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
"""Architecture tests for Mermaid syntax validator script options."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.architecture


def _script_text() -> str:
    script_path = Path("scripts/diagrams/validate_mermaid_syntax.sh")
    assert script_path.exists(), (
        "scripts/diagrams/validate_mermaid_syntax.sh must exist"
    )
    return script_path.read_text(encoding="utf-8")


def test_validator_supports_scope_option() -> None:
    script = _script_text()

    assert "--scope MODE" in script
    assert 'SCOPE="all"' in script
    assert "--scope)" in script
    assert "Unsupported scope: $SCOPE" in script


def test_validator_has_canonical_scope_root() -> None:
    script = _script_text()

    assert "CANONICAL_ROOT=" in script
    assert "canonical)" in script
    assert 'DOCS_ROOT="$CANONICAL_ROOT"' in script


def test_validator_retries_with_docker_fallback_when_chrome_is_missing() -> None:
    script = _script_text()

    assert "MMDC_FORCE_DOCKER=1" in script
    assert "Chrome runtime unavailable" in script


def test_validator_supports_embedded_mermaid_options() -> None:
    script = _script_text()

    assert "--include-embedded" in script
    assert "--embedded-only" in script
    assert "INCLUDE_EMBEDDED=1" in script
    assert "INCLUDE_SOURCES=0" in script
    assert "embedded-mermaid.tsv" in script


def test_parallel_validation_keeps_diagrams_with_the_same_basename_separate(
    tmp_path: Path,
) -> None:
    bash = shutil.which("bash")
    if os.name == "nt":
        git = shutil.which("git")
        bash_path = Path(git).parents[1] / "bin/bash.exe" if git else None
        bash = str(bash_path) if bash_path and bash_path.is_file() else None
    if not bash:
        pytest.skip("Bash is unavailable")

    docs = tmp_path / "docs"
    for name, command in [("valid", "A --> B"), ("invalid", "invalid-source")]:
        source = docs / name / "same.mmd"
        source.parent.mkdir(parents=True)
        source.write_text(f"flowchart LR\n{command}\n", encoding="utf-8")
    renderer = tmp_path / "renderer.sh"
    renderer.write_text(
        "#!/usr/bin/env bash\n"
        "sleep 0.1\n"
        'if grep -q invalid-source "$2"; then echo invalid-diagram >&2; exit 1; fi\n',
        encoding="utf-8",
    )
    renderer.chmod(0o755)
    script = Path("scripts/diagrams/validate_mermaid_syntax.sh").resolve()
    for jobs in ["1", "2"]:
        result = subprocess.run(
            [
                bash,
                script.as_posix(),
                "--docs-root",
                docs.as_posix(),
                "--jobs",
                jobs,
            ],
            env={**os.environ, "MMDC_BIN": renderer.as_posix()},
            capture_output=True,
            check=False,
            text=True,
            timeout=30,
        )
        assert result.returncode == 1, result.stderr
        assert result.stdout.count("Validating ") == 2
        assert "ERROR: Mermaid validation failed for " in result.stderr
        assert "/invalid/same.mmd" in result.stderr
        assert "Validation failed: 1 of 2 diagram(s) failed." in result.stderr


def test_validator_extracts_diagram_from_composite_mmd_sources() -> None:
    script = _script_text()

    assert "is_diagram_start" in script
    assert "diagram_started=1" in script
    assert "explanatory Markdown after a closing fence" in script
    assert "/^[[:space:]]*```[[:space:]]*$/ { exit }" in script


def test_mermaid_theme_uses_supported_class_renderer() -> None:
    config = Path("docs/02-architecture/diagrams/theme/mermaid-config.json").read_text(
        encoding="utf-8"
    )

    assert '"class": {' in config
    assert '"defaultRenderer": "dagre-wrapper"' in config
