"""Unit coverage for the Phase-2 Grafana dashboard linter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import lint_dashboard_phase2 as lint
from scripts.ops.observability.grafana.apply_phase2_remainder import _rewrite_url
from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
    _assert_donor_jsonata_balanced,
    _CP_DONOR,
    _jsonata_brackets_balanced,
    _DONOR_SCHEMA,
    _ensure_exclusions_crit_color,
    _MERGED_PRR,
    _OV_DONOR,
    _OV_EXCL,
    _DQ_DONOR,
    _INC_DONOR,
    _OV_PROVIDER,
)


pytestmark = pytest.mark.repo_backed


def test_overview_donor_emits_merged_stage_removal_fields() -> None:
    """#14115: Overview stages reuse donor 9002; PRR fields live in that frame."""
    prr_fields = (
        "quarantined",
        "excluded",
        "deduplicated",
        "filtered_out",
        "excluded_pct",
        "saved_pct",
    )
    for field in prr_fields:
        # Keep base schema free of sparse PRR nulls; stage rows carry values.
        assert f"'{field}': null" not in _DONOR_SCHEMA
        assert f"'{field}'" in _MERGED_PRR
        assert f"'{field}'" in _OV_DONOR
    assert _MERGED_PRR in _OV_DONOR


def test_phase2_linter_passes_on_provisioned_dashboards() -> None:
    assert lint.main(["--profile", "phase2"]) == 0


def test_phase4_linter_passes_on_provisioned_dashboards() -> None:
    # Default profile is phase4 (CI/unit gate for full acceptance checks).
    assert lint.main([]) == 0
    assert lint.main(["--profile", "phase4"]) == 0


def test_phase4_linter_follows_reachable_variable_dependencies() -> None:
    dashboard = {
        "panels": [{"options": {"content": "${selector_status:text}"}}],
        "templating": {
            "list": [
                {"name": "selector_status", "query": {"data": "${snapshot:raw}"}},
                {"name": "snapshot", "definition": "/catalog?workflow=$workflow"},
                {"name": "workflow", "query": "query_result(metric)"},
                {"name": "unreachable_a", "query": "$unreachable_b"},
                {"name": "unreachable_b", "query": "$unreachable_a"},
            ]
        },
    }

    assert lint._lint_unused_variables(Path("board.json"), dashboard) == [
        "board.json: unused template variable 'unreachable_a'",
        "board.json: unused template variable 'unreachable_b'",
    ]


def test_phase2_linter_flags_missing_nav_and_index_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dash = {
        "uid": "bioetl-overview-v2",
        "panels": [
            {
                "id": 42,
                "type": "table",
                "transformations": [
                    {
                        "id": "organize",
                        "options": {"indexByName": {"a": 0, "b": 0}},
                    }
                ],
            }
        ],
    }
    path = tmp_path / "bioetl-overview-v2.json"
    path.write_text(json.dumps(dash), encoding="utf-8")
    monkeypatch.setattr(lint, "DASH_DIR", tmp_path)
    monkeypatch.setattr(lint, "FILES", ("bioetl-overview-v2.json",))
    findings = lint.lint_dashboard(path)
    assert any("missing navigation panel id=1000" in item for item in findings)
    assert any("indexByName collision" in item for item in findings)


def test_nav_linter_checks_real_elements_and_destinations() -> None:
    chip = "flex:1 1 0"
    content = (
        f'<div class="bioetl-nav" style="flex-wrap:wrap">'
        f'<div class="bioetl-nav-row">'
        f'<a class="bioetl-nav-link" style="{chip}" '
        f'href="/d/bioetl-run-explorer-v1/1-run-explorer">Runs</a>'
        f'<span class="bioetl-nav-current" style="{chip}">Overview</span>'
        f"</div>"
        f'<div class="bioetl-nav-row">'
        f'<a class="bioetl-nav-link" style="{chip}" '
        f'href="/d/bioetl-control-plane-v1/2-replay-readiness">Replay</a>'
        f'<a class="bioetl-nav-link" style="{chip}" '
        f'href="/d/bioetl-dq-v2/4-data-quality">Quality</a>'
        f'<a class="bioetl-nav-link" style="{chip}" '
        f'href="/d/bioetl-incident-v1/5-incident-workspace">'
        f"Incidents</a></div></div>"
    )
    assert lint._nav_content_findings("fixture.json", content) == []

    fake_content = "flex:1 1 0 " * 5 + " ".join(lint._NAV_CHIP_TITLES)
    findings = lint._nav_content_findings("fixture.json", fake_content)
    assert any("expected five navigation elements" in item for item in findings)


