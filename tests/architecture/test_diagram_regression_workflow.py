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
"""Architecture tests for diagram regression CI workflow wiring."""

from __future__ import annotations

import os
import stat
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.architecture

_STALE_WORKFLOW_NEEDLE = b"validate-mermaid.yml"
_STALE_SCAN_SKIP_DIRS = frozenset(
    {
        "99-archive",
        "archive",
        "reports",
        "site",
        "exports",
        "generated",
        "descriptions",
        "bundles",
        "__pycache__",
    }
)
_MAX_STALE_SCAN_BYTES = 1_048_576
_FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
_CLOUD_PLACEHOLDER_ATTRIBUTES = (
    _FILE_ATTRIBUTE_RECALL_ON_OPEN | _FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)
_STALE_SCAN_SUFFIXES = {".md", ".yml", ".yaml", ".py"}

ROUTER_IMPORT_COMMANDS = (
    "check-quality-gates",
    "check-padding",
    "fix-svg-styles",
    "fix-pagebreaks",
    "render-desc-indexes",
)


@pytest.mark.parametrize("command", ROUTER_IMPORT_COMMANDS)
def test_diagram_router_commands_bootstrap_repository_imports(command: str) -> None:
    root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)

    result = subprocess.run(
        [sys.executable, "-m", "scripts.diagrams", command, "--help"],
        cwd=root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_docs_workflow_includes_quality_gates_step() -> None:
    import yaml

    document = yaml.safe_load(
        Path(".github/workflows/docs.yml").read_text(encoding="utf-8")
    )
    job = document["jobs"]["render-diagrams"]
    assert str(job.get("if", "")).replace(" ", "") == "${{false}}"
    rendered = yaml.dump(job)
    assert "check_diagram_quality_gates.py" in rendered
    assert "diagrams/manifests/quality-gates.txt" in rendered
    assert "diagram-quality-report.json" in rendered
    assert "diagrams-quality-report" in rendered
    assert "diagram-visual-smoke.json" in rendered


def test_docs_workflow_includes_artifact_validation_step() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "check_diagram_artifacts.py" in workflow
    assert "diagrams/manifests/visual-smoke.txt" in workflow


def test_docs_workflow_validates_embedded_mermaid_blocks() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "--include-embedded" in workflow
    assert "'docs/**/*.md'" in workflow


def test_docs_workflow_only_renders_when_renderer_inputs_change() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "render_sources_changed:" in workflow
    assert (
        "needs.detect-diagram-changes.outputs.render_sources_changed == 'true'"
        in workflow
    )


def test_docs_workflow_publishes_step_summary() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "Publish diagram quality summary" in workflow
    assert "GITHUB_STEP_SUMMARY" in workflow


def test_docs_workflow_installs_the_pinned_mermaid_puppeteer_runtime() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    # Puppeteer chrome install may be inline or in the composite action
    composite = Path(".github/actions/setup-mermaid/action.yml")
    sources = workflow + (
        composite.read_text(encoding="utf-8") if composite.exists() else ""
    )
    assert "node node_modules/puppeteer/install.mjs" in sources
    assert "await puppeteer.executablePath()" in sources
    assert "MMDC_REQUIRED_VERSION=${MERMAID_VERSION}" in sources
    assert 'test -x "${PUPPETEER_EXECUTABLE}"' in sources


def test_docs_workflow_runs_doc_integrity_guardrails() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "Run documentation integrity guardrails" in workflow
    assert "python -m scripts.docs check-links" in workflow
    assert "--report-json reports/docs-link-check-report.json" in workflow
    assert "--report-json docs/reports/docs-link-check-report.json" not in workflow


def test_docs_workflow_diagram_drift_uses_pinned_pr_base_and_fails_closed() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")
    drift_block = workflow.split("check-diagram-drift:", maxsplit=1)[1]

    assert "BASE_SHA: ${{ github.event.pull_request.base.sha }}" in drift_block
    assert '[[ "${BASE_REF}" != "main" && "${BASE_REF}" != "develop" ]]' in drift_block
    assert 'git fetch --no-tags --depth=1 origin "${BASE_SHA}"' in drift_block
    assert 'tested_sha="$(git rev-parse --verify HEAD^{commit})"' in drift_block
    assert (
        drift_block.count(
            'git diff --name-only --no-renames "${BASE_SHA}" "${tested_sha}"'
        )
        == 2
    )
    assert "set -euo pipefail" in drift_block
    assert "|| true" not in drift_block
    assert "origin/" not in drift_block
    assert "Deleted diagram still has a tracked sibling SVG" in drift_block
    assert "docs/02-architecture/diagrams/providers/**/*.mmd" in drift_block
    assert "docs/02-architecture/diagrams/sequence/*.mmd" in drift_block
    assert "docs/02-architecture/diagrams/state-machines/*.mmd" in drift_block
    assert "uses: ./.github/actions/setup-mermaid" in drift_block
    # SVG-only drift must not depend on apt/librsvg (runner-images#15501).
    assert (
        'install-librsvg: "false"'
        in drift_block.split("Check for source-vs-rendered drift:", maxsplit=1)[0]
    )
    assert "bash docs/02-architecture/diagrams/tooling/render.sh" in drift_block
    assert "--svg-only" in drift_block
    assert "--puppeteer /tmp/puppeteer-config.json" in drift_block
    assert 'REQUIRE_SVGO: "1"' in drift_block
    assert "git diff --exit-code" in drift_block
    assert 'git ls-files --error-unmatch -- "${expected_svg}"' in drift_block
    assert '[ -f "${source_path}" ]' in drift_block
    assert "npx -y" not in drift_block
    detect_block = workflow.split("check-diagram-drift:", maxsplit=1)[0]
    assert "docs/02-architecture/diagrams/sequence/*.mmd" not in detect_block
    assert "docs/02-architecture/diagrams/state-machines/*.mmd" not in detect_block
    assert "generate_description_indexes.py --check" in workflow
    assert "generate_all_bundles.py --check" in workflow


def test_setup_mermaid_installs_librsvg_via_isolated_ubuntu_sources() -> None:
    """PNG jobs must not rely on the runner's possibly-empty ubuntu.sources."""
    action = Path(".github/actions/setup-mermaid/action.yml").read_text(
        encoding="utf-8"
    )

    assert "actions/runner-images#15501" in action
    assert 'Dir::Etc::sourceparts "-"' in action
    assert "setup-mermaid-ubuntu.sources" in action
    assert "librsvg2-bin" in action
    assert "command -v rsvg-convert" in action
    # Bare runner-apt install is the #15501 failure mode; keep it gone.
    assert (
        "sudo apt-get update -qq && sudo apt-get install -y -qq librsvg2-bin"
        not in action
    )


def test_docs_workflow_diagram_change_filter_covers_regression_tests() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert "'tests/architecture/test_diagram*.py'" in workflow


def test_docs_workflow_render_requires_strict_svgo() -> None:
    workflow = Path(".github/workflows/docs.yml").read_text(encoding="utf-8")

    assert 'REQUIRE_SVGO: "1"' in workflow
    assert "Render diagrams with unified script" in workflow


def _is_cloud_placeholder(st: os.stat_result) -> bool:
    attrs = int(getattr(st, "st_file_attributes", 0) or 0)
    return bool(attrs & _CLOUD_PLACEHOLDER_ATTRIBUTES)


def _iter_stale_workflow_scan_files(root: Path) -> list[Path]:
    """Walk active trees, skipping archive/generated/cloud placeholders."""
    if not root.exists():
        return []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _STALE_SCAN_SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix not in _STALE_SCAN_SUFFIXES:
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode) or _is_cloud_placeholder(st):
                continue
            if st.st_size > _MAX_STALE_SCAN_BYTES:
                continue
            found.append(path)
    return found


