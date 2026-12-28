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

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from scripts.engineering.qa import report_dashboard_scenes_parity as subject
from scripts.engineering.qa.report_dashboard_scenes_parity import (
    CONTEXT_ALLOW_LIST,
    _sha256,
    expected_route_primary_bindings,
    missing_route_primary_panel_ids,
)

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[4]
_ROUTES_PATH = _REPO_ROOT / "grafana/plugins/bioetl-scenes-app/src/routes/routes.json"
_TRACKED_JSON = (
    _REPO_ROOT / "grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.json"
)
_TRACKED_MD = (
    _REPO_ROOT / "grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.md"
)
# Gitignored under reports/observability — stays inside REPO_ROOT for S8707.
_TEST_JSON = "reports/observability/_pytest_scenes-parity-ledger.json"
_TEST_MD = "reports/observability/_pytest_scenes-parity-ledger.md"


def _load_routes() -> list[dict[str, Any]]:
    payload = json.loads(_ROUTES_PATH.read_text(encoding="utf-8"))
    routes = payload["routes"]
    assert isinstance(routes, list)
    return routes


def _dashboard_panel_ids() -> dict[str, set[int]]:
    boards: dict[str, set[int]] = {}
    for path in (_REPO_ROOT / "grafana/dashboards").glob("*.json"):
        dashboard = json.loads(path.read_text(encoding="utf-8"))
        boards[str(dashboard["uid"])] = subject._panel_ids(dashboard)
    return boards


def _binding_set(
    records: list[dict[str, object]],
) -> set[tuple[str, str, int]]:
    return {
        (str(item["route"]), str(item["dashboard_uid"]), int(item["panel_id"]))
        for item in records
    }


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
    assert payload["summary"]["route_primary_binding_count"] == 17
    assert payload["summary"]["route_primary_route_count"] == 6
    assert payload["context_contract"]["allow_list"] == list(CONTEXT_ALLOW_LIST)
    assert "timezone" in payload["context_contract"]["allow_list"]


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
    with pytest.raises(SystemExit, match="Scenes parity ledger is stale") as exc:
        subject.main(
            [
                "--check",
                f"--json-out={_TEST_JSON}",
                f"--md-out={_TEST_MD}",
            ]
        )
    assert _TEST_JSON in str(exc.value).replace("\\", "/")
    assert json.loads(json_path.read_bytes()) == payload


def test_check_identifies_missing_report_without_creating_it() -> None:
    missing = _REPO_ROOT / "reports/observability/_pytest_missing_ledger.md"
    with pytest.raises(SystemExit, match="Scenes parity ledger is missing") as exc:
        subject.main(["--check", f"--json-out={_TRACKED_JSON}", f"--md-out={missing}"])
    assert missing.name in str(exc.value)
    assert not missing.exists()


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


def test_route_primary_bindings_cover_all_seventeen_triples() -> None:
    payload = subject.build_payload()
    bindings = _binding_set(payload["route_primary_bindings"])
    expected = expected_route_primary_bindings(
        routes=_load_routes(),
        dashboard_panel_ids=_dashboard_panel_ids(),
    )
    assert len(bindings) == 17
    assert len({route for route, _uid, _panel in bindings}) == 6
    assert bindings == expected
    assert payload["summary"]["parity_status"] == "pass"
    assert payload["summary"]["missing_route_primary_bindings"] == []
    assert payload["summary"]["unexpected_route_primary_bindings"] == []


def _use_routes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, routes: list[dict[str, Any]]
) -> None:
    contract = json.loads(_ROUTES_PATH.read_text(encoding="utf-8"))
    path = tmp_path / "routes.json"
    path.write_text(json.dumps({**contract, "routes": routes}), encoding="utf-8")
    monkeypatch.setattr(subject, "ROUTES", path)


def test_route_reorder_for_shared_uid_preserves_binding_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    baseline = _binding_set(subject.build_payload()["route_primary_bindings"])
    _use_routes(monkeypatch, tmp_path, list(reversed(_load_routes())))
    payload = subject.build_payload()
    rows = [p for p in payload["panels"] if p["disposition"] == "route-primary"]
    assert (
        _binding_set(rows)
        == _binding_set(payload["route_primary_bindings"])
        == baseline
    )
    assert len(rows) == 17
    assert payload["summary"]["route_primary_route_count"] == 6
    assert payload["summary"]["parity_status"] == "pass"


@pytest.mark.parametrize(
    ("slug", "uid", "panel_id"),
    sorted(
        expected_route_primary_bindings(
            routes=_load_routes(), dashboard_panel_ids=_dashboard_panel_ids()
        )
    ),
)
def test_regenerated_ledger_rejects_missing_binding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slug: str, uid: str, panel_id: int
) -> None:
    routes = _load_routes()
    route = next(item for item in routes if item["slug"] == slug)
    route["primaryPanelIds"].remove(panel_id)
    _use_routes(monkeypatch, tmp_path, routes)
    payload = subject.build_payload()
    summary = payload["summary"]
    assert summary["route_primary_binding_count"] == 16
    assert summary["expected_route_primary_binding_count"] == 17
    assert _binding_set(summary["missing_route_primary_bindings"]) == {
        (slug, uid, panel_id)
    }
    assert summary["unexpected_route_primary_bindings"] == []
    assert summary["parity_status"] == "fail"


