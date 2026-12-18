"""rev.04 V06 (#14493): control data, retries, failure states and freshness."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from scripts.ops.observability.grafana import rev04_v06_control_data as harness

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "grafana" / "dashboard_states"
SCENARIO_ROOT = FIXTURE_ROOT / "scenarios"
REV04 = ROOT / "tests" / "fixtures" / "grafana" / "rev04"
SELECTOR_CONTRACT = (
    ROOT / "docs" / "03-guides" / "dashboards" / "contracts" / "selector-contracts.yaml"
)
PROVISIONING = (
    ROOT / "grafana" / "provisioning" / "dashboards" / "bioetl.yaml",
    ROOT / "grafana" / "provisioning" / "dashboards-adaptive" / "bioetl.yaml",
    ROOT / "grafana" / "provisioning" / "dashboards-prometheus-only" / "bioetl.yaml",
)
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
REQUIRED_SCENARIOS = {
    "empty",
    "zero",
    "loading",
    "http_503",
    "timeout",
    "text_panel_unavailable",
    "replay_resource_failure",
    "selected_ok",
    "unselected_ok",
    "catalog_stale",
    "catalog_available",
    "catalog_unavailable",
    "long_identity",
}
REFERENCE_FRAMES = {
    "09_Error.png",
    "20_Empty.png",
    "21_Loading.png",
    "22_Timeout.png",
    "23_Old.png",
    "24_Unknown.png",
}


def _load(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_clock_matches_issue_pin() -> None:
    clock = _load(FIXTURE_ROOT / "clock.json")
    assert clock["contract"] == "dashboard_state_scenario_clock_v1"
    assert clock["locale"] == "en-US"
    assert clock["timezone"] == "Asia/Baghdad"
    assert clock["view_clock"]["local"] == "2026-12-17T02:05:00+03:00"
    assert clock["view_clock"]["utc"] == "2026-12-16T23:05:00Z"
    assert clock["catalog_observed_at"]["local"] == "2026-12-17T01:57:00+03:00"
    assert clock["saved_assessment_at"]["local"] == "2026-12-16T21:43:00+03:00"
    assert UUID_RE.fullmatch(str(clock["selected_run_id"]))
    assert UUID_RE.fullmatch(str(clock["lookup_run_id_when_all"]))
    catalog = clock["catalog_availability_contract"]
    assert isinstance(catalog, dict)
    assert catalog["fresh_seconds"] == 30
    assert catalog["maximum_snapshot_age_seconds"] == 120
    assert catalog["bounds"] == "exclusive"


def test_scenario_index_is_disjoint_from_content_contract_v1() -> None:
    index = _load(SCENARIO_ROOT / "INDEX.json")
    v1 = _load(FIXTURE_ROOT / "INDEX.json")
    assert index["contract"] == "dashboard_state_scenario_v1"
    assert index["production_mount"] is False
    assert index["disjoint_from"] == "dashboard_state_fixture_v1"
    scenarios = index["scenarios"]
    assert isinstance(scenarios, dict)
    assert set(scenarios) == REQUIRED_SCENARIOS
    assert set(scenarios).isdisjoint(set(v1["cases"]))
    assert index["donor_panels"] == {
        "bioetl-overview-v2": 9002,
        "bioetl-dq-v2": 9406,
    }
    for name, meta in scenarios.items():
        assert isinstance(meta, dict)
        payload = _load(ROOT / str(meta["path"]))
        assert payload["contract"] == "dashboard_state_scenario_v1"
        assert payload["scenario"] == name
        assert payload["classification"] == meta["classification"]
        assert payload["http_status"] == meta["http_status"]
        assert payload["reference_frame"] == meta["reference_frame"]
        assert isinstance(payload["message"], str) and payload["message"]
        assert isinstance(payload["next_action"], str) and payload["next_action"]


def test_failure_states_are_distinct_and_retry_flags_correct() -> None:
    empty = harness.load_scenario("empty")
    zero = harness.load_scenario("zero")
    loading = harness.load_scenario("loading")
    unavailable = harness.load_scenario("http_503")
    timeout = harness.load_scenario("timeout")
    text = harness.load_scenario("text_panel_unavailable")
    replay = harness.load_scenario("replay_resource_failure")

    assert empty["classification"] != zero["classification"]
    assert empty["measured_zero"] is False
    assert zero["measured_zero"] is True
    assert zero["rows"] and zero["rows"][0]["value"] == 0
    assert loading["http_status"] == 202
    assert unavailable["http_status"] == 503
    assert timeout["http_status"] == 504
    assert text["classification"] == "TEXT_PANEL_UNAVAILABLE"
    assert replay["classification"] == "REPLAY_RESOURCE_FAILURE"
    for scenario in (unavailable, timeout, text, replay):
        assert scenario["retry_reissues_request"] is True
        assert scenario["retry_label"] == "Retry"


def test_reference_frames_09_and_20_to_24_are_reproduced() -> None:
    index = _load(SCENARIO_ROOT / "INDEX.json")
    capture = _load(REV04 / "capture.json")
    manifest = _load(REV04 / "manifest.json")
    frames = set(index["acceptance"]["reference_frames"])
    assert frames == REFERENCE_FRAMES
    mapped = {
        meta["reference_frame"]
        for meta in index["scenarios"].values()
        if meta.get("reference_frame")
    }
    assert frames == mapped
    for name in frames:
        assert name in capture["frames"]
        assert name in manifest
        assert (REV04 / "reference" / name).is_file()


def test_t01_forty_opens_confirm_ids_without_false_success() -> None:
    records = harness.run_t01_protocol()
    assert len(records) == 40
    clock = harness.load_clock()
    selected = str(clock["selected_run_id"])
    lookup = str(clock["lookup_run_id_when_all"])
    by_group: dict[tuple[str, str], int] = {}
    for row in records:
        key = (row["screen"], row["selection"])
        by_group[key] = by_group.get(key, 0) + 1
        assert row["http_status"] == 200
        assert row["http_status"] != 400
        if row["selection"] == "selected":
            assert row["panel_id"] in {9002, 9406}
            assert row["selected_id"] == selected
        else:
            assert row["selected_id"] == lookup
            assert UUID_RE.fullmatch(row["selected_id"])
        assert row["request_count"] >= 1
    assert by_group == {
        ("bioetl-overview-v2", "selected"): 10,
        ("bioetl-overview-v2", "all"): 10,
        ("bioetl-dq-v2", "selected"): 10,
        ("bioetl-dq-v2", "all"): 10,
    }
    assert [row["request_count"] for row in records] == list(range(1, 41))


def test_t01_incompatible_selection_is_not_substituted() -> None:
    clock = harness.load_clock()
    client = harness.ControlDataClient(clock)
    incompatible = str(clock["incompatible_run_id"])
    assert not UUID_RE.fullmatch(incompatible)
    record = client.open_panel(
        screen="bioetl-overview-v2",
        panel_id=9002,
        selection="all",
        elapsed_ms=1,
    )
    assert record.selected_id != incompatible
    assert UUID_RE.fullmatch(record.selected_id)


@pytest.mark.parametrize(
    "replacement", ["not-a-uuid", "00000000-0000-4000-8000-000000000001"]
)
def test_all_rejects_substitution_of_retained_lookup(
    monkeypatch: pytest.MonkeyPatch, replacement: str
) -> None:
    client = harness.ControlDataClient(harness.load_clock())
    scenario = harness.load_scenario("unselected_ok")
    scenario["rows"][0]["lookup_run_id"] = replacement
    monkeypatch.setattr(harness, "load_scenario", lambda _: scenario)
    with pytest.raises(ValueError, match="lookup UUID"):
        client.open_panel(
            screen="bioetl-overview-v2", panel_id=9002, selection="all", elapsed_ms=1
        )


def test_t01_separate_503_path() -> None:
    client = harness.ControlDataClient(harness.load_clock())
    client.force("http_503")
    failure = client.open_panel(
        screen="bioetl-overview-v2",
        panel_id=9002,
        selection="selected",
        elapsed_ms=5,
    )
    assert failure.http_status == 503
    assert failure.scenario == "http_503"
    before = client.request_count
    client.force("selected_ok")
    recovered = client.retry(failure)
    assert recovered.request_count == before + 1
    assert recovered.http_status == 200


def test_t19_loading_stability_and_retry_recovery() -> None:
    result = harness.run_t19_protocol()
    assert len(result["opens"]) == 10
    assert result["navigation_failures"] == 0
    assert result["failure"]["http_status"] == 503
    assert result["retry_reissued"] is True
    assert result["recovery"]["http_status"] == 200
    assert result["recovery"]["request_count"] == result["failure"]["request_count"] + 1


def test_t21_catalog_freshness_independent_of_report_age() -> None:
    contract = yaml.safe_load(SELECTOR_CONTRACT.read_text(encoding="utf-8"))
    catalog = contract["catalog_availability"]
    assert catalog["fresh_seconds"] == 30
    assert catalog["maximum_snapshot_age_seconds"] == 120
    result = harness.run_t21_protocol()
    assert result["thresholds"]["fresh_seconds"] == 30
    assert result["thresholds"]["maximum_snapshot_age_seconds"] == 120
    assert result["boundaries"] == {
        "0": "fresh",
        "29": "fresh",
        "30": "stale",
        "119": "stale",
        "120": "unavailable",
        "480": "unavailable",
    }
    dual = result["dual_timezone"]
    assert len(dual) == 2
    assert {row["timezone"] for row in dual} == {"UTC", "Asia/Baghdad"}
    for row in dual:
        assert row["clocks_independent"] is True
        assert row["catalog_state"] == "unavailable"
        assert row["report_age_seconds"] == 15720.0
        assert row["report_age_display"] == "15720s"
        assert row["catalog_age_seconds"] == 480.0
    missing = result["missing_saved_timestamp"]
    assert missing["report_age_seconds"] is None
    assert missing["report_age_display"] == "Not verified"
    assert missing["catalog_state"] == "unavailable"


def test_selector_contract_binds_donor_panels_9002_and_9406() -> None:
    contract = yaml.safe_load(SELECTOR_CONTRACT.read_text(encoding="utf-8"))
    donors = contract["default_selection_policy"]["decisions"][
        "explicit_selected_run_status"
    ]
    assert donors["bioetl-overview-v2"] == [9002]
    assert donors["bioetl-dq-v2"] == [9406]


def test_scenarios_are_banned_from_provisioned_builds() -> None:
    scenario_marker = "dashboard_states/scenarios"
    for path in PROVISIONING:
        text = path.read_text(encoding="utf-8")
        assert "tests/fixtures" not in text
        assert scenario_marker not in text
        assert "clock.json" not in text
    for relative in (
        "grafana/dashboards/bioetl-overview-v2.json",
        "grafana/dashboards/bioetl-dq-v2.json",
        "grafana/dashboards-adaptive/bioetl-overview-v2.json",
        "grafana/dashboards-adaptive/bioetl-dq-v2.json",
    ):
        raw = (ROOT / relative).read_text(encoding="utf-8")
        assert "dashboard_state_scenario_v1" not in raw
        assert "DEMO · Offline" not in raw
        assert str(harness.load_clock()["selected_run_id"]) not in raw


def test_protocol_bundle_is_deterministic_and_checked_in() -> None:
    first = harness.build_protocol_bundle()
    second = harness.build_protocol_bundle()
    assert first == second
    assert first["t01"]["count"] == 40
    assert first["t01"]["unexplained_400"] == 0
    assert first["t01"]["demo_substitution"] is False
    assert first["t01"]["false_success"] is False
    assert len(first["t19"]["opens"]) == 10
    assert set(first["reference_frames"]) == REFERENCE_FRAMES
    checked_in = _load(SCENARIO_ROOT / "protocol.json")
    assert checked_in == first
    coverage = first["operator_header_scenarios"]
    assert coverage["issue"] == "#14704"
    assert set(coverage["required_states"]) <= set(REQUIRED_SCENARIOS)
    assert (
        coverage["distinctions"]["catalog_stale"]
        != coverage["distinctions"]["catalog_available"]
    )