def test_vendored_mermaid_workflow_renamed_and_references_are_current() -> None:
    old_workflow = Path(".github/workflows/validate-mermaid.yml")
    new_workflow = Path(".github/workflows/validate-vendored-mermaid-assets.yml")

    assert not old_workflow.exists()
    assert new_workflow.exists()
    workflow_text = new_workflow.read_text(encoding="utf-8")
    assert "docs/assets/javascripts/mermaid-init.js" in workflow_text
    assert "docs/assets/stylesheets/mermaid-responsive.css" in workflow_text
    assert "exit 1" in workflow_text
    assert "vendor-mermaid" not in workflow_text

    active_paths = [
        Path(".github/workflows"),
        Path("docs/00-project/governance"),
        Path("docs/02-architecture/diagrams"),
        Path("docs/04-reference"),
        Path("scripts/diagrams"),
    ]
    stale_hits: list[str] = []
    for root in active_paths:
        for path in _iter_stale_workflow_scan_files(root):
            try:
                payload = path.read_bytes()
            except OSError:
                continue
            if _STALE_WORKFLOW_NEEDLE in payload:
                stale_hits.append(path.as_posix())

    assert stale_hits == []


def test_mkdocs_mermaid_extra_assets_exist() -> None:
    mkdocs = Path("mkdocs.yml").read_text(encoding="utf-8")
    assert "assets/javascripts/mermaid-init.js" in mkdocs
    assert "assets/stylesheets/mermaid-responsive.css" in mkdocs
    assert Path("docs/assets/javascripts/mermaid-init.js").is_file()
    assert Path("docs/assets/stylesheets/mermaid-responsive.css").is_file()
    workflow = Path(".github/workflows/validate-vendored-mermaid-assets.yml").read_text(
        encoding="utf-8"
    )
    assert "docs/assets/javascripts/mermaid-init.js" in workflow
    assert "exit 1" in workflow


def test_windows_render_wrapper_delegates_to_canonical_renderer() -> None:
    wrapper = Path("scripts/diagrams/render.ps1")

    assert wrapper.exists()
    content = wrapper.read_text(encoding="utf-8")
    assert "docs\\02-architecture\\diagrams\\tooling\\render.sh" in content
    assert "GIT_BASH" in content
    assert "@RenderArgs" in content
