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

_TRACKED_JSON = (
    Path(__file__).resolve().parents[4]
    / "grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.json"
)
_TRACKED_MD = (
    Path(__file__).resolve().parents[4]
    / "grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.md"
)


def test_sha256_normalizes_json_line_endings(tmp_path: Path) -> None:
    lf_path = tmp_path / "lf.json"
    crlf_path = tmp_path / "crlf.json"
    lf_path.write_bytes(b'{\n  "status": "ok"\n}\n')
    crlf_path.write_bytes(b'{\r\n  "status": "ok"\r\n}\r\n')

    assert _sha256(lf_path) == _sha256(crlf_path)


def test_check_passes_for_fresh_reports_and_tracked_copies(tmp_path: Path) -> None:
    json_out = tmp_path / "scenes-parity-ledger.json"
    md_out = tmp_path / "scenes-parity-ledger.md"
    assert (
        subject.main(
            [
                f"--json-out={json_out}",
                f"--md-out={md_out}",
            ]
        )
        == 0
    )
    assert (
        subject.main(
            [
                "--check",
                f"--json-out={json_out}",
                f"--md-out={md_out}",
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
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["summary"]["parity_status"] == "pass"


def test_check_fails_on_tracked_ledger_hash_drift(tmp_path: Path) -> None:
    json_out = tmp_path / "scenes-parity-ledger.json"
    md_out = tmp_path / "scenes-parity-ledger.md"
    assert (
        subject.main(
            [
                f"--json-out={json_out}",
                f"--md-out={md_out}",
            ]
        )
        == 0
    )
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    # Distinct tracked-ledger drift: mutate one dashboard digest only.
    first_uid = next(iter(payload["dashboard_sha256"]))
    payload["dashboard_sha256"][first_uid] = "0" * 64
    json_out.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="Scenes parity ledger is stale"):
        subject.main(
            [
                "--check",
                f"--json-out={json_out}",
                f"--md-out={md_out}",
            ]
        )