def test_cli_rejects_fresh_but_incomplete_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    routes = _load_routes()
    home = next(route for route in routes if route["slug"] == "operations-home")
    home["primaryPanelIds"].remove(9604)
    _use_routes(monkeypatch, tmp_path, routes)
    output = "reports/observability/_pytest_scenes-incomplete"
    args = [f"--json-out={output}.json", f"--md-out={output}.md"]
    assert subject.main(args) == 0
    with pytest.raises(SystemExit, match="parity_status='fail'"):
        subject.main([*args, "--check"])


def test_misrouted_primary_binding_fails_despite_unchanged_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    routes = _load_routes()
    by_slug = {route["slug"]: route for route in routes}
    by_slug["operations-home"]["primaryPanelIds"].remove(9604)
    by_slug["dependency-health"]["primaryPanelIds"].append(9604)
    _use_routes(monkeypatch, tmp_path, routes)
    summary = subject.build_payload()["summary"]
    assert summary["route_primary_binding_count"] == 17
    assert summary["parity_status"] == "fail"
    assert _binding_set(summary["missing_route_primary_bindings"]) == {
        ("operations-home", "bioetl-overview-v2", 9604)
    }
    assert _binding_set(summary["unexpected_route_primary_bindings"]) == {
        ("dependency-health", "bioetl-overview-v2", 9604)
    }


def test_missing_explorer_route_reports_unmapped_dashboard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    routes = [r for r in _load_routes() if r["slug"] != "run-explorer"]
    _use_routes(monkeypatch, tmp_path, routes)
    summary = subject.build_payload()["summary"]
    assert summary["parity_status"] == "fail"
    assert summary["unmapped_dashboard_uids"] == ["bioetl-run-explorer-v1"]
    assert summary["expected_route_primary_route_count"] == 6
    assert summary["route_primary_route_count"] == 5


def test_removing_one_primary_binding_fails_with_set_difference() -> None:
    routes = copy.deepcopy(_load_routes())
    boards = _dashboard_panel_ids()
    complete = expected_route_primary_bindings(
        routes=routes, dashboard_panel_ids=boards
    )

    target = next(route for route in routes if route["slug"] == "operations-home")
    removed_panel_id = int(target["primaryPanelIds"][0])
    target["primaryPanelIds"] = [
        panel_id
        for panel_id in target["primaryPanelIds"]
        if int(panel_id) != removed_panel_id
    ]
    incomplete = expected_route_primary_bindings(
        routes=routes, dashboard_panel_ids=boards
    )
    missing = sorted(complete - incomplete)
    unexpected = sorted(incomplete - complete)

    assert len(complete) == 17
    assert len(incomplete) == 16
    assert missing == [("operations-home", "bioetl-overview-v2", removed_panel_id)]
    assert unexpected == []
    assert (
        missing_route_primary_panel_ids(routes=routes, dashboard_panel_ids=boards) == {}
    )

    # Dropping the panel from the board inventory instead surfaces the gap as a
    # missing primary panel id while the route list still names it.
    boards_gap = {
        uid: (ids - {removed_panel_id} if uid == "bioetl-overview-v2" else ids)
        for uid, ids in boards.items()
    }
    incomplete_board = expected_route_primary_bindings(
        routes=_load_routes(), dashboard_panel_ids=boards_gap
    )
    board_missing = sorted(complete - incomplete_board)
    assert board_missing == [
        ("operations-home", "bioetl-overview-v2", removed_panel_id)
    ]
    assert missing_route_primary_panel_ids(
        routes=_load_routes(), dashboard_panel_ids=boards_gap
    ) == {"operations-home": [removed_panel_id]}


def test_context_allow_list_includes_timezone_aligned_with_contracts() -> None:
    contracts = _ROUTES_PATH.parents[1] / "kernel/contracts.ts"
    query_keys = (
        contracts.read_text(encoding="utf-8")
        .split("const QUERY_KEYS:", 1)[1]
        .split("};", 1)[0]
    )
    keys = re.findall(r"""^\s*\w+:\s*['"]([^'"]+)['"]""", query_keys, re.MULTILINE)
    assert tuple(key.removeprefix("var-") for key in keys) == CONTEXT_ALLOW_LIST
    assert "timezone" in CONTEXT_ALLOW_LIST
    assert CONTEXT_ALLOW_LIST.index("timezone") == CONTEXT_ALLOW_LIST.index("to") + 1
    payload = subject.build_payload()
    assert payload["context_contract"]["allow_list"] == list(CONTEXT_ALLOW_LIST)
    assert payload["context_contract"]["preserves_time"] is True
    assert payload["context_contract"]["preserves_origin"] is True
