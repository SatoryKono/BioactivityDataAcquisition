# pyright: reportArgumentType=false
"""Residual OSV exception #9853: mermaid/Grafana/PYSEC, Scorecard #1294 stays open."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from bioetl.application.runtime_clock import current_utc_time

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "docs" / "00-project" / "governance" / "05-github-policy.md"
SECURITY_MD = ROOT / ".github" / "SECURITY.md"
SECURITY_WORKFLOW = ROOT / ".github" / "workflows" / "security.yml"
SCORECARD_WORKFLOW = ROOT / ".github" / "workflows" / "scorecard.yml"
MERMAID_PKG = ROOT / ".github" / "actions" / "setup-mermaid" / "package.json"
MERMAID_LOCK = ROOT / ".github" / "actions" / "setup-mermaid" / "package-lock.json"
MERMAID_ACTION = ROOT / ".github" / "actions" / "setup-mermaid" / "action.yml"
EXTRACT_ZIP = ROOT / ".github" / "actions" / "setup-mermaid" / "vendor" / "extract-zip"
SCENES_PKG = ROOT / "grafana" / "plugins" / "bioetl-scenes-app" / "package.json"
SCENES_LOCK = ROOT / "grafana" / "plugins" / "bioetl-scenes-app" / "package-lock.json"
SELECTOR_PKG = (
    ROOT / "grafana" / "plugins" / "bioetl-selectorshell-panel" / "package.json"
)
SELECTOR_LOCK = (
    ROOT / "grafana" / "plugins" / "bioetl-selectorshell-panel" / "package-lock.json"
)
EXPIRY = "2027-01-05"


def _json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return cast(dict[str, Any], payload)


def _lock_packages(path: Path) -> dict[str, Any]:
    packages = _json(path).get("packages")
    assert isinstance(packages, dict)
    return cast(dict[str, Any], packages)


def test_osv_scanner_toml_must_not_exist() -> None:
    """Scorecard Vulnerabilities #1294 must not be greened via osv-scanner.toml."""
    assert not (ROOT / "osv-scanner.toml").exists()
    assert not (ROOT / ".osv-scanner.toml").exists()
    assert not (ROOT / "osv-scanner.yml").exists()


def test_scorecard_workflow_does_not_ignore_vulnerabilities_check() -> None:
    text = SCORECARD_WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    analysis = workflow["jobs"]["analysis"]
    scorecard_step = next(
        step
        for step in analysis["steps"]
        if str(step.get("uses", "")).startswith("ossf/scorecard-action@")
    )
    with_block = scorecard_step.get("with") or {}
    assert with_block.get("publish_results") is True
    assert "ignored_checks" not in with_block
    assert "checks" not in with_block
    lowered = text.lower()
    assert "ignored_checks" not in lowered
    assert "disable-vulnerabilities" not in lowered


def test_policy_documents_residual_osv_exception() -> None:
    text = POLICY.read_text(encoding="utf-8")
    assert "### 2.3.2 Residual OSV after RF-009 (#9853)" in text
    assert "Vulnerabilities" in text
    assert "#1294" in text
    assert "false green" in text
    assert EXPIRY in text
    assert "osv-scanner.toml" in text
    assert "PYSEC-2026-3721" in text
    assert "extract-zip" in text
    assert "grafana/plugins" in text
    assert "ADR-010" in text
    assert "#9859" in text
    assert "#13605" in text
    assert "#14441" in text
    assert "golden diagrams" in text
    assert "host acceptance have not yet been qualified" in text
    # Picomatch is remediated by local backport (#13180/#13181), not an OSV-gate
    # allowlist (AGENTS.md forbids growing exemptions).
    assert "4.0.8-bioetl.17" in text
    assert "picomatch-backport" in text
    assert "allowlists **only this GHSA id**" not in text


def test_residual_osv_exception_has_not_expired() -> None:
    """Keep the residual OSV exception pinned to the documented #9859 expiry."""
    deadline = date.fromisoformat(EXPIRY)
    assert deadline == date(2027, 1, 5)
    assert EXPIRY == "2027-01-05"
    assert current_utc_time().date() <= deadline, (
        f"residual OSV exception expired on {EXPIRY}; upgrade mermaid/Grafana "
        "or renew the exception with a new dated issue"
    )


def test_security_md_and_pip_audit_ignore_are_timeboxed() -> None:
    security_md = SECURITY_MD.read_text(encoding="utf-8")
    workflow = SECURITY_WORKFLOW.read_text(encoding="utf-8")
    pip_block = next(
        block
        for block in (ROOT / "uv.lock").read_text(encoding="utf-8").split("[[package]]")
        if 'name = "pip"' in block
    )
    assert "PYSEC-2026-3721" in security_md
    assert EXPIRY in security_md
    assert "#1294" in security_md
    assert "osv-scanner.toml" in security_md
    assert "26.2.1" in security_md
    assert "--ignore-vuln CVE-2026-3219" not in workflow
    assert "--ignore-vuln PYSEC-2026-3721" not in workflow
    assert EXPIRY in workflow
    assert "#9853" in workflow
    assert 'version = "26.2.1"' in pip_block


