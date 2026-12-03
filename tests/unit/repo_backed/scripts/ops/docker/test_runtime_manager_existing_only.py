"""Existing-only lifecycle commands must stay bound to inspected container IDs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from scripts.ops.runtime.docker import runtime_manager

pytestmark = pytest.mark.repo_backed

_RENDERER_ID = "e" * 64
_GRAFANA_ID = "c" * 64
_PROMETHEUS_ID = "a" * 64
_PUSHGATEWAY_ID = "b" * 64


class DockerStub:
    """Record commands and reject any Docker operation outside the test contract."""

    def __init__(self) -> None:
        self.spec = runtime_manager.resolve_stack(
            runtime_manager.DEFAULT_CONTRACT, "monitoring"
        )
        self.commands: list[list[str]] = []
        self.containers = {
            _PROMETHEUS_ID: self.container(_PROMETHEUS_ID, "prometheus"),
            _PUSHGATEWAY_ID: self.container(_PUSHGATEWAY_ID, "pushgateway"),
            _GRAFANA_ID: self.container(_GRAFANA_ID, "grafana", "exited"),
            _RENDERER_ID: self.container(_RENDERER_ID, "renderer", "exited"),
        }
        self.fail_start = False
        self.restart_count_after_action = 0
        self.change_identity_after_start = False

    def container(
        self, container_id: str, service: str, status: str = "running"
    ) -> dict[str, Any]:
        return {
            "id": container_id,
            "labels": {
                "com.docker.compose.project": self.spec.project,
                "com.docker.compose.service": service,
                "com.docker.compose.oneoff": "False",
                "com.docker.compose.project.working_dir": str(
                    self.spec.compose_file.parent
                ),
                "com.docker.compose.project.config_files": str(self.spec.compose_file),
            },
            "state": {"Status": status, "Health": {"Status": "healthy"}},
            "restart_count": 0,
            "image": self.spec.expected_images[service],
        }

    def __call__(
        self, cmd: Sequence[str], _cwd: Path, timeout: float
    ) -> runtime_manager.CommandResult:
        command = list(cmd)
        self.commands.append(command)
        assert timeout > 0
        if command == ["docker", "context", "show"]:
            return runtime_manager.CommandResult(command, 0, "desktop-linux\n")
        assert command[:4] == ["docker", "--context", "desktop-linux", "container"]
        operation = command[4]
        if operation == "ls":
            assert command[5:] == [
                "--all",
                "--no-trunc",
                "--filter",
                f"label=com.docker.compose.project={self.spec.project}",
                "--format",
                "{{.ID}}",
            ]
            return runtime_manager.CommandResult(command, 0, "\n".join(self.containers))
        container_id = command[-1]
        if operation == "inspect":
            payload = self.containers[container_id]
            return runtime_manager.CommandResult(command, 0, json.dumps(payload))
        assert operation in {"start", "restart"}
        assert len(command) == 6
        if self.fail_start:
            return runtime_manager.CommandResult(command, 1)
        self.containers[container_id]["state"] = {
            "Status": "running",
            "Health": {"Status": "healthy"},
        }
        self.containers[container_id]["restart_count"] = self.restart_count_after_action
        if self.change_identity_after_start:
            self.containers[container_id]["id"] = "f" * 64
        return runtime_manager.CommandResult(command, 0)

    @property
    def mutations(self) -> list[list[str]]:
        return [
            command[4:]
            for command in self.commands
            if command[4:5] in (["start"], ["restart"])
        ]


@pytest.fixture
def docker(monkeypatch: pytest.MonkeyPatch) -> DockerStub:
    monkeypatch.delenv("DOCKER_HOST", raising=False)

    def fail_default_route(*_args: object, **_kwargs: object) -> None:
        pytest.fail("existing-only invoked a default lifecycle mutation")

    for name in (
        "start_or_recover",
        "_materialize_report_source_identity",
        "_post_start_report_bind_gate",
        "_post_start_grafana_bootstrap_gate",
        "_post_start_grafana_ops_cutover",
        "_dashboard_runtime_environment",
    ):
        monkeypatch.setattr(runtime_manager, name, fail_default_route)
    return DockerStub()


def _run(action: str, tmp_path: Path, docker: DockerStub) -> tuple[int, dict[str, Any]]:
    result = runtime_manager.main(
        [
            action,
            "--stack",
            "monitoring",
            "--existing-only",
            "--report-dir",
            str(tmp_path),
            "--stabilization-seconds",
            "0",
        ],
        runner=docker,
    )
    report = json.loads(
        (tmp_path / "docker-runtime-monitoring-existing-only.json").read_text(
            encoding="utf-8"
        )
    )
    return result, report


def test_start_verifies_all_existing_ids_before_starting_one(
    tmp_path: Path, docker: DockerStub
) -> None:
    result, report = _run("start", tmp_path, docker)

    assert result == 0
    assert report["context"] == "desktop-linux"
    assert report["mode"] == "existing-only"
    assert docker.mutations == [["start", _GRAFANA_ID]]
    start = docker.commands.index(
        ["docker", "--context", "desktop-linux", "container", "start", _GRAFANA_ID]
    )
    assert {
        command[-1]
        for command in docker.commands[:start]
        if command[4:5] == ["inspect"]
    } == set(docker.containers)
    assert {service["container_id"] for service in report["services"]} == {
        _GRAFANA_ID,
        _PROMETHEUS_ID,
        _PUSHGATEWAY_ID,
    }


def test_recover_restarts_only_unhealthy_running_service(
    tmp_path: Path, docker: DockerStub
) -> None:
    docker.containers[_GRAFANA_ID]["state"] = {
        "Status": "running",
        "Health": {"Status": "unhealthy"},
    }
    del docker.containers[_RENDERER_ID]

    result, report = _run("recover", tmp_path, docker)

    assert result == 0
    assert report["ok"]
    assert docker.mutations == [["restart", _GRAFANA_ID]]


@pytest.mark.parametrize("automatic_restarts", [0, 1])
def test_existing_start_checks_only_new_automatic_restarts(
    automatic_restarts: int,
    tmp_path: Path,
    docker: DockerStub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docker.containers[_GRAFANA_ID]["restart_count"] = 3
    docker.containers[_PROMETHEUS_ID]["restart_count"] = 2
    docker.restart_count_after_action = automatic_restarts
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(runtime_manager.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(runtime_manager.time, "sleep", sleep)
    result, report = _run("start", tmp_path, docker)
    assert docker.mutations == [["start", _GRAFANA_ID]]
    if automatic_restarts:
        assert result == 1
        assert report["ok"] is False
    else:
        assert result == 0
        assert report["ok"]


@pytest.mark.parametrize(
    ("problem", "expected_error"),
    [
        ("missing", "Missing required containers: prometheus"),
        ("duplicate", "Multiple containers for prometheus"),
        ("short_id", "Docker did not return full container IDs"),
        ("wrong_id", "Container ID mismatch"),
        ("foreign_project", "Compose project mismatch"),
        ("stale_mount", "Compose origin mismatch for prometheus"),
        ("unknown_origin", "Compose origin mismatch for prometheus"),
        ("unverified_image", "Image identity mismatch for prometheus"),
        ("oneoff", "Missing required containers: prometheus"),
    ],
)
def test_preflight_blocks_before_any_mutation(
    problem: str, expected_error: str, tmp_path: Path, docker: DockerStub
) -> None:
    prometheus = docker.containers[_PROMETHEUS_ID]
    labels = prometheus["labels"]
    other_id = "d" * 64
    if problem == "missing":
        del docker.containers[_PROMETHEUS_ID]
    elif problem == "duplicate":
        docker.containers[other_id] = docker.container(other_id, "prometheus")
    elif problem == "short_id":
        docker.containers[_PROMETHEUS_ID[:12]] = prometheus
    elif problem == "wrong_id":
        prometheus["id"] = other_id
    elif problem == "foreign_project":
        labels["com.docker.compose.project"] = "foreign-monitoring"
    elif problem == "stale_mount":
        labels["com.docker.compose.project.config_files"] = (
            "/other/docker-compose.monitoring.yml"
        )
    elif problem == "unknown_origin":
        del labels["com.docker.compose.project.working_dir"]
    elif problem == "unverified_image":
        prometheus["image"] = "prometheus:foreign"
    elif problem == "oneoff":
        labels["com.docker.compose.oneoff"] = "True"

    result, report = _run("recover", tmp_path, docker)

    assert result == 1
    assert expected_error in report["error"]
    assert not report["operations"]
    assert not docker.mutations


def test_failed_existing_start_does_not_fall_back(
    tmp_path: Path, docker: DockerStub
) -> None:
    docker.fail_start = True

    result, report = _run("recover", tmp_path, docker)

    assert result == 1
    assert "Docker start failed for grafana" == report["error"]
    assert docker.mutations == [["start", _GRAFANA_ID]]


def test_recovery_rejects_identity_change_during_readiness(
    tmp_path: Path, docker: DockerStub
) -> None:
    docker.change_identity_after_start = True

    result, report = _run("recover", tmp_path, docker)

    assert result == 1
    assert "Container ID mismatch" in report["error"]
    assert report["verified_container_ids"]["grafana"] == _GRAFANA_ID
    assert docker.mutations == [["start", _GRAFANA_ID]]


def test_existing_only_refuses_docker_host_override(
    tmp_path: Path, docker: DockerStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://other:2375")

    result, report = _run("recover", tmp_path, docker)

    assert result == 1
    assert "named Docker context" in report["error"]
    assert not docker.commands


@pytest.mark.parametrize(
    "action", ["stop", "clean", "ensure-networks", "recover-renderer"]
)
def test_existing_only_refuses_actions_with_other_lifecycle_semantics(
    action: str, docker: DockerStub
) -> None:
    with pytest.raises(SystemExit) as error:
        runtime_manager.main([action, "--existing-only"], runner=docker)

    assert error.value.code == 2
    assert not docker.commands