def test_value_mapping_status_text_is_recognized() -> None:
    assert lint._mapping_has_status_token(
        {"type": "value", "options": {"0": {"text": "UNKNOWN"}}}
    )


def test_github_host_grafana_params_are_flagged_only_on_the_real_host() -> None:
    leaked = lint._url_transport_findings(
        "board.json",
        "runbook",
        "https://github.com/org/repo/blob/main/docs/runbook?var-pipeline=chembl",
    )
    assert any("GitHub URL carries Grafana params" in item for item in leaked)

    template = lint._url_transport_findings(
        "board.json",
        "runbook",
        "https://github.com/org/repo?${__url_time_range}",
    )
    assert any("GitHub URL carries Grafana params" in item for item in template)

    for url in (
        "https://evil.example/github.com/?var-x=1",
        "https://github.com.evil/org/repo?var-pipeline=chembl",
        "https://github.com/org/repo/blob/main/docs/runbook",
    ):
        findings = lint._url_transport_findings("board.json", "runbook", url)
        assert findings == [], url


def test_rewrite_strips_grafana_query_only_for_github_docs_and_runbooks() -> None:
    docs = "https://github.com/org/repo/blob/main/docs/runbook?var-pipeline=chembl"
    assert _rewrite_url(docs) == "https://github.com/org/repo/blob/main/docs/runbook"
    runbook = "https://github.com/org/repo/runbooks/foo.md?${__url_time_range}"
    assert _rewrite_url(runbook) == "https://github.com/org/repo/runbooks/foo.md"
    untouched = (
        "https://evil.example/github.com/?var-pipeline=1",
        "https://github.com.evil/blob/main/docs/runbook?var-pipeline=1",
    )
    for url in untouched:
        assert _rewrite_url(url) == url


def test_parse_dashboard_view_panel_when_not_first_query_param() -> None:
    uid, panel = lint.parse_dashboard_view_panel(
        "/d/bioetl-dq-v2/4-data-quality"
        "?${workflow:queryparam}&${pipeline:queryparam}"
        "&viewPanel=9460&${__url_time_range}"
    )
    assert uid == "bioetl-dq-v2"
    assert panel == 9460


def test_parse_dashboard_view_panel_first_param_and_amp_entities() -> None:
    uid, panel = lint.parse_dashboard_view_panel(
        "/d/bioetl-overview-v2/3-run-overview?viewPanel=9300&amp;var-run_id=abc"
    )
    assert uid == "bioetl-overview-v2"
    assert panel == 9300


def test_lint_flags_broken_view_panel_mid_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dash = {
        "uid": "bioetl-overview-v2",
        "panels": [
            {
                "id": 1000,
                "type": "text",
                "options": {
                    "content": (
                        '<div class="bioetl-nav">'
                        '<span class="bioetl-nav-current">x</span>'
                        "19.5% 19.5% 19.5% 19.5% 19.5%"
                        "Run Explorer Replay Readiness Run Overview "
                        "Data Quality 6. Incident Workspace"
                        "</div>"
                    )
                },
                "links": [
                    {
                        "title": "broken mid-query",
                        "url": (
                            "/d/bioetl-dq-v2/4-data-quality"
                            "?var-pipeline=chembl&viewPanel=99999"
                        ),
                    }
                ],
            }
        ],
    }
    path = tmp_path / "bioetl-overview-v2.json"
    path.write_text(json.dumps(dash), encoding="utf-8")
    dq = {
        "uid": "bioetl-dq-v2",
        "panels": [{"id": 9460, "type": "table"}],
    }
    (tmp_path / "bioetl-dq-v2.json").write_text(json.dumps(dq), encoding="utf-8")
    monkeypatch.setattr(lint, "DASH_DIR", tmp_path)
    monkeypatch.setattr(
        lint,
        "FILES",
        ("bioetl-overview-v2.json", "bioetl-dq-v2.json"),
    )
    monkeypatch.setattr(
        lint,
        "UID_BY_FILE",
        {
            "bioetl-overview-v2.json": "bioetl-overview-v2",
            "bioetl-dq-v2.json": "bioetl-dq-v2",
        },
    )
    findings = lint.lint_dashboard(path)
    assert any("broken viewPanel=99999 on bioetl-dq-v2" in item for item in findings)