def test_mermaid_lockfile_keeps_patched_overrides() -> None:
    pkg = _json(MERMAID_PKG)
    overrides = pkg["overrides"]
    assert overrides["svgo"] == "3.3.5"
    assert overrides["tar-fs"] == "2.1.5"
    assert overrides["ws"] == "8.23.1"
    assert overrides["js-yaml"] == "4.3.2"
    assert overrides["extract-zip"] == "$extract-zip"

    packages = _lock_packages(MERMAID_LOCK)
    extract = packages["vendor/extract-zip"]
    assert extract["version"] == "2.0.2"
    assert packages["node_modules/svgo"]["version"] == "3.3.5"
    # GHSA-42h4-gpjh-8xhf has no patched domutils 3.x release.
    pins = {"css-what": "8.1.0", "css-select": "7.0.0", "domutils": "4.1.0"}
    for dependency, version in pins.items():
        assert overrides[dependency] == version
        assert {
            package["version"]
            for path, package in packages.items()
            if path.endswith(f"node_modules/{dependency}")
        } == {version}
    assert packages["node_modules/tar-fs"]["version"] == "2.1.5"
    assert packages["node_modules/ws"]["version"] == "8.23.1"
    assert packages["node_modules/js-yaml"]["version"] == "4.3.2"


def test_vendored_extract_zip_validates_symlink_targets() -> None:
    index = (EXTRACT_ZIP / "index.js").read_text(encoding="utf-8")
    action = MERMAID_ACTION.read_text(encoding="utf-8")
    assert "CVE-2026-56876" in index
    assert "assertPathInsideRoot" in index
    assert "symlink" in index
    assert 'cp -R "${ACTION_DIR}/vendor/." "${TOOL_DIR}/vendor/"' in action


@pytest.mark.parametrize("lock_path", [SCENES_LOCK, SELECTOR_LOCK])
def test_grafana_locks_cover_nested_matchers_and_user_agent_parser(
    lock_path: Path,
) -> None:
    """Check nested copies as well as the root chosen by npm deduplication."""
    packages = _json(lock_path)["packages"]
    assert packages["node_modules/minimatch"]["version"] == "11.0.25"
    for name, expected in (("minimatch", "11.0.25"), ("ua-parser-js", "1.0.42")):
        versions = {
            record["version"]
            for path, record in packages.items()
            if path.endswith(f"node_modules/{name}")
            and (name != "minimatch" or not record["version"].startswith("3."))
        }
        assert versions == {expected}


def test_private_matcher_adapter_uses_fixed_upstream() -> None:
    """The build-tool alias is outside the two plugin lockfiles."""
    adapter = _json(
        ROOT / "grafana/tooling/router-v7-bridge/minimatch-legacy-compat/package.json"
    )
    assert adapter["dependencies"]["minimatch-fixed"] == "npm:minimatch@11.0.25"


