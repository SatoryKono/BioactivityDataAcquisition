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
"""Tests for the deterministic Grafana Scenes parity ledger generator."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.engineering.qa import report_dashboard_scenes_parity as subject
from scripts.engineering.qa.report_dashboard_scenes_parity import _sha256

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[4]
_TRACKED_JSON = (
    _REPO_ROOT / "grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.json"
)
_TRACKED_MD = (
    _REPO_ROOT / "grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.md"
)
# Gitignored under reports/observability — stays inside REPO_ROOT for S8707.
_TEST_JSON = "reports/observability/_pytest_scenes-parity-ledger.json"
_TEST_MD = "reports/observability/_pytest_scenes-parity-ledger.md"


def test_sha256_normalizes_json_line_endings(tmp_path: Path) -> None:
    lf_path = tmp_path / "lf.json"
    crlf_path = tmp_path / "crlf.json"
    lf_path.write_bytes(b'{\n  "status": "ok"\n}\n')
    crlf_path.write_bytes(b'{\r\n  "status": "ok"\r\n}\r\n')

    assert _sha256(lf_path) == _sha256(crlf_path)


def test_check_passes_for_fresh_reports_and_tracked_copies() -> None:
    assert (
        subject.main(
            [
                f"--json-out={_TEST_JSON}",
                f"--md-out={_TEST_MD}",
            ]
        )
        == 0
    )
    assert (
        subject.main(
            [
                "--check",
                f"--json-out={_TEST_JSON}",
                f"--md-out={_TEST_MD}",
            ]
        )
        == 0
    )
    assert (
        subject.main(
            [
                "--check",
                f"--json-out={_TRACKED_JSON}",
                f"--md-out={_TRACKED_MD}",
            ]
        )
        == 0
    )
    payload = json.loads((_REPO_ROOT / _TEST_JSON).read_text(encoding="utf-8"))
    assert payload["summary"]["parity_status"] == "pass"


def test_check_fails_on_tracked_ledger_hash_drift() -> None:
    assert (
        subject.main(
            [
                f"--json-out={_TEST_JSON}",
                f"--md-out={_TEST_MD}",
            ]
        )
        == 0
    )
    json_path = _REPO_ROOT / _TEST_JSON
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    # Distinct tracked-ledger drift: mutate one dashboard digest only.
    first_uid = next(iter(payload["dashboard_sha256"]))
    payload["dashboard_sha256"][first_uid] = "0" * 64
    json_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="Scenes parity ledger is stale"):
        subject.main(
            [
                "--check",
                f"--json-out={_TEST_JSON}",
                f"--md-out={_TEST_MD}",
            ]
        )


def test_cli_rejects_ledger_paths_outside_repo_root(tmp_path: Path) -> None:
    outside_json = tmp_path / "outside.json"
    outside_md = tmp_path / "outside.md"
    with pytest.raises(ValueError, match="refusing path outside"):
        subject.main(
            [
                f"--json-out={outside_json}",
                f"--md-out={outside_md}",
            ]
        )