def test_phase25_donor_jsonata_brackets_are_balanced() -> None:
    _assert_donor_jsonata_balanced()
    assert _jsonata_brackets_balanced(_OV_DONOR)
    assert _jsonata_brackets_balanced(_DQ_DONOR)
    assert _jsonata_brackets_balanced(_INC_DONOR)


def test_phase25_donors_normalize_columns_before_frame_conversion() -> None:
    for donor in (_OV_DONOR, _DQ_DONOR, _INC_DONOR, _CP_DONOR):
        assert "$schema :=" in donor
        assert "_bioetl_frame" in donor
        assert "'parameter': null" in donor
        assert "'stage_id': null" in donor


def test_provider_table_formats_result_without_mutating_stat_value() -> None:
    assert "'check_result_display':" in _OV_PROVIDER
    assert "'check_result': $cached" not in _OV_PROVIDER


def test_nav_lint_requires_real_chip_elements() -> None:
    findings = lint._nav_content_findings(
        "bioetl-overview-v2.json",
        (
            '<div class="bioetl-nav">'
            '<span class="bioetl-nav-current">x</span>'
            "19.5% 19.5% 19.5% 19.5% 19.5%"
            "Run Explorer Replay Readiness Run Overview "
            "Data Quality 6. Incident Workspace"
            "</div>"
        ),
    )
    assert any("expected five navigation elements" in item for item in findings)


def test_mapping_value_text_tokens_count_as_status() -> None:
    assert lint._mapping_has_status_token(
        {
            "type": "value",
            "options": {
                "0": {"text": "UNKNOWN"},
                "1": {"text": "OK"},
            },
        }
    )


def test_non_digit_mapping_requires_status_token() -> None:
    assert not lint._non_digit_mapping_is_status("data_quality", "DQ")
    assert lint._non_digit_mapping_is_status("SELECT RUN", "")
    assert lint._non_digit_mapping_is_status("x", "UNKNOWN")
    assert not lint._mapping_has_status_token(
        {
            "type": "value",
            "options": {"data_quality": {"text": "DQ"}},
        }
    )
    assert lint._mapping_has_status_token(
        {
            "type": "value",
            "options": {
                "data_quality": {"text": "DQ"},
                "OK": {"text": "OK", "color": "green"},
            },
        }
    )


def test_overview_exclusions_status_preserves_select_run() -> None:
    """A1 SELECT RUN and A2 empty catalog must not collapse into UNKNOWN."""
    assert "verdict='SELECT RUN' or verdict='NO RUNS'" in _OV_EXCL
    assert "verdict='SELECT RUN' ? 'N/A — Choose a run'" in _OV_EXCL
    assert "verdict='NO RUNS' ? 'NO RECORDS — No runs in scope'" in _OV_EXCL
    assert "'NO DATA'" in _OV_EXCL
    assert _OV_EXCL in _OV_DONOR


def test_exclusions_canvas_keeps_select_run_value_mapping() -> None:
    panel: dict = {
        "fieldConfig": {
            "defaults": {
                "mappings": [
                    {
                        "type": "value",
                        "options": {
                            "UNKNOWN": {"text": "UNKNOWN", "color": "gray"},
                        },
                    }
                ]
            }
        }
    }
    _ensure_exclusions_crit_color(panel)
    mappings = panel["fieldConfig"]["defaults"]["mappings"]
    value_options = next(
        item["options"] for item in mappings if item.get("type") == "value"
    )
    assert value_options["SELECT RUN"] == {"text": "SELECT RUN", "color": "gray"}
    assert value_options["NO RUNS"] == {
        "text": "NO RUNS",
        "color": "gray",
    }
    assert value_options["UNKNOWN"] == {"text": "UNKNOWN", "color": "gray"}
    assert any(
        item.get("type") == "regex"
        and (item.get("options") or {}).get("pattern") == "^CRIT.*"
        for item in mappings
    )


def _panel_by_id(dashboard: dict, panel_id: int) -> dict:
    def walk(panels: list) -> dict | None:
        for panel in panels or []:
            if not isinstance(panel, dict):
                continue
            if panel.get("id") == panel_id:
                return panel
            found = walk(panel.get("panels") or [])
            if found is not None:
                return found
        return None

    panel = walk(dashboard.get("panels") or [])
    assert panel is not None, f"missing panel id={panel_id}"
    return panel


def _organize_rename(panel: dict) -> dict[str, str]:
    for transform in panel.get("transformations") or []:
        if transform.get("id") == "organize":
            rename = (transform.get("options") or {}).get("renameByName") or {}
            return {str(k): str(v) for k, v in rename.items()}
    return {}


