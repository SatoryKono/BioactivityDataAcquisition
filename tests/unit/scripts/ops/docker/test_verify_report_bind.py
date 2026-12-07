# pyright: reportArgumentType=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict.
"""Unit tests for verify_report_bind operator script."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.ops.runtime.docker import verify_report_bind as mod

pytestmark = pytest.mark.unit

from bioetl.application.services.run_reports.paths import (
    REPORT_ROOT_MARKER_NAME,
    REPORT_ROOT_MARKER_VALUE,
    write_report_root_source_identity,
)
from bioetl.composition.observability_runtime import create_run_report_store


def _attest_reports(tmp_path: Path, *, source_id: str | None = None) -> str:
    expected = (
        source_id
        or mod._expected_runtime_environment(tmp_path)["BIOETL_RUNTIME_SOURCE_ID"]
    )
    write_report_root_source_identity(
        report_root=tmp_path / "reports" / "run-reports",
        source_id=expected,
        store=create_run_report_store(),
    )
    return expected


def test_security_guards_reject_remote_urls_and_shell_like_container_names() -> None:
    with pytest.raises(ValueError, match="non-local URL host"):
        mod._json_get("https://example.com/health/ready")
    with pytest.raises(ValueError, match="invalid Docker container name"):
        mod._docker_inspect_mounts("bioetl;touch-pwned")


def test_host_report_root_ignores_container_bioetl_report_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIOETL_REPORT_ROOT", "/app/reports/run-reports")
    monkeypatch.delenv("BIOETL_DASHBOARD_REPORT_ROOT", raising=False)
    root = mod._host_report_root(tmp_path)
    assert root == (tmp_path / "reports" / "run-reports").resolve()
    assert mod._looks_like_container_path("/app/reports/run-reports") is True
    assert (
        mod._looks_like_container_path(r"C:\Program Files\Git\app\reports\run-reports")
        is True
    )
    assert mod._looks_like_container_path(str(tmp_path / "reports")) is False


def test_host_report_root_follows_dashboard_report_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active_reports = tmp_path / "active-checkout" / "reports"
    monkeypatch.setenv("BIOETL_REPORT_ROOT", "/app/reports/run-reports")
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(active_reports))

    assert mod._host_report_root(tmp_path) == (active_reports / "run-reports").resolve()


def test_ready_timeout_with_live_up_is_warning_when_bind_aligned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, *, timeout: float = 5.0):
        if url.endswith("/health/live"):
            return {"status": "healthy"}
        return None

    monkeypatch.setattr(mod, "_json_get", fake_get)
    state = mod._VerificationState()
    mod._verify_ready_endpoint(
        state,
        ops_url="http://127.0.0.1:8000",
        expected_source_id="a" * 64,
        require_ops=True,
        bind_aligned=True,
    )
    assert state.ok is True
    assert any("timed out" in line for line in state.findings)

    state2 = mod._VerificationState()
    mod._verify_pipeline_endpoint(
        state2,
        ops_url="http://127.0.0.1:8000",
        pipeline="chembl_assay",
        expected_source_id="a" * 64,
        host_count=3,
        host_latest_run_id="run-a",
        require_ops=True,
        bind_aligned=True,
    )
    assert state2.ok is True
    assert any("timed out" in line for line in state2.findings)


def test_compose_host_bind_path_uses_drive_letter_forward_slashes(
    tmp_path: Path,
) -> None:
    from scripts.ops.runtime.docker.docker_runtime_preflight import (
        compose_host_bind_path,
        dashboard_source_environment,
    )

    reports = tmp_path / "reports"
    reports.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    path = compose_host_bind_path("reports", root=tmp_path)
    assert path.replace("\\", "/").endswith("/reports")
    assert "\\" not in path
    env = dashboard_source_environment(
        tmp_path,
        {
            "dashboard_data_plane": {
                "required_bind_mounts": {
                    "/app/data": {
                        "relative_source": "data",
                        "environment_name": "BIOETL_DASHBOARD_DATA_ROOT",
                    },
                    "/app/reports": {
                        "relative_source": "reports",
                        "environment_name": "BIOETL_DASHBOARD_REPORT_ROOT",
                    },
                },
                "source_identity": {
                    "schema_version": "bioetl-dashboard-source-v1",
                    "environment_name": "BIOETL_RUNTIME_SOURCE_ID",
                },
            }
        },
    )
    assert "\\" not in env["BIOETL_DASHBOARD_REPORT_ROOT"]
    assert env["BIOETL_DASHBOARD_REPORT_ROOT"].replace("\\", "/").endswith("/reports")


def test_docker_identity_inspect_prefers_env_and_records_label_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment_identity = "a" * 64
    label_identity = "b" * 64
    payload = json.dumps(
        {
            "environment": [
                "IGNORED=value",
                f"BIOETL_RUNTIME_SOURCE_ID={environment_identity}",
            ],
            "label": label_identity,
        }
    )
    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda *_args, **_kwargs: mod.subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=payload,
            stderr="",
        ),
    )

    resolution = mod._docker_inspect_source_identity("bioetl")

    assert resolution is not None
    assert resolution.value == environment_identity
    assert resolution.source == "container_environment"
    assert resolution.conflicts == ("container_label",)


def test_verify_host_marker_ok_without_ops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = tmp_path / "reports"
    run_reports = reports / "run-reports"
    run_reports.mkdir(parents=True)
    (reports / REPORT_ROOT_MARKER_NAME).write_text(
        REPORT_ROOT_MARKER_VALUE + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(reports))
    monkeypatch.setenv("BIOETL_REPORT_ROOT", str(run_reports))
    _attest_reports(tmp_path)
    monkeypatch.setattr(mod, "_docker_inspect_mounts", lambda _name: None)
    monkeypatch.setattr(mod, "_docker_inspect_source_identity", lambda _name: None)
    monkeypatch.setattr(mod, "_json_get", lambda _url, **_kw: None)
    rc = mod.verify(
        repo=tmp_path,
        ops_url="http://127.0.0.1:9",
        container="bioetl",
        pipeline=None,
        require_ops=False,
    )
    assert rc == 0


def test_verify_fails_when_marker_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = tmp_path / "reports"
    run_reports = reports / "run-reports"
    run_reports.mkdir(parents=True)
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(reports))
    monkeypatch.setenv("BIOETL_REPORT_ROOT", str(run_reports))
    monkeypatch.setattr(mod, "_docker_inspect_mounts", lambda _name: None)
    monkeypatch.setattr(mod, "_docker_inspect_source_identity", lambda _name: None)
    monkeypatch.setattr(mod, "_json_get", lambda _url, **_kw: None)
    rc = mod.verify(
        repo=tmp_path,
        ops_url="http://127.0.0.1:9",
        container="bioetl",
        pipeline=None,
        require_ops=False,
    )
    assert rc == 1


def test_verify_detects_bind_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = tmp_path / "reports"
    run_reports = reports / "run-reports"
    run_reports.mkdir(parents=True)
    (reports / REPORT_ROOT_MARKER_NAME).write_text(
        REPORT_ROOT_MARKER_VALUE + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(reports))
    monkeypatch.setenv("BIOETL_REPORT_ROOT", str(run_reports))
    expected_source_id = _attest_reports(tmp_path)
    monkeypatch.setattr(
        mod,
        "_docker_inspect_mounts",
        lambda _name: [
            {
                "Destination": "/app/reports",
                "Source": str(tmp_path / "stale-empty-reports"),
            }
        ],
    )
    monkeypatch.setattr(
        mod,
        "_docker_inspect_source_identity",
        lambda _name: expected_source_id,
    )
    monkeypatch.setattr(
        mod,
        "_json_get",
        lambda url, **_kw: (
            {
                "status": "unhealthy",
                "checks": {
                    "report_root": {
                        "status": "unhealthy",
                        "marker": "missing",
                        "message": "missing",
                        "source_identity_status": "unhealthy",
                    }
                },
            }
            if url.endswith("/health/ready")
            else {
                "status": "ok",
                "count": 0,
                "marker_status": "unhealthy",
                "source_identity_status": "unhealthy",
                "items": [],
            }
        ),
    )
    # Create one host report so empty ops count is a hard fail when pipeline set.
    pipeline_dir = run_reports / "pipeline" / "chembl_assay" / "run-a"
    pipeline_dir.mkdir(parents=True)
    (pipeline_dir / "pipeline-run-report.json").write_text(
        json.dumps(
            {
                "schema_version": "pipeline_run_report_v1",
                "identity": {
                    "run_id": "run-a",
                    "pipeline_name": "chembl_assay",
                    "status": "success",
                },
            }
        ),
        encoding="utf-8",
    )
    rc = mod.verify(
        repo=tmp_path,
        ops_url="http://127.0.0.1:8000",
        container="bioetl",
        pipeline="chembl_assay",
        require_ops=True,
    )
    assert rc == 1


def _seed_aligned_host_with_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> str:
    """Host marker + one chembl_assay report + matching docker mount/identity."""
    reports = tmp_path / "reports"
    run_reports = reports / "run-reports"
    target = (
        run_reports / "pipeline" / "chembl_assay" / "run-a" / "pipeline-run-report.json"
    )
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps(
            {
                "schema_version": "pipeline_run_report_v1",
                "identity": {
                    "run_id": "run-a",
                    "pipeline_name": "chembl_assay",
                    "status": "success",
                },
            }
        ),
        encoding="utf-8",
    )
    (reports / REPORT_ROOT_MARKER_NAME).write_text(
        REPORT_ROOT_MARKER_VALUE + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(reports))
    monkeypatch.setenv("BIOETL_REPORT_ROOT", str(run_reports))
    expected_source_id = _attest_reports(tmp_path)
    monkeypatch.setattr(
        mod,
        "_docker_inspect_mounts",
        lambda _name: [{"Destination": "/app/reports", "Source": str(reports)}],
    )
    monkeypatch.setattr(
        mod,
        "_docker_inspect_source_identity",
        lambda _name: expected_source_id,
    )
    return expected_source_id


def _aligned_list_ops_payload(
    expected_source_id: str,
    *,
    selected_run: dict[str, object] | None = None,
):
    def ops_payload(url: str, **_kwargs: object) -> dict[str, object]:
        if url.endswith("/health/ready"):
            return {
                "status": "healthy",
                "checks": {
                    "report_root": {
                        "status": "healthy",
                        "layout_status": "healthy",
                        "source_identity_status": "healthy",
                        "source_identity_actual": expected_source_id,
                    }
                },
            }
        if selected_run is not None and "selected-run-status" in url:
            query = parse_qs(urlsplit(url).query)
            assert query["require_exact_run"] == ["1"]
            assert query["run_id"] == ["run-a"]
            return selected_run
        return {
            "status": "ok",
            "count": 1,
            "marker_status": "healthy",
            "source_identity_status": "healthy",
            "source_identity_actual": expected_source_id,
            "items": [{"run_id": "run-a"}],
        }

    return ops_payload


def test_verify_accepts_exact_mount_identity_and_newest_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_source_id = _seed_aligned_host_with_run(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_json_get", _aligned_list_ops_payload(expected_source_id))

    assert (
        mod.verify(
            repo=tmp_path,
            ops_url="http://127.0.0.1:8000",
            container="bioetl",
            pipeline="chembl_assay",
            require_ops=True,
        )
        == 0
    )


@pytest.mark.parametrize(
    "container_path",
    [
        "E:/github/BioactivityDataAcquisition/reports",
        r"E:\github\BioactivityDataAcquisition\reports",
        "/run/desktop/mnt/host/e/github/BioactivityDataAcquisition/reports",
        "/host_mnt/e/github/BioactivityDataAcquisition/reports",
    ],
)
def test_paths_equivalent_normalizes_windows_wsl_and_desktop(
    container_path: str,
) -> None:
    assert mod._paths_equivalent(
        container_path,
        Path("/mnt/e/github/BioactivityDataAcquisition/reports"),
    )


@pytest.mark.parametrize("with_report", [False, True])
def test_verify_fails_foreign_source_even_when_report_counts_do_not_reveal_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    with_report: bool,
) -> None:
    reports = tmp_path / "reports"
    run_reports = reports / "run-reports"
    run_reports.mkdir(parents=True)
    (reports / REPORT_ROOT_MARKER_NAME).write_text(
        REPORT_ROOT_MARKER_VALUE + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("BIOETL_DASHBOARD_REPORT_ROOT", str(reports))
    monkeypatch.setenv("BIOETL_REPORT_ROOT", str(run_reports))
    expected_source_id = mod._expected_runtime_environment(tmp_path)[
        "BIOETL_RUNTIME_SOURCE_ID"
    ]
    foreign_source_id = "f" * 64
    _attest_reports(tmp_path, source_id=foreign_source_id)
    if with_report:
        target = (
            run_reports
            / "pipeline"
            / "chembl_assay"
            / "run-a"
            / "pipeline-run-report.json"
        )
        target.parent.mkdir(parents=True)
        target.write_text(
            json.dumps(
                {
                    "schema_version": "pipeline_run_report_v1",
                    "identity": {
                        "run_id": "run-a",
                        "pipeline_name": "chembl_assay",
                        "status": "success",
                    },
                }
            ),
            encoding="utf-8",
        )
    monkeypatch.setattr(
        mod,
        "_docker_inspect_mounts",
        lambda _name: [{"Destination": "/app/reports", "Source": str(reports)}],
    )
    monkeypatch.setattr(
        mod,
        "_docker_inspect_source_identity",
        lambda _name: foreign_source_id,
    )

    def ops_payload(url: str, **_kwargs: object) -> dict[str, object]:
        if url.endswith("/health/ready"):
            return {
                "status": "unhealthy",
                "checks": {
                    "report_root": {
                        "status": "unhealthy",
                        "layout_status": "healthy",
                        "source_identity_status": "unhealthy",
                        "source_identity_actual": foreign_source_id,
                    }
                },
            }
        return {
            "status": "ok",
            "count": int(with_report),
            "marker_status": "healthy",
            "source_identity_status": "unhealthy",
            "source_identity_actual": foreign_source_id,
            "items": [{"run_id": "run-a"}] if with_report else [],
        }

    monkeypatch.setattr(mod, "_json_get", ops_payload)

    rc = mod.verify(
        repo=tmp_path,
        ops_url="http://127.0.0.1:8000",
        container="bioetl",
        pipeline="chembl_assay",
        require_ops=True,
    )

    assert expected_source_id != foreign_source_id
    assert rc == 1


def test_host_pipeline_summary_reads_composed_store(tmp_path: Path) -> None:
    report = (
        tmp_path / "pipeline" / "chembl_activity" / "run-a" / "pipeline-run-report.json"
    )
    report.parent.mkdir(parents=True)
    report.write_text('{"identity": {"status": "success"}}', encoding="utf-8")
    state = mod._VerificationState()
    assert mod._host_pipeline_summary(
        state, pipeline="chembl_activity", host_root=tmp_path
    ) == (1, "run-a")
    assert state.ok


def _ready_selected_run_payload() -> dict[str, object]:
    """Shape matches load_selected_run_status / _present_status for READY runs."""
    return {
        "run_id": "run-a",
        "pipeline": "chembl_assay",
        "verdict": "OK",
        "evidence_completeness": "COMPLETE",
        "replay_readiness": [
            {
                "run_id": "run-a",
                "pipeline": "chembl_assay",
                "verdict": "READY",
                "domain_verdict": "exact_replay_ready",
                "blockers": "—",
                "unknown_checks": "—",
            }
        ],
        "replay_checks": [
            {
                "code": "pipeline_run_report_json",
                "result": "pass",
                "reason": "present",
            },
            {
                "code": "manifest_digest",
                "result": "pass",
                "reason": "matched",
            },
        ],
    }


def _readiness_row(payload: dict[str, object]) -> dict[str, object]:
    readiness = payload["replay_readiness"]
    assert isinstance(readiness, list) and readiness
    row = readiness[0]
    assert isinstance(row, dict)
    return row


def _apply_selected_run_mutation(payload: dict[str, object], spec: object) -> None:
    """Apply a compact mutation spec against the real selected-run-status contract.

    Spec forms (no Jules/CodeRabbit invented top-level fields):
    - ``("readiness", field, value)``
    - ``("top", field, value)``
    - ``("checks", code, result, reason)``  → single replay_checks row
    """
    if not isinstance(spec, tuple) or not spec:
        raise TypeError(f"unsupported mutation spec: {spec!r}")
    kind = spec[0]
    if kind == "readiness":
        _readiness_row(payload)[str(spec[1])] = spec[2]
        return
    if kind == "top":
        payload[str(spec[1])] = spec[2]
        return
    if kind == "checks":
        # Tip contract only: fail/unknown via replay_checks (not manifest_present etc.).
        payload["replay_checks"] = [
            {"code": str(spec[1]), "result": str(spec[2]), "reason": str(spec[3])}
        ]
        return
    raise TypeError(f"unsupported mutation kind: {kind!r}")


def _assert_run_id_verify_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    ops_get,
    require_ops: bool,
    fail_needle: str,
    pipeline: str | None = "chembl_assay",
) -> None:
    """Shared FAIL path for --run-id: verify() + direct endpoint findings."""
    monkeypatch.setattr(mod, "_json_get", ops_get)
    assert (
        mod.verify(
            repo=tmp_path,
            ops_url="http://127.0.0.1:8000",
            container="bioetl",
            pipeline=pipeline,
            require_ops=require_ops,
            run_id="run-a",
        )
        == 1
    )
    state = mod._VerificationState()
    mod._verify_run_id_endpoint(
        state,
        ops_url="http://127.0.0.1:8000",
        pipeline=pipeline,
        run_id="run-a",
        require_ops=require_ops,
        bind_aligned=True,
    )
    assert state.ok is False
    assert any(fail_needle in line for line in state.findings), state.findings


@pytest.mark.parametrize("run_id", ["run-a", "  run-a\t"])
def test_verify_run_id_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_id: str,
) -> None:
    expected_source_id = _seed_aligned_host_with_run(tmp_path, monkeypatch)
    monkeypatch.setattr(
        mod,
        "_json_get",
        _aligned_list_ops_payload(
            expected_source_id,
            selected_run=_ready_selected_run_payload(),
        ),
    )
    assert (
        mod.verify(
            repo=tmp_path,
            ops_url="http://127.0.0.1:8000",
            container="bioetl",
            pipeline="chembl_assay",
            require_ops=True,
            run_id=run_id,
        )
        == 0
    )


@pytest.mark.parametrize(
    ("mutation", "fail_needle"),
    [
        (("top", "run_id", "run-b"), "selected-run-status identity mismatch"),
        (("top", "pipeline", None), "selected-run-status identity mismatch"),
        (("readiness", "run_id", None), "replay_readiness identity mismatch"),
        (
            ("readiness", "pipeline", "chembl_target"),
            "replay_readiness identity mismatch",
        ),
        (("readiness", "verdict", "INSUFFICIENT"), "replay_readiness is not READY"),
        (
            ("top", "evidence_completeness", "INCOMPLETE"),
            "evidence_completeness is not COMPLETE",
        ),
        (("top", "replay_readiness", []), "no replay_readiness found"),
        (
            ("readiness", "domain_verdict", "blocked"),
            "domain_verdict is not exact_replay_ready",
        ),
        (
            ("checks", "manifest_not_recorded", "unknown", "manifest_not_recorded"),
            "missing manifest via replay_checks",
        ),
        (
            ("checks", "pipeline_run_report_json", "fail", "digest_mismatch"),
            "corrupt objects via replay_checks",
        ),
        (
            ("checks", "pipeline_run_report_md", "fail", "artifact_missing"),
            "missing location via replay_checks",
        ),
    ],
    ids=[
        "foreign_run",
        "missing_pipeline",
        "missing_readiness_run",
        "foreign_readiness_pipeline",
        "verdict",
        "evidence_completeness",
        "empty_replay_readiness",
        "domain_verdict",
        "manifest_via_replay_checks",
        "corrupt_via_replay_checks",
        "location_via_replay_checks",
    ],
)
def test_verify_run_id_negative_selected_run_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutation: tuple[object, ...],
    fail_needle: str,
) -> None:
    """One-field regressions against the real selected-run-status contract."""
    expected_source_id = _seed_aligned_host_with_run(tmp_path, monkeypatch)
    payload = _ready_selected_run_payload()
    _apply_selected_run_mutation(payload, mutation)
    _assert_run_id_verify_fails(
        tmp_path,
        monkeypatch,
        ops_get=_aligned_list_ops_payload(expected_source_id, selected_run=payload),
        require_ops=False,
        fail_needle=fail_needle,
    )


@pytest.mark.parametrize("require_ops", [False, True])
def test_verify_run_id_fails_when_endpoint_unreachable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    require_ops: bool,
) -> None:
    """Explicit --run-id fails closed when selected-run-status is unreachable."""
    expected_source_id = _seed_aligned_host_with_run(tmp_path, monkeypatch)

    def ops_get(url: str, **_kwargs: object) -> dict[str, object] | None:
        if "selected-run-status" in url:
            return None
        return _aligned_list_ops_payload(expected_source_id)(url)

    _assert_run_id_verify_fails(
        tmp_path,
        monkeypatch,
        ops_get=ops_get,
        require_ops=require_ops,
        fail_needle="selected-run-status endpoint unreachable",
    )


@pytest.mark.parametrize(
    ("pipeline", "run_id", "message"),
    [
        (None, "run-a", "--run-id requires --pipeline"),
        ("chembl_assay", "  ", "--run-id requires a concrete run ID"),
    ],
)
def test_verify_run_id_requires_concrete_selection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pipeline: str | None,
    run_id: str,
    message: str,
) -> None:
    _seed_aligned_host_with_run(tmp_path, monkeypatch)
    state = mod._VerificationState()
    mod._verify_run_id_endpoint(
        state,
        ops_url="http://127.0.0.1:8000",
        pipeline=pipeline,
        run_id=run_id,
        require_ops=False,
        bind_aligned=True,
    )
    assert state.ok is False
    assert any(message in line for line in state.findings)
