"""Regression coverage for isolated campaign reports and exact visibility."""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from bioetl.domain.control_plane.run_evidence_location import (
    build_run_evidence_location,
)
from bioetl.domain.run_reports.selected_status import build_snapshot
from bioetl.infrastructure.control_plane.file_evidence_location_store import (
    FileEvidenceLocationStore,
)

from scripts.ops.__main__ import main as ops_main
from scripts.ops.observability import campaign_report_visibility as visibility
from scripts.ops.observability import run_report_campaign as campaign
from scripts.ops.observability.campaign_report_artifacts import (
    RunReport,
    collect_reports,
    publish_reports,
    read_json,
)
from scripts.ops.observability.campaign_report_visibility import DashboardAccess

pytestmark = pytest.mark.unit

SOURCE_ID = "a" * 64
REVISION = "b" * 64
PIPELINE = RunReport("pipeline", "chembl_assay", "pipeline-id")
WORKFLOW = RunReport("workflow", "chembl_assay", "workflow-id")
QUERY = {
    "refId": "A",
    "url": "/ops/observability/pipeline-run-reports?view=recent&pipeline=${pipeline}"
    "&workflow=${workflow}&run_type=${run_type:csv}&run_id=${run_id}"
    "&lookup_run_id=${lookup_run_id:percentencode}",
}


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _stage(
    root: Path, *, relative_data_root: str = "batch", status: str = "success"
) -> None:
    payload = {
        "schema_version": "pipeline_run_report_v2",
        "identity": {
            "pipeline_name": PIPELINE.owner,
            "run_id": PIPELINE.run_id,
            "workflow_run_id": WORKFLOW.run_id,
            "status": status,
        },
    }
    snapshot = build_snapshot(payload)
    _write_json(
        root / PIPELINE.directory / "status-revisions" / f"{snapshot['revision']}.json",
        snapshot,
    )
    _write_json(
        root / PIPELINE.commit_file, {**payload, "selected_run_snapshot": snapshot}
    )
    _write_json(
        root / WORKFLOW.commit_file,
        {
            "schema_version": "workflow_run_report_v1",
            "identity": {
                "workflow_name": WORKFLOW.owner,
                "workflow_run_id": WORKFLOW.run_id,
                "status": status,
            },
            "execution": [
                {
                    "kind": "pipeline",
                    "pipeline_name": PIPELINE.owner,
                    "pipeline_run_id": PIPELINE.run_id,
                    "status": status,
                }
            ],
        },
    )
    for run in (PIPELINE, WORKFLOW):
        FileEvidenceLocationStore(root).register(
            build_run_evidence_location(
                kind=run.kind,
                owner=run.owner,
                run_id=run.run_id,
                runtime_source_id=SOURCE_ID,
                relative_data_root=relative_data_root,
                workflow_run_id=WORKFLOW.run_id if run == PIPELINE else None,
            )
        )