def test_f15_status_columns_unified_on_overview_dq_incident() -> None:
    """F-15 and #14369: distinguish run and domain verdicts on Data Quality."""
    expected = {
        "Processing",
        "Overall verdict",
        "Trust",
        "Reason",
    }
    cases = (
        ("grafana/dashboards/bioetl-overview-v2.json", 9603),
        ("grafana/dashboards/bioetl-dq-v2.json", 9406),
        ("grafana/dashboards/bioetl-incident-v1.json", 2101),
    )
    for path, panel_id in cases:
        panel = _panel_by_id(
            json.loads(Path(path).read_text(encoding="utf-8")), panel_id
        )
        titles = set(_organize_rename(panel).values())
        if panel_id == 9406:
            assert titles == {
                "Data Quality",
                "DQ reason",
                "Run verdict",
                "Processing",
                "Trust",
                "Run reason",
            }
        else:
            assert expected <= titles, f"{path}:{panel_id} titles={titles}"


def test_f03_overview_provider_check_maps_query_error() -> None:
    """F-03 / §1.2: Overview 9481 must map QUERY ERROR (and Cached Bronze —)."""
    panel = _panel_by_id(
        json.loads(Path("grafana/dashboards/bioetl-overview-v2.json").read_text()),
        9481,
    )
    mappings = panel["fieldConfig"]["defaults"]["mappings"]
    value_options = next(
        item["options"] for item in mappings if item.get("type") == "value"
    )
    assert "QUERY ERROR" in value_options
    assert value_options["QUERY ERROR"] == {
        "text": "SOURCE ERROR",
        "color": "red",
    }
    assert value_options["SOURCE TIMEOUT"] == {
        "text": "SOURCE TIMEOUT",
        "color": "orange",
    }
    assert value_options["SOURCE QUEUE"] == {
        "text": "SOURCE QUEUE",
        "color": "orange",
    }
    assert "—" in value_options


def test_f05_canvas_halves_do_not_overlap() -> None:
    """F-05 / Workspace v5: panel 9482 is an accessible 1-row table (no overlapping canvas)."""
    panel = _panel_by_id(
        json.loads(Path("grafana/dashboards/bioetl-overview-v2.json").read_text()),
        9482,
    )
    assert panel.get("type") == "table"
    organize = next(
        t for t in panel.get("transformations", []) if t.get("id") == "organize"
    )
    assert organize["options"]["indexByName"] == {
        "status": 0,
        "detail": 1,
        "limits": 2,
    }


def test_f30_domains_panel_heights_match_their_layout() -> None:
    """Show six domains in the Overview answer band or a compact collapsed section."""
    cases = (
        # Overview 9002 shares the remaining first-window band with context.
        ("bioetl-overview-v2", 9002, (9,)),
        ("bioetl-dq-v2", 9451, (7, 8)),
        ("bioetl-incident-v1", 9451, (7, 8)),
    )
    for uid, panel_id, heights in cases:
        path = Path(f"grafana/dashboards/{uid}.json")
        panel = _panel_by_id(json.loads(path.read_text(encoding="utf-8")), panel_id)
        height = int(panel["gridPos"]["h"])
        assert height in heights, f"{uid}:{panel_id} h={height}, expected {heights}"
        limits = [
            item["options"]["limitField"]
            for item in panel.get("transformations", [])
            if item.get("id") == "limit"
        ]
        assert limits == [6], f"{uid}:{panel_id} limits={limits}"