def test_grafana_plugins_do_not_force_router_or_uuid_majors() -> None:
    """Only the explicit scenes bridge candidate may override the router seam."""
    audited_overrides = {
        "glob@>=9.0.0 <=14.0.5": "14.0.6",
        "cross-spawn@^7": "7.1.2",
        "minimatch@>=7.0.0 <11.0.25": "11.0.25",
        "ua-parser-js@1.0.41": "1.0.42",
        "test-exclude": {"minimatch": "11.0.25"},
        "postcss-selector-parser": "7.1.8",
        "parse5": "8.1.1",  # GHSA-wp8c-jm64-5g84
    }
    selector_pkg = _json(SELECTOR_PKG)
    assert selector_pkg["overrides"] == {
        **audited_overrides,
        "i18next-pseudo": {"i18next": "26.7.2"},
        "react-router-dom-v5-compat": "$react-router-dom-v5-compat",
        "braces": "$braces",
        "picomatch": "$picomatch",
        "@istanbuljs/load-nyc-config": {"js-yaml": "4.3.2"},
        "ws": "8.23.1",
        "websocket-driver": "0.8.3",
    }
    scenes_pkg = _json(SCENES_PKG)
    bridge_ref = (
        "file:../../tooling/router-v7-bridge/bioetl-grafana-router-v7-bridge-0.3.0.tgz"
    )
    assert scenes_pkg["dependencies"]["react-router-dom-v5-compat"] == bridge_ref
    assert selector_pkg["dependencies"]["react-router-dom-v5-compat"] == bridge_ref
    # PR #13385 overrides i18next-pseudo's vulnerable dependency for CVE-2026-63402.
    assert scenes_pkg["overrides"] == {
        **audited_overrides,
        "@grafana/scenes": {"react-router-dom": "7.18.8"},
        "i18next-pseudo": {"i18next": "26.3.4"},
        "braces": "$braces",
        "picomatch": "$picomatch",
        "react-router-dom-v5-compat": "$react-router-dom-v5-compat",
        "@istanbuljs/load-nyc-config": {"js-yaml": "4.3.2"},
        "ws": "8.23.1",
        "websocket-driver": "0.8.3",
    }
    # This candidate has a real adapter for Grafana's legacy history contract;
    # a lockfile major alone is never host/runtime qualification evidence.
    bridge_root = ROOT / "grafana" / "tooling" / "router-v7-bridge"
    bridge = _json(bridge_root / "package.json")
    assert bridge["name"] == "@bioetl/grafana-router-v7-bridge"
    assert bridge["version"] == "0.3.0"
    assert bridge["dependencies"]["react-router-v7"] == "npm:react-router@7.18.7"
    assert bridge["dependencies"]["react-router-dom-v5"] == "npm:react-router-dom@5.3.4"
    assert (bridge_root / "bioetl-grafana-router-v7-bridge-0.3.0.tgz").is_file()
    scenes = _lock_packages(SCENES_LOCK)
    assert (
        scenes["node_modules/i18next-pseudo/node_modules/i18next"]["version"]
        == "26.3.4"
    )
    locked_bridge = scenes["node_modules/react-router-dom-v5-compat"]
    assert locked_bridge["name"] == bridge["name"]
    assert locked_bridge["version"] == bridge["version"]
    assert locked_bridge["resolved"] == bridge_ref
    assert scenes["node_modules/react-router"]["version"] == "7.18.8"
    assert scenes["node_modules/react-router-dom"]["version"] == "7.18.8"
    assert scenes["node_modules/react-router-v7"]["version"] == "7.18.7"
    # uuid comes from the declared Grafana dependency graph, without a forced
    # override or an invented security closeout.
    assert "uuid" not in scenes_pkg["overrides"]
    assert scenes["node_modules/uuid"]["version"] == "11.1.1"
    selector = _lock_packages(SELECTOR_LOCK)
    assert selector["node_modules/i18next"]["version"] == "26.7.2"
    assert "node_modules/i18next-pseudo/node_modules/i18next" not in selector
    # NYC consumes only YAML's load API. Its compatibility/security fixtures
    # run in each installed plugin graph; the removed formatter must stay absent.
    for package, locked in ((scenes_pkg, scenes), (selector_pkg, selector)):
        assert {
            entry["version"]
            for path, entry in locked.items()
            if path.endswith("node_modules/parse5")
        } == {audited_overrides["parse5"]}
        assert "nyc-yaml-compat.test.cjs" in package["scripts"]["test:ci"]
        assert locked["node_modules/js-yaml"]["version"] == "4.3.2"
        assert locked["node_modules/cross-spawn"]["version"] == "7.1.2"
        assert (
            locked["node_modules/test-exclude/node_modules/glob"]["version"] == "14.0.6"
        )
        assert locked["node_modules/ws"]["version"] == "8.23.1"
        assert locked["node_modules/websocket-driver"]["version"] == "0.8.3"
        assert not any(key.endswith("/sprintf-js") for key in locked)
        assert not any(
            key.endswith("/js-yaml") and row["version"].startswith("3.")
            for key, row in locked.items()
        )
    selector_bridge = selector["node_modules/react-router-dom-v5-compat"]
    assert selector_bridge["name"] == bridge["name"]
    assert selector_bridge["version"] == bridge["version"]
    assert selector_bridge["resolved"] == bridge_ref
    assert selector["node_modules/react-router"]["version"] == "5.3.4"
    assert selector["node_modules/react-router-dom"]["version"] == "5.3.4"
    assert selector["node_modules/react-router-v7"]["version"] == "7.18.7"


@pytest.mark.parametrize("lock_path", [SCENES_LOCK, SELECTOR_LOCK])
def test_grafana_locks_remove_vulnerable_legacy_yaml_chain(lock_path: Path) -> None:
    """Keep the audited YAML replacement and patched parser/source-map versions."""
    packages = _lock_packages(lock_path)
    expected = {
        "js-yaml": "4.3.2",
        "argparse": "2.0.1",
        "postcss-selector-parser": "7.1.8",
        "source-map-js": "1.2.2",
    }
    for name, version in expected.items():
        entries = [
            package
            for path, package in packages.items()
            if path.endswith(f"node_modules/{name}")
        ]
        assert entries, f"Missing audited dependency: {name}"
        assert all(package["version"] == version for package in entries), name
    assert not any(path.endswith("node_modules/sprintf-js") for path in packages)