@pytest.fixture
def attempt(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(campaign, "_load_repo_environment", lambda: None)
    monkeypatch.delenv("BIOETL_DASHBOARD_REPORT_ROOT", raising=False)
    monkeypatch.delenv("BIOETL_DASHBOARD_DATA_ROOT", raising=False)
    target = tmp_path / "reports/run-reports"
    target.mkdir(parents=True)
    data = tmp_path / "data/batch"
    data.mkdir(parents=True)
    output = tmp_path / "reports/local/attempt"
    return output, data, target


@pytest.mark.parametrize(
    "mode_args", [(), ("--mode", "publish")], ids=["default", "explicit-publish"]
)
@pytest.mark.parametrize("etl_exit", [0, 82])
@pytest.mark.parametrize(
    "failure_phase", ["none", "preflight_timeout", "grafana_timeout", "grafana_missing"]
)
def test_campaign_retries_publication_for_original_run(
    monkeypatch, attempt, mode_args, failure_phase, etl_exit
):
    output, data, target = attempt
    status = "failed" if etl_exit else "success"
    retrying = False
    launch_count = 0

    def launch(cmd, *, env, cwd, check):
        nonlocal launch_count
        launch_count += 1
        assert cmd[1:] == ["-m", "scripts.ops.observability.run_report_campaign"]
        assert json.loads(env[campaign._CHILD_REQUEST]) == {
            "kind": "workflow",
            "owner": WORKFLOW.owner,
            "options": ["--limit", "1000"],
        }
        assert env["BIOETL_DASHBOARD_DATA_ROOT"] == str(data.parent)
        assert env["BIOETL_RUNTIME_SOURCE_ID"] == SOURCE_ID
        assert not (target / PIPELINE.commit_file).exists()
        _stage(Path(env["BIOETL_REPORT_ROOT"]), status=status)
        return CompletedProcess(cmd, etl_exit)

    def preflight(self, report_root):
        assert report_root == target
        if failure_phase == "preflight_timeout" and launch_count and not retrying:
            raise TimeoutError("post-execution preflight timed out")
        return SOURCE_ID, QUERY

    def request(self, path, *, grafana=False, body=None):
        if path.startswith("/ops/observability/workflow-run-report?"):
            return read_json(target / WORKFLOW.commit_file)
        if path.startswith("/ops/observability/pipeline-run-report?"):
            return read_json(target / PIPELINE.commit_file)
        if path.startswith("/ops/observability/pipeline-run-reports?"):
            assert parse_qs(urlsplit(path).query)["lookup_run_id"] == [PIPELINE.run_id]
            return {
                "index_state": "ok",
                "source_identity_actual": SOURCE_ID,
                "items": [
                    {
                        "pipeline": PIPELINE.owner,
                        "run_id": PIPELINE.run_id,
                        "report_state": "AVAILABLE",
                    }
                ]
                if (target / PIPELINE.commit_file).is_file()
                else [],
            }
        assert grafana and path == "/api/ds/query"
        assert "lookup_run_id=pipeline-id" in body["queries"][0]["url"]
        if failure_phase == "grafana_timeout" and not retrying:
            raise TimeoutError("Grafana exact-ID query timed out")
        states = [
            "MISSING"
            if failure_phase == "grafana_missing" and not retrying
            else "AVAILABLE",
            "AVAILABLE",
        ]
        return {
            "results": {
                "A": {
                    "frames": [
                        {
                            "schema": {
                                "fields": [
                                    {"name": "run_id"},
                                    {"name": "report_state"},
                                ]
                            },
                            "data": {
                                "values": [[PIPELINE.run_id, "another-run-id"], states]
                            },
                        }
                    ]
                }
            }
        }

    monkeypatch.setattr(campaign.subprocess, "run", launch)
    monkeypatch.setattr(DashboardAccess, "preflight", preflight)
    monkeypatch.setattr(DashboardAccess, "request", request)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("publish prompted"))
    assert ops_main(
        [
            "run-report-campaign",
            "run",
            "workflow",
            WORKFLOW.owner,
            *mode_args,
            "--data-root",
            str(data),
            "--output",
            str(output),
            "--",
            "--limit",
            "1000",
        ]
    ) == (etl_exit or int(failure_phase != "none"))
    receipt = read_json(output / campaign.RECEIPT)
    assert receipt["mode"] == "publish"
    assert receipt["execution_status"] == status
    assert receipt["exit_code"] == etl_exit
    staged_report = (output / "run-reports" / PIPELINE.commit_file).read_bytes()
    if failure_phase == "preflight_timeout":
        assert receipt["publication_status"] == "failed"
        assert "post-execution preflight timed out" in receipt["publication_error"]
        assert not (target / PIPELINE.commit_file).exists()
        assert not (target / WORKFLOW.commit_file).exists()
    elif failure_phase == "none":
        assert receipt["publication_status"] == "verified"
    else:
        assert receipt["publication_status"] == "published_unverified"
        assert receipt["missing_reports"] == [PIPELINE.label]
        assert (target / WORKFLOW.commit_file).is_file()
        assert (target / PIPELINE.commit_file).read_bytes() == staged_report
        if failure_phase == "grafana_timeout":
            assert receipt["visibility_errors"] == {PIPELINE.label: "TimeoutError"}

    retrying = True
    assert ops_main(["run-report-campaign", "publish", "--output", str(output)]) == 0
    assert launch_count == 1
    assert (target / PIPELINE.commit_file).read_bytes() == staged_report
    assert list(target.glob("pipeline/*/*/pipeline-run-report.json")) == [
        target / PIPELINE.commit_file
    ]
    verified = read_json(output / campaign.RECEIPT)
    assert (verified["execution_status"], verified["exit_code"]) == (status, etl_exit)
    assert verified["publication_status"] == "verified"
    assert verified["missing_reports"] == []
    assert set(verified["expected_reports"]) == {PIPELINE.label, WORKFLOW.label}