def test_seed_dc6_pipeline_run_report_writes_matching_identity(
    tmp_path: Path,
) -> None:
    """DC-6 helper materializes report + forensic manifest/ledger for DQ 9403."""
    from uuid import UUID

    from bioetl.domain.types import RunID
    from bioetl.infrastructure.control_plane import (
        FileRunLedgerStore,
        FileRunManifestStore,
    )
    from scripts.ops.observability.seed_dc6_pipeline_run_report import (
        DEFAULT_MANIFEST_ID,
        DEFAULT_METRICS_SNAPSHOT,
        main,
    )

    report_root = tmp_path / "reports"
    data_root = tmp_path / "data"
    assert main(["--root", str(report_root), "--data-root", str(data_root)]) == 0
    run_id = "00000000-0000-4000-8000-000000000942"
    path = (
        report_root / "pipeline" / "chembl_assay" / run_id / "pipeline-run-report.json"
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "pipeline_run_report_v1"
    assert payload["identity"]["run_id"] == run_id
    assert payload["identity"]["pipeline_name"] == "chembl_assay"
    assert payload["identity"]["workflow_id"] == "chembl_baseline"
    assert payload["identity"]["manifest_id"] == DEFAULT_MANIFEST_ID
    assert (report_root / "pipeline" / "chembl_assay" / "_latest.json").is_file()

    typed_run_id = RunID(UUID(run_id))
    manifest = FileRunManifestStore(
        base_path=data_root / "output" / "control" / "run_manifest"
    ).get_by_run_id(typed_run_id)
    assert manifest is not None
    assert manifest.manifest_id == DEFAULT_MANIFEST_ID
    assert manifest.pipeline_name == "chembl_assay"
    assert manifest.run_type.value == "backfill"

    entries = FileRunLedgerStore(
        base_path=data_root / "output" / "control" / "run_ledger"
    ).list_entries_by_run_id(typed_run_id)
    assert len(entries) == 1
    assert entries[0].metrics_snapshot == DEFAULT_METRICS_SNAPSHOT


def test_seed_dc6_skip_control_plane_keeps_report_only(tmp_path: Path) -> None:
    """Legacy report-only mode must not create control-plane files."""
    from scripts.ops.observability.seed_dc6_pipeline_run_report import main

    report_root = tmp_path / "reports"
    data_root = tmp_path / "data"
    assert (
        main(
            [
                "--root",
                str(report_root),
                "--data-root",
                str(data_root),
                "--skip-control-plane",
            ]
        )
        == 0
    )
    assert (
        report_root
        / "pipeline"
        / "chembl_assay"
        / "00000000-0000-4000-8000-000000000942"
        / "pipeline-run-report.json"
    ).is_file()
    assert not (data_root / "output" / "control").exists()


def test_seed_dc6_derives_manifest_id_for_alternate_run_id(tmp_path: Path) -> None:
    """Alternate --run-id must not reuse the default DC-6 manifest_id (Codex P2)."""
    from uuid import UUID

    from bioetl.domain.types import RunID
    from bioetl.infrastructure.control_plane import FileRunManifestStore
    from scripts.ops.observability.seed_dc6_pipeline_run_report import (
        DEFAULT_MANIFEST_ID,
        DEFAULT_RUN_ID,
        main,
        resolve_manifest_id,
    )

    alt_run = "00000000-0000-4000-8000-000000000943"
    assert (
        resolve_manifest_id(run_id=DEFAULT_RUN_ID, manifest_id=None)
        == DEFAULT_MANIFEST_ID
    )
    derived = resolve_manifest_id(run_id=alt_run, manifest_id=None)
    assert derived == "seed-phase0-dc6-chembl-assay-000000000943"
    assert derived != DEFAULT_MANIFEST_ID
    assert (
        resolve_manifest_id(run_id=alt_run, manifest_id=DEFAULT_MANIFEST_ID)
        == DEFAULT_MANIFEST_ID
    )

    data_root = tmp_path / "data"
    assert (
        main(
            [
                "--root",
                str(tmp_path / "reports"),
                "--data-root",
                str(data_root),
                "--run-id",
                DEFAULT_RUN_ID,
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "--root",
                str(tmp_path / "reports-alt"),
                "--data-root",
                str(data_root),
                "--run-id",
                alt_run,
            ]
        )
        == 0
    )
    store = FileRunManifestStore(
        base_path=data_root / "output" / "control" / "run_manifest"
    )
    first = store.get_by_run_id(RunID(UUID(DEFAULT_RUN_ID)))
    second = store.get_by_run_id(RunID(UUID(alt_run)))
    assert first is not None and first.manifest_id == DEFAULT_MANIFEST_ID
    assert second is not None and second.manifest_id == derived


def test_seed_dc6_rejects_manifest_id_owned_by_other_run(tmp_path: Path) -> None:
    """Explicit shared --manifest-id across run_ids must fail closed."""
    from scripts.ops.observability.seed_dc6_pipeline_run_report import (
        DEFAULT_MANIFEST_ID,
        DEFAULT_RUN_ID,
        main,
    )

    data_root = tmp_path / "data"
    assert (
        main(
            [
                "--root",
                str(tmp_path / "reports"),
                "--data-root",
                str(data_root),
                "--run-id",
                DEFAULT_RUN_ID,
                "--manifest-id",
                DEFAULT_MANIFEST_ID,
            ]
        )
        == 0
    )
    with pytest.raises(SystemExit, match="manifest_id already belongs"):
        main(
            [
                "--root",
                str(tmp_path / "reports-alt"),
                "--data-root",
                str(data_root),
                "--run-id",
                "00000000-0000-4000-8000-000000000943",
                "--manifest-id",
                DEFAULT_MANIFEST_ID,
            ]
        )


def test_seed_dc6_rejects_pipeline_change_on_existing_identity(tmp_path: Path) -> None:
    """Same run_id/manifest_id with a different --pipeline must fail closed."""
    from scripts.ops.observability.seed_dc6_pipeline_run_report import (
        DEFAULT_PIPELINE,
        DEFAULT_RUN_ID,
        main,
    )

    data_root = tmp_path / "data"
    assert (
        main(
            [
                "--root",
                str(tmp_path / "reports"),
                "--data-root",
                str(data_root),
                "--run-id",
                DEFAULT_RUN_ID,
                "--pipeline",
                DEFAULT_PIPELINE,
            ]
        )
        == 0
    )
    with pytest.raises(SystemExit, match="already belongs to a different pipeline"):
        main(
            [
                "--root",
                str(tmp_path / "reports-alt"),
                "--data-root",
                str(data_root),
                "--run-id",
                DEFAULT_RUN_ID,
                "--pipeline",
                "chembl_activity",
            ]
        )


def test_seed_dc6_rejects_manifest_id_change_before_report_write(
    tmp_path: Path,
) -> None:
    """Rejected reseed with a new --manifest-id must not rewrite the report."""
    from scripts.ops.observability.seed_dc6_pipeline_run_report import (
        DEFAULT_MANIFEST_ID,
        DEFAULT_PIPELINE,
        DEFAULT_RUN_ID,
        main,
    )

    report_root = tmp_path / "reports"
    data_root = tmp_path / "data"
    assert (
        main(
            [
                "--root",
                str(report_root),
                "--data-root",
                str(data_root),
                "--run-id",
                DEFAULT_RUN_ID,
            ]
        )
        == 0
    )
    report_path = (
        report_root
        / "pipeline"
        / DEFAULT_PIPELINE
        / DEFAULT_RUN_ID
        / "pipeline-run-report.json"
    )
    before = report_path.read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="run_id already mapped"):
        main(
            [
                "--root",
                str(report_root),
                "--data-root",
                str(data_root),
                "--run-id",
                DEFAULT_RUN_ID,
                "--manifest-id",
                "seed-phase0-dc6-chembl-assay-alt",
            ]
        )
    after = report_path.read_text(encoding="utf-8")
    assert after == before
    assert json.loads(after)["identity"]["manifest_id"] == DEFAULT_MANIFEST_ID


