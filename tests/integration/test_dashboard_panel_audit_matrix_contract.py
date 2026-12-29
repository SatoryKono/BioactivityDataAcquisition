from __future__ import annotations

import csv
from pathlib import Path

import pytest
import yaml

from scripts.engineering.qa import report_dashboard_panel_audit_matrix as subject

pytestmark = pytest.mark.integration


def test_operator_dashboard_panel_matrix_matches_baseline(tmp_path: Path) -> None:
    output = tmp_path / "panel-audit.csv"

    assert subject.main(["--check", "--output", str(output)]) == 0

    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == subject.EXPECTED_PANEL_COUNT
    assert subject.EXPECTED_PANEL_COUNT == subject.expected_panel_count_from_inventory()
    assert {row["dashboard_uid"] for row in rows} == {
        "bioetl-control-plane-v1",
        "bioetl-dq-v2",
        "bioetl-incident-v1",
        "bioetl-overview-v2",
        "bioetl-run-explorer-v1",
    }
    keys = [(row["dashboard_uid"], row["panel_id"]) for row in rows]
    assert len(keys) == len(set(keys))
    contract = yaml.safe_load(subject.CONTENT_CONTRACT.read_text(encoding="utf-8"))
    assert isinstance(contract, dict)
    dashboards = contract.get("dashboards")
    assert isinstance(dashboards, dict)
    content_records = {
        (uid, panel_id)
        for uid, dashboard in dashboards.items()
        if isinstance(uid, str) and isinstance(dashboard, dict)
        for panel_id, record in dashboard.get("panels", {}).items()
        if isinstance(panel_id, str)
        and isinstance(record, dict)
        and "service_observation" not in record
    }
    assert content_records
    covered_rows = {
        (row["dashboard_uid"], row["panel_id"]): row
        for row in rows
        if row["content_contract_status"] == "covered"
    }
    assert set(covered_rows) == content_records
    for row in covered_rows.values():
        assert row["content_role"]
        assert row["content_tier"] in {"1", "2", "3", "4"}
        assert row["content_scope"]
        assert row["content_state_model"]
        assert int(row["fixture_case_count"]) > 0
        assert int(row["render_profile_count"]) > 0
        assert row["eligible"] == "true"
        assert row["enrolled"] == "true"
        assert row["coverage_reason"] == "all_shipped_panels"


def test_dashboard_panel_matrix_check_fails_closed_when_contract_cannot_load(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        subject,
        "_content_contract_by_panel",
        lambda: (_ for _ in ()).throw(ValueError("invalid contract")),
    )

    assert subject.main(["--check", "--output", str(tmp_path / "out.csv")]) == 1
    assert "panel audit matrix error: invalid contract" in capsys.readouterr().err


def test_dashboard_panel_matrix_check_fails_closed_on_count_drift(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        subject,
        "_collect_rows",
        lambda: [{}] * (subject.EXPECTED_PANEL_COUNT - 1),
    )

    assert subject.main(["--check", "--output", str(tmp_path / "out.csv")]) == 1
    assert "panel count mismatch" in capsys.readouterr().err


def test_query_matrix_includes_dynamic_requests_and_donors(tmp_path: Path) -> None:
    output = tmp_path / "queries.csv"
    panels = tmp_path / "panels.csv"
    args = ["--output", str(panels), "--query-output", str(output)]
    assert subject.main(args) == 0
    assert not panels.exists()
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert all(r["runtime_status"] == "NOT VERIFIED" for r in rows)
    assert all(len(r["spec_sha256"]) == 64 for r in rows)
    assert not any("http://" in str(r) or "/ops/" in str(r) for r in rows)
    for profile in ("canonical", "adaptive"):
        actual = [r for r in rows if r["profile"] == profile]
        uids = {r["dashboard_uid"] for r in actual}
        assert len(uids) == 7 and {"isFoa0z7k", "UDdpyzz7z"} <= uids
        assert "rpfmFFz7z" not in uids
        assert any(r["kind"] == "variable" and r["hidden"] == "true" for r in actual)
        losses = [r for r in actual if r["panel_id"] == "9473"]
        assert len(losses) == 1 and losses[0]["donor"] == "9403"
        assert "organize" in losses[0]["transformations"]
        nested = next(r for r in actual if r["panel_id"] == "18940")
        assert nested["kind"] == ("target" if profile == "canonical" else "currentView")
        assert nested["instant"] == "true" and "trb_pipe" in nested["variables"].split(
            ","
        )
    assert [
        (r["panel_id"], r["source"]) for r in rows if r["kind"] == "replayVerdict"
    ] == [("9422", "http")]
    with pytest.raises(SystemExit):
        subject.main(["--output", str(panels), "--query-output", str(panels)])


def test_hidden_query_excludes_example_values_and_tracks_runtime_window():
    model = {
        "uid": "example",
        "templating": {"list": [{"name": "stage"}]},
        "time": {"from": "now-6h", "to": "now"},
    }
    panel = {"id": 9, "timeShift": "1d", "datasource": {"type": "prometheus"}}
    request = {"refId": "A", "expr": 'sum(sample{stage="$stage"})', "hide": True}
    row = subject._query_row(model, "adaptive", panel, "target", request, [])
    assert row["hidden"] == "true" and row["variables"] == "stage"
    assert "sample" not in str(row)
    assert "1d" in row["window"] and "now-6h" in row["window"]
    request["expr"] = "sum(other)"
    assert (
        subject._query_row(model, "adaptive", panel, "target", request, [])[
            "spec_sha256"
        ]
        != row["spec_sha256"]
    )