@pytest.mark.parametrize(("external_mount", "answer"), [(False, "y"), (True, " YES ")])
def test_isolated_mode_does_not_contact_dashboard_or_publish(
    monkeypatch, attempt, capsys, external_mount, answer
):
    output, data, target = attempt
    alias = data.parent
    if external_mount:
        alias = campaign.REPO_ROOT.parent / "external-data"
        target = campaign.REPO_ROOT.parent / "external-reports/run-reports"
    monkeypatch.setenv("BIOETL_DASHBOARD_DATA_ROOT", str(alias))
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(target.parent))
    monkeypatch.setitem(campaign.sys.modules, "filelock", None)
    monkeypatch.setattr(campaign.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    answers = iter([answer])

    def confirm(*_args):
        prompt = capsys.readouterr()
        assert prompt.err.count("[y/N]") == 1
        assert "[y/N]" not in prompt.out
        return next(answers)

    def launch(cmd, *, env, cwd, check):
        catalog = Path(env["BIOETL_DASHBOARD_DATA_ROOT"])
        assert catalog == data
        assert json.loads(env[campaign._CHILD_REQUEST]) == {
            "kind": "pipeline",
            "owner": PIPELINE.owner,
            "options": ["--yes"],
        }
        _write_json(
            catalog / "output/control/run_manifest/local-only.json", {"local": True}
        )
        _stage(Path(env["BIOETL_REPORT_ROOT"]))
        return CompletedProcess(cmd, 0)

    monkeypatch.setattr(campaign.subprocess, "run", launch)
    monkeypatch.setattr(
        DashboardAccess, "request", lambda *_a, **_kw: pytest.fail("isolated request")
    )
    monkeypatch.setattr("builtins.input", confirm)
    assert (
        ops_main(
            [
                "run-report-campaign",
                "run",
                "pipeline",
                PIPELINE.owner,
                "--mode",
                "isolated",
                "--data-root",
                str(data),
                "--output",
                str(output),
                "--",
                "--yes",
            ]
        )
        == 0
    )
    assert (output / "run-reports" / PIPELINE.commit_file).exists()
    assert not (target / PIPELINE.commit_file).exists()
    assert not (alias / "output/control/run_manifest/local-only.json").exists()
    assert read_json(output / campaign.RECEIPT)["publication_status"] == "not_requested"


@pytest.mark.parametrize(
    ("has_tty", "answer", "exit_code"),
    [
        pytest.param(False, "yes", 1, id="piped-yes"),
        pytest.param(None, "yes", 1, id="no-stdin"),
        pytest.param(True, "", 1, id="empty"),
        pytest.param(True, "no", 1, id="declined"),
        pytest.param(True, "unknown", 1, id="unrecognized"),
        pytest.param(True, EOFError, 1, id="eof"),
        pytest.param(True, KeyboardInterrupt, 130, id="interrupt"),
    ],
)
def test_isolated_refusal_stops_before_side_effects(
    monkeypatch, attempt, capsys, has_tty, answer, exit_code
):
    output, data, target = attempt
    stdin = None if has_tty is None else SimpleNamespace(isatty=lambda: has_tty)
    monkeypatch.setattr(campaign.sys, "stdin", stdin)

    def read_answer(*_):
        assert has_tty
        if isinstance(answer, type):
            raise answer
        return answer

    def unexpected(*_a, **_kw):
        pytest.fail("refused attempt performed a side effect")

    monkeypatch.setattr("builtins.input", read_answer)
    monkeypatch.setattr(campaign, "_load_repo_environment", unexpected)
    monkeypatch.setattr(DashboardAccess, "request", unexpected)
    monkeypatch.setattr(campaign.subprocess, "run", unexpected)
    assert (
        ops_main(
            [
                "run-report-campaign",
                "run",
                "pipeline",
                PIPELINE.owner,
                "--mode",
                "isolated",
                "--data-root",
                str(data),
                "--output",
                str(output),
                "--",
                "--yes",
            ]
        )
        == exit_code
    )
    message = capsys.readouterr().err
    assert message
    assert message.count("[y/N]") == int(bool(has_tty))
    assert not output.exists()
    assert list(target.iterdir()) == []


def test_default_publish_without_filelock_stops_before_preflight(
    monkeypatch, attempt, capsys
):
    output, data, _ = attempt
    monkeypatch.setitem(campaign.sys.modules, "filelock", None)
    monkeypatch.setattr(
        DashboardAccess, "preflight", lambda *_a: pytest.fail("preflight")
    )
    monkeypatch.setattr(
        campaign.subprocess, "run", lambda *_a, **_kw: pytest.fail("launch")
    )
    assert (
        ops_main(
            [
                "run-report-campaign",
                "run",
                "pipeline",
                PIPELINE.owner,
                "--data-root",
                str(data),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert "filelock" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize(
    "args", [("--help",), ("run-report-campaign", "run", "--help")]
)
def test_campaign_help_describes_publish_default(monkeypatch, capsys, args):
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("help prompted"))
    monkeypatch.setattr(
        campaign, "_load_repo_environment", lambda: pytest.fail("help loaded dotenv")
    )
    assert ops_main(list(args)) == 0
    help_text = capsys.readouterr().out.lower()
    assert "isolated" in help_text
    assert "publish" in help_text
    assert "default" in help_text


def test_unhealthy_target_stops_before_bioetl_launch(monkeypatch, attempt, capsys):
    output, data, _ = attempt
    monkeypatch.setattr(
        campaign.subprocess, "run", lambda *_a, **_kw: pytest.fail("launch")
    )
    monkeypatch.setattr(DashboardAccess, "request", lambda *_a, **_kw: {"checks": {}})
    assert (
        ops_main(
            [
                "run-report-campaign",
                "run",
                "workflow",
                WORKFLOW.owner,
                "--data-root",
                str(data),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert "source identity is unhealthy" in capsys.readouterr().err
    assert not output.exists()


def test_publish_rejects_foreign_locator_and_conflicting_run(tmp_path):
    source = tmp_path / "isolated"
    target = tmp_path / "shared"
    target.mkdir()
    _stage(source)
    reports = collect_reports(source, kind="workflow", owner=WORKFLOW.owner)
    with pytest.raises(ValueError, match="does not bind"):
        publish_reports(
            source, target, reports, source_id=SOURCE_ID, relative_data_root="other"
        )
    assert not (target / PIPELINE.commit_file).exists()
    _write_json(target / PIPELINE.commit_file, {"existing": True})
    with pytest.raises(ValueError, match="conflicts"):
        publish_reports(
            source, target, reports, source_id=SOURCE_ID, relative_data_root="batch"
        )
    assert read_json(target / PIPELINE.commit_file) == {"existing": True}
    assert not (target / WORKFLOW.commit_file).exists()


def test_linked_checkout_retry_is_bounded_to_its_primary_workspace(
    tmp_path, monkeypatch
):
    primary = tmp_path / "primary"
    metadata = primary / ".git"
    metadata.mkdir(parents=True)
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / ".git").write_text("gitdir: " + str(metadata / "worktrees" / "linked"))
    monkeypatch.setattr(campaign, "REPO_ROOT", linked)

    def locate_git(cmd, *, cwd, **kwargs):
        assert cwd == linked
        assert cmd == ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"]
        return CompletedProcess(cmd, 0, stdout=str(metadata))

    monkeypatch.setattr(campaign.subprocess, "run", locate_git)
    assert campaign._retry_workspace(linked / "attempt") == linked
    output = primary / "reports" / "attempt"
    assert campaign._inside(output, campaign._retry_workspace(output)) == output
    foreign = tmp_path / "foreign" / "attempt"
    with pytest.raises(ValueError, match="inside"):
        campaign._inside(foreign, campaign._retry_workspace(foreign))


@pytest.mark.parametrize(
    ("child_status", "outcome"), [("dry_run", "success"), ("shutdown", "failed")]
)
def test_child_report_retains_its_original_status(tmp_path, child_status, outcome):
    _stage(tmp_path, status=child_status)
    workflow = read_json(tmp_path / WORKFLOW.commit_file)
    workflow["identity"]["status"] = outcome
    workflow["execution"][0]["status"] = outcome
    _write_json(tmp_path / WORKFLOW.commit_file, workflow)
    reports = collect_reports(
        tmp_path, kind="workflow", owner=WORKFLOW.owner, execution_status=outcome
    )
    assert reports[PIPELINE]["identity"]["status"] == child_status


def test_failed_step_before_child_allocation_can_publish_workflow_report(tmp_path):
    _write_json(
        tmp_path / WORKFLOW.commit_file,
        {
            "schema_version": "workflow_run_report_v1",
            "identity": {
                "workflow_name": WORKFLOW.owner,
                "workflow_run_id": WORKFLOW.run_id,
                "status": "failed",
            },
            "execution": [
                {
                    "kind": "pipeline",
                    "pipeline_name": PIPELINE.owner,
                    "status": "failed",
                    "pipeline_run_id": None,
                }
            ],
        },
    )
    assert set(
        collect_reports(
            tmp_path, kind="workflow", owner=WORKFLOW.owner, execution_status="failed"
        )
    ) == {WORKFLOW}


@pytest.mark.parametrize(
    ("workflow_run_id", "step_id", "matches"),
    [
        (WORKFLOW.run_id, "ingest", True),
        ("another-run", "ingest", False),
        (WORKFLOW.run_id, "another-step", False),
    ],
)
def test_failed_step_can_publish_its_bound_child_without_child_run_id(
    tmp_path, workflow_run_id, step_id, matches
):
    _stage(tmp_path, status="failed")
    workflow = read_json(tmp_path / WORKFLOW.commit_file)
    step = workflow["execution"][0]
    step["step_id"] = "ingest"
    del step["pipeline_run_id"]
    _write_json(tmp_path / WORKFLOW.commit_file, workflow)
    child = read_json(tmp_path / PIPELINE.commit_file)
    child["identity"].update(workflow_run_id=workflow_run_id, workflow_step_id=step_id)
    _write_json(tmp_path / PIPELINE.commit_file, child)

    if matches:
        reports = collect_reports(
            tmp_path, kind="workflow", owner=WORKFLOW.owner, execution_status="failed"
        )
        assert set(reports) == {WORKFLOW, PIPELINE}
    else:
        with pytest.raises(ValueError, match="Unrelated reports"):
            collect_reports(
                tmp_path,
                kind="workflow",
                owner=WORKFLOW.owner,
                execution_status="failed",
            )


def test_failed_receipt_cannot_publish_a_successful_report(tmp_path):
    _stage(tmp_path)
    with pytest.raises(ValueError, match="differs from execution outcome"):
        collect_reports(
            tmp_path, kind="workflow", owner=WORKFLOW.owner, execution_status="failed"
        )


def test_failed_workflow_rejects_unrelated_staged_reports(tmp_path):
    _stage(tmp_path, status="failed")
    extra = RunReport("pipeline", "other", "extra")
    _write_json(
        tmp_path / extra.commit_file,
        {
            "schema_version": "pipeline_run_report_v1",
            "identity": {
                "pipeline_name": "other",
                "run_id": "extra",
                "status": "failed",
            },
        },
    )
    with pytest.raises(ValueError, match="Unrelated reports"):
        collect_reports(
            tmp_path, kind="workflow", owner=WORKFLOW.owner, execution_status="failed"
        )


def test_missing_child_prevents_publication(tmp_path):
    _stage(tmp_path)
    (tmp_path / PIPELINE.commit_file).unlink()
    with pytest.raises(ValueError, match="Missing or unbound child"):
        collect_reports(tmp_path, kind="workflow", owner=WORKFLOW.owner)


def test_missing_referenced_markdown_leaves_index_empty(tmp_path):
    source = tmp_path / "isolated"
    target = tmp_path / "shared"
    target.mkdir()
    _stage(source)
    report = source / PIPELINE.commit_file
    payload = read_json(report)
    payload["artifacts"] = [{"kind": "pipeline_run_report_md", "sha256": REVISION}]
    _write_json(report, payload)
    reports = collect_reports(source, kind="workflow", owner=WORKFLOW.owner)
    with pytest.raises(ValueError, match="Referenced Markdown report is missing"):
        publish_reports(
            source, target, reports, source_id=SOURCE_ID, relative_data_root="batch"
        )
    assert not (target / PIPELINE.commit_file).exists()


def test_child_dispatches_validated_options_to_bioetl(monkeypatch):
    request = {
        "kind": "pipeline",
        "owner": PIPELINE.owner,
        "options": ["--limit", "1000"],
    }
    monkeypatch.setenv(campaign._CHILD_REQUEST, json.dumps(request))
    monkeypatch.setattr(campaign.sys, "argv", [])

    def launch(module, *, run_name, alter_sys):
        assert module == "bioetl" and run_name == "__main__" and alter_sys
        assert campaign.sys.argv == [
            "bioetl",
            "run",
            "--pipeline",
            PIPELINE.owner,
            "--limit",
            "1000",
        ]

    monkeypatch.setattr(campaign.runpy, "run_module", launch)
    campaign._launch_child()


def test_campaign_options_cannot_override_selected_pipeline():
    with pytest.raises(ValueError, match="cannot override the selected owner"):
        campaign._bioetl_arguments(
            "pipeline", PIPELINE.owner, ["--pipeline=chembl_target"]
        )


@pytest.mark.parametrize("state", ["MISSING", "AVAILABLE"])
def test_catalog_match_alone_does_not_verify_publication(monkeypatch, state):
    def request(self, path, **kwargs):
        if path.startswith("/ops/observability/pipeline-run-report?"):
            if state == "AVAILABLE":
                return {"status": "not_found"}
            return {
                "identity": {"pipeline_name": PIPELINE.owner, "run_id": PIPELINE.run_id}
            }
        if path.startswith("/ops/observability/pipeline-run-reports?"):
            return {
                "index_state": "ok",
                "source_identity_actual": SOURCE_ID,
                "items": [
                    {
                        "pipeline": PIPELINE.owner,
                        "run_id": PIPELINE.run_id,
                        "report_state": state,
                    }
                ],
            }
        pytest.fail(f"Unexpected query: {path}")

    monkeypatch.setattr(DashboardAccess, "request", request)
    assert (
        DashboardAccess("", "", 1).visible(PIPELINE, source_id=SOURCE_ID, query=QUERY)
        is False
    )


@pytest.mark.parametrize("status", [200, 502])
@pytest.mark.parametrize("percentencode", [False, True])
def test_preflight_queries_grafana_before_launch(
    monkeypatch, attempt, status, percentencode
):
    output, data, _ = attempt
    panel_query = QUERY.copy()
    if percentencode:
        for name in ("pipeline", "workflow", "run_id"):
            panel_query["url"] = panel_query["url"].replace(
                "${" + name + "}", "${" + name + ":percentencode}"
            )
    ready = {
        "status": "healthy",
        "source_identity_state": "aligned",
        "source_identity_actual": SOURCE_ID,
        "source_identity_expected": SOURCE_ID,
    }
    monkeypatch.setattr(visibility, "inspect_report_root_marker", lambda **_: ready)
    monkeypatch.setattr(
        visibility, "inspect_report_root_source_identity", lambda **_: ready
    )

    def request(self, path, *, grafana=False, body=None):
        if path == "/health/ready":
            return {"checks": {"report_root": ready}}
        if path.startswith("/api/dashboards/uid/"):
            return {
                "dashboard": {
                    "panels": [
                        {
                            "id": 3010,
                            "datasource": {"uid": "bioetl-ops-http"},
                            "targets": [panel_query],
                        }
                    ]
                }
            }
        assert grafana and path == "/api/ds/query"
        params = parse_qs(
            urlsplit(body["queries"][0]["url"]).query, keep_blank_values=True
        )
        assert params["lookup_run_id"] == [""]
        assert params["pipeline"] == [".*"]
        assert params["workflow"] == [".*"]
        assert params["run_id"] == ["-"]
        return {"results": {"A": {"status": status, "frames": []}}}

    monkeypatch.setattr(DashboardAccess, "request", request)
    if status == 200:
        assert DashboardAccess("", "", 1).preflight(attempt[2])[0] == SOURCE_ID
    else:
        monkeypatch.setattr(
            campaign.subprocess, "run", lambda *_, **__: pytest.fail("launch")
        )
        assert (
            campaign.main(
                [
                    "run",
                    "pipeline",
                    PIPELINE.owner,
                    "--mode",
                    "publish",
                    "--data-root",
                    str(data),
                    "--output",
                    str(output),
                ]
            )
            == 1
        )
        assert not output.exists()


def test_later_locator_conflict_leaves_earlier_report_unpublished(tmp_path):
    source = tmp_path / "isolated"
    target = tmp_path / "shared"
    target.mkdir()
    _stage(source)
    FileEvidenceLocationStore(target).register(
        build_run_evidence_location(
            kind=WORKFLOW.kind,
            owner=WORKFLOW.owner,
            run_id=WORKFLOW.run_id,
            runtime_source_id=SOURCE_ID,
            relative_data_root="other",
        )
    )
    reports = collect_reports(source, kind="workflow", owner=WORKFLOW.owner)
    with pytest.raises(ValueError, match="locator conflicts"):
        publish_reports(
            source, target, reports, source_id=SOURCE_ID, relative_data_root="batch"
        )
    assert not (target / PIPELINE.commit_file).exists()


def test_tampered_copies_of_status_revision_are_rejected(tmp_path):
    source = tmp_path / "isolated"
    target = tmp_path / "shared"
    target.mkdir()
    _stage(source)
    report = read_json(source / PIPELINE.commit_file)
    snapshot = report["selected_run_snapshot"]
    snapshot["assessment"]["verdict"] = "tampered"
    _write_json(source / PIPELINE.commit_file, report)
    _write_json(
        source
        / PIPELINE.directory
        / "status-revisions"
        / f"{snapshot['revision']}.json",
        snapshot,
    )
    reports = collect_reports(source, kind="workflow", owner=WORKFLOW.owner)
    with pytest.raises(ValueError, match="Invalid committed status snapshot"):
        publish_reports(
            source, target, reports, source_id=SOURCE_ID, relative_data_root="batch"
        )
    assert not (target / PIPELINE.commit_file).exists()


def test_grafana_http_outside_loopback_stops_before_reading_credentials(monkeypatch):
    monkeypatch.setattr(
        visibility, "resolve_grafana_password", lambda: pytest.fail("credentials")
    )
    access = DashboardAccess(
        "http://127.0.0.1:8000", "http://host.docker.internal:3000", 1
    )
    with pytest.raises(ValueError, match="HTTPS outside loopback"):
        access.request("/api/ds/query", grafana=True)


def test_forwarded_pipeline_override_is_rejected_before_launch(monkeypatch, attempt):
    output, data, _ = attempt
    monkeypatch.setattr(
        campaign.subprocess, "run", lambda *_a, **_kw: pytest.fail("launch")
    )
    with pytest.raises(SystemExit) as error:
        campaign.main(
            [
                "run",
                "pipeline",
                PIPELINE.owner,
                "--mode",
                "isolated",
                "--data-root",
                str(data),
                "--output",
                str(output),
                "--",
                "--pipeline=other_pipeline",
            ]
        )
    assert error.value.code == 2
    assert not output.exists()


@pytest.mark.parametrize("host", ["grafana", "host.docker.internal", "dev.localhost"])
def test_grafana_rejects_cleartext_outside_loopback(monkeypatch, host):
    monkeypatch.setattr(
        visibility.urllib.request,
        "build_opener",
        lambda *_: pytest.fail("network request"),
    )
    access = DashboardAccess("http://127.0.0.1:8000", f"http://{host}:3000", 10)
    with pytest.raises(ValueError, match="requires HTTPS outside loopback"):
        access.request("/api/dashboards", grafana=True)


@pytest.mark.parametrize(
    "grafana_url",
    [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://[::1]:3000",
        "https://grafana:3000",
    ],
)
def test_grafana_auth_uses_https_or_loopback(monkeypatch, grafana_url):
    class Opener:
        def open(self, request, *, timeout):
            assert request.full_url == f"{grafana_url}/api/dashboards"
            assert request.get_header("Authorization") == "Basic test-only"
            assert timeout == 10
            return BytesIO(b'{"healthy": true}')

    monkeypatch.setattr(visibility, "resolve_grafana_password", lambda: "test-password")
    monkeypatch.setattr(visibility, "_auth_header", lambda *_: "Basic test-only")
    monkeypatch.setattr(visibility.urllib.request, "build_opener", lambda *_: Opener())
    access = DashboardAccess("http://127.0.0.1:8000", grafana_url, 10)
    assert access.request("/api/dashboards", grafana=True) == {"healthy": True}


def _with_replay(root):
    _stage(root)
    payload = read_json(root / PIPELINE.commit_file)
    del payload["selected_run_snapshot"]
    payload["artifacts"] = []
    for name, kind in (
        ("parent.json", "composite_exact_replay"),
        ("verification/verification.json", "composite_replay_object"),
        ("inputs/rows.arrow", "composite_replay_object"),
    ):
        ref = "replay/" + name
        path = root / PIPELINE.directory / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        payload["artifacts"].append(
            {
                "ref": ref,
                "kind": kind,
                "sha256": hashlib.sha256(name.encode()).hexdigest(),
            }
        )
    snapshot = build_snapshot(payload)
    payload["selected_run_snapshot"] = snapshot
    _write_json(
        root / PIPELINE.directory / "status-revisions" / f"{snapshot['revision']}.json",
        snapshot,
    )
    _write_json(root / PIPELINE.commit_file, payload)
    return payload


def test_replay_published_and_repaired_without_replacing_report(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    payload = _with_replay(source)

    def publish():
        publish_reports(
            source,
            target,
            {PIPELINE: payload},
            source_id=SOURCE_ID,
            relative_data_root="batch",
        )

    publish()
    dest = target / PIPELINE.directory
    commit = (target / PIPELINE.commit_file).read_bytes()
    assert (dest / "replay/inputs/rows.arrow").read_bytes() == b"inputs/rows.arrow"
    (dest / "replay").rename(tmp_path / "first-replay")
    publish()
    publish()
    assert (dest / "replay/parent.json").read_bytes() == b"parent.json"
    assert (target / PIPELINE.commit_file).read_bytes() == commit
    (dest / "replay/parent.json").write_bytes(b"conflict")
    with pytest.raises(ValueError, match="digest differs"):
        publish()
    assert (dest / "replay/parent.json").read_bytes() == b"conflict"


def test_replay_digest_failure_never_commits(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    payload = _with_replay(source)
    (source / PIPELINE.directory / "replay/inputs/rows.arrow").write_bytes(b"bad")
    with pytest.raises(ValueError, match="digest differs"):
        publish_reports(
            source,
            target,
            {PIPELINE: payload},
            source_id=SOURCE_ID,
            relative_data_root="batch",
        )
    assert not (target / PIPELINE.directory).exists()


@pytest.mark.parametrize(
    "ref",
    [
        "replay/../x",
        "replay//x",
        "replay/.env",
        "/tmp/x",
        "replay/C:/x",
        "replay/NUL.json",
        "replay/aux",
    ],
)
def test_invalid_replay_path(ref):
    from scripts.ops.observability.campaign_report_artifacts import replay_inventory

    with pytest.raises(ValueError, match="Invalid replay"):
        replay_inventory(
            {
                "artifacts": [
                    {"ref": ref, "kind": "composite_replay_object", "sha256": "0" * 64}
                ]
            }
        )


def test_replay_rejects_duplicate_or_incomplete_inventory(tmp_path):
    from scripts.ops.observability.campaign_report_artifacts import replay_inventory

    payload = _with_replay(tmp_path)
    artifacts = payload["artifacts"]
    with pytest.raises(ValueError, match="duplicate replay"):
        replay_inventory({"artifacts": [*artifacts, artifacts[0]]})
    for missing in ("replay/parent.json", "replay/verification/verification.json"):
        with pytest.raises(ValueError, match="Missing replay"):
            replay_inventory(
                {"artifacts": [a for a in artifacts if a["ref"] != missing]}
            )