def test_dq_verdicts_display_source_ui_states_without_changing_raw_state() -> None:
    """F-03: QUERY ERROR maps to SOURCE ERROR; timeout/queue stay distinct."""
    root = Path("grafana/dashboards")
    overview = _panel_by_id(
        json.loads((root / "bioetl-overview-v2.json").read_bytes()), 9604
    )
    dq = _panel_by_id(json.loads((root / "bioetl-dq-v2.json").read_bytes()), 9406)
    expected_error = {"text": "SOURCE ERROR", "color": "red"}
    expected_timeout = {"text": "SOURCE TIMEOUT", "color": "orange"}
    expected_queue = {"text": "SOURCE QUEUE", "color": "orange"}
    overview_opts = overview["fieldConfig"]["defaults"]["mappings"][0]["options"]
    assert overview_opts["QUERY ERROR"] == expected_error
    assert overview_opts["SOURCE TIMEOUT"] == expected_timeout
    assert overview_opts["SOURCE QUEUE"] == expected_queue
    for column in ("Data Quality", "Run verdict"):
        verdict = next(
            item
            for item in dq["fieldConfig"]["overrides"]
            if item["matcher"] == {"id": "byName", "options": column}
        )
        mappings = next(
            item["value"] for item in verdict["properties"] if item["id"] == "mappings"
        )
        assert mappings[0]["options"]["QUERY ERROR"] == expected_error
        # DQ renders both warnings as normal-sized text. Overview uses colorMode none.
        assert mappings[0]["options"]["SOURCE TIMEOUT"] == {
            "text": "SOURCE TIMEOUT",
            "color": "text",
        }
        assert mappings[0]["options"]["SOURCE QUEUE"] == {
            "text": "SOURCE QUEUE",
            "color": "text",
        }
