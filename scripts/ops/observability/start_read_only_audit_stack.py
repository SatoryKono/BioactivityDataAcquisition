#!/usr/bin/env python3
"""Start and verify the fail-closed read-only observability audit stack."""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple
from urllib.request import urlopen
from uuid import uuid4

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_TARGET = "/app/data"
REPORT_TARGET = "/app/reports"
LOG_TARGET = "/app/logs"
BASE_COMPOSE = REPO_ROOT / "docker-compose.monitoring.yml"
AUDIT_COMPOSE = (
    REPO_ROOT
    / "scripts"
    / "ops"
    / "observability"
    / "docker-compose.monitoring.audit.yml"
)
READY_URL = "http://127.0.0.1:18081/ops/control-plane/ready"
CATALOG_URL = (
    "http://127.0.0.1:18081/ops/control-plane/filter-options"
    "?dimension=pipeline&response_shape=list"
)
REPORTS_URL = (
    "http://127.0.0.1:18081/ops/observability/pipeline-run-reports?limit=1&view=recent"
)
MAX_PROBE_REQUEST_TIMEOUT_SECONDS = 3.0
# The two renderer callbacks stay inside the private audit network. Neither
# the host environment nor a caller may redirect the renderer to a remote URL.
_RENDERER_CALLBACKS = {
    "grafana": "http://grafana:3000/",
    "adaptive": "http://adaptive:3000/",
}


class AuditBackendState(StrEnum):
    """Operator-visible classification of the isolated audit backend."""

    DOWN = "down"
    TIMEOUT = "timeout"
    WRONG_ROOT = "wrong-root"
    VALID_EMPTY = "valid-empty"
    POPULATED = "populated"


class AuditBackendProbeResult(NamedTuple):
    """One classified probe result with enough detail for diagnostics."""

    state: AuditBackendState
    detail: str
    data_root: str | None = None
    item_count: int | None = None


def require_absolute_directory(value: str, *, option_name: str) -> Path:
    """Return one resolved existing directory or fail before Docker is invoked."""
    path = Path(value)
    if not path.is_absolute():
        raise ValueError(f"{option_name} must be an absolute path: {value}")
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError(f"{option_name} must identify a directory: {value}")
    return resolved


def build_compose_command(project: str) -> tuple[str, ...]:
    """Consume the isolated in-memory plan, never the shared Compose project."""
    if not re.fullmatch(r"bioetl-audit-[0-9a-f]{12}", project):
        raise ValueError("Expected a fresh audit project name")
    return (
        "docker",
        "compose",
        "--project-name",
        project,
        "-f",
        "-",
        "up",
        "--no-build",
        "--pull",
        "never",
        "-d",
    )


def _checkout_config(config: Path, environment: dict[str, str]) -> dict:
    result = subprocess.run(
        ["docker", "compose", "-f", str(config), "config", "--format", "json"],
        cwd=REPO_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=90,
    )
    return json.loads(result.stdout)


def _isolated_mounts(name: str, mounts: list[dict], roots: dict[str, Path]) -> None:
    for mount in mounts:
        if mount["type"] == "volume":
            mount["source"] = name + "-state"
            continue
        if mount["type"] != "bind":
            raise ValueError("Unexpected audit mount type")
        _audit_bind(name, mount, roots)


def _audit_bind(name: str, mount: dict, roots: dict[str, Path]) -> None:
    target = mount["target"]
    if name == "bioetl" and target in roots:
        mount["source"] = str(roots[target])
        mount["read_only"] = target != LOG_TARGET
    elif (
        name in {"grafana", "adaptive"}
        and target == "/etc/bioetl-grafana/dashboard-providers/full"
    ):
        profile = "dashboards" if name == "grafana" else "dashboards-adaptive"
        mount["source"] = str(REPO_ROOT / "grafana/provisioning" / profile)
    source = Path(mount["source"]).resolve(strict=True)
    if source != roots.get(target) and not source.is_relative_to(REPO_ROOT):
        raise ValueError("Foreign configuration mount")
    if not mount.get("read_only") and (name != "bioetl" or source != roots[LOG_TARGET]):
        raise ValueError("Unexpected writable audit bind")
    mount["bind"] = {"create_host_path": False}


def _isolate_service(
    name: str, service: dict, roots: dict[str, Path], ports: dict
) -> None:
    for option in ("build", "container_name", "extra_hosts", "networks", "ports"):
        service.pop(option, None)
    service["networks"] = {"audit": {}}
    service["restart"] = "no"
    service["pull_policy"] = "never"
    if name in ports:
        host, container = ports[name]
        service["ports"] = [f"127.0.0.1:{host}:{container}"]
    if name in _RENDERER_CALLBACKS:
        service["environment"].update(
            {
                # Fresh SQLite volumes can contend during provisioning on slower hosts.
                "GF_DATABASE_QUERY_RETRIES": "15",
                "GF_DATABASE_TRANSACTION_RETRIES": "15",
                "GF_PLUGINS_PREINSTALL_DISABLED": "true",
                "GF_SERVER_ROOT_URL": f"http://127.0.0.1:{ports[name][0]}",
                "GF_RENDERING_CALLBACK_URL": _RENDERER_CALLBACKS[name],
                "GF_RENDERING_SERVER_URL": "http://renderer:8081/render",
                "BIOETL_OPS_HTTP_URL": "http://bioetl:8000",
                "BIOETL_GRAFANA_REQUIRE_OPS_HTTP": "1",
                "BIOETL_GRAFANA_OPS_READY_ATTEMPTS": "120",
                "BIOETL_GRAFANA_OPS_READY_SLEEP_SEC": "2",
            }
        )
    _isolated_mounts(name, service.get("volumes", []), roots)


def _audit_image_id(image: str) -> str:
    """Resolve a local, revision-labelled image once so a retag cannot swap it."""
    result = subprocess.run(
        ["docker", "image", "inspect", "--", image],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=30,
    )
    info = json.loads(result.stdout)[0]
    labels = info["Config"].get("Labels") or {}
    revision = labels.get("org.opencontainers.image.revision", "")
    if (
        not re.fullmatch("[0-9a-f]{40}", revision)
        or image != "bioetl:obs-" + revision[:12]
    ):
        raise ValueError("Wrong local audit image revision")
    digest = info["Id"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Missing immutable local image ID")
    return digest


def _audit_plan(
    roots: dict[str, Path],
    image: str,
    producer_root: Path | None = None,
) -> tuple[dict, str]:
    from scripts.ops.runtime.docker.docker_runtime_preflight import (
        DEFAULT_CONTRACT,
        verified_dashboard_source,
    )

    if not re.fullmatch(r"bioetl:obs-[a-f0-9]{12}", image):
        raise ValueError("A locally built audit image is required")
    if any(roots[LOG_TARGET].iterdir()):
        raise ValueError("Use a fresh empty audit log directory")
    if any(
        roots[LOG_TARGET].is_relative_to(roots[key])
        for key in (DATA_TARGET, REPORT_TARGET)
    ):
        raise ValueError("Keep audit logs separate from the read-only sources")
    identity = verified_dashboard_source(
        REPO_ROOT,
        yaml.safe_load((REPO_ROOT / DEFAULT_CONTRACT).read_text(encoding="utf8")),
        roots[DATA_TARGET],
        roots[REPORT_TARGET],
        producer_root,
    )
    env = {**os.environ, **identity, "BIOETL_REPORT_ROOT": "/app/reports/run-reports"}
    services = {}
    for path in (
        REPO_ROOT / "docker-compose.yml",
        BASE_COMPOSE,
        REPO_ROOT / "scripts/ops/runtime/docker/compose/alertmanager.yml",
    ):
        services.update(_checkout_config(path, env)["services"])
    if set(services) != {
        "bioetl",
        "grafana",
        "prometheus",
        "pushgateway",
        "renderer",
        "alertmanager",
    }:
        raise ValueError("Unexpected audit services")
    services["bioetl"]["image"] = _audit_image_id(image)
    services["adaptive"] = copy.deepcopy(services["grafana"])
    ports = yaml.safe_load(AUDIT_COMPOSE.read_text(encoding="utf8"))["x-audit-ports"]
    for name, svc in services.items():
        _isolate_service(name, svc, roots, ports)
    volumes = {
        m["source"]: {}
        for svc in services.values()
        for m in svc.get("volumes", [])
        if m["type"] == "volume"
    }
    if set(volumes) != {
        s + "-state"
        for s in ("grafana", "adaptive", "prometheus", "pushgateway", "alertmanager")
    }:
        raise ValueError("Missing isolated state volume")
    return {
        "services": services,
        "networks": {"audit": {}},
        "volumes": volumes,
    }, identity["BIOETL_RUNTIME_SOURCE_ID"]


def _read_json_payload(
    url: str,
    *,
    opener: Callable[..., Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    with opener(url, timeout=timeout_seconds) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"backend returned a non-object payload for {url}")
    return payload


def _bounded_request_timeout(
    *,
    deadline: float | None,
    monotonic: Callable[[], float],
) -> float:
    """Return a per-request timeout that cannot exceed the shared deadline."""
    if deadline is None:
        return MAX_PROBE_REQUEST_TIMEOUT_SECONDS
    remaining = deadline - monotonic()
    if remaining <= 0.0:
        raise TimeoutError("audit verification timeout budget exhausted")
    return min(MAX_PROBE_REQUEST_TIMEOUT_SECONDS, remaining)


def probe_audit_backend(
    *,
    expected_data_root: Path,
    expected_source_id: str | None = None,
    opener: Callable[..., Any] = urlopen,
    deadline: float | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> AuditBackendProbeResult:
    """Classify readiness, routing, and whether the audit catalog has data."""
    try:
        ready_payload = _read_json_payload(
            READY_URL,
            opener=opener,
            timeout_seconds=_bounded_request_timeout(
                deadline=deadline,
                monotonic=monotonic,
            ),
        )
    except TimeoutError as exc:
        return AuditBackendProbeResult(
            AuditBackendState.TIMEOUT,
            f"readiness request timed out: {exc}",
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return AuditBackendProbeResult(
            AuditBackendState.DOWN,
            f"readiness request failed: {type(exc).__name__}: {exc}",
        )

    raw_root = ready_payload.get("data_root")
    served_root = str(raw_root) if raw_root is not None else None
    target = DATA_TARGET if expected_source_id else str(expected_data_root)
    if (
        expected_source_id
        and ready_payload.get("runtime_source_id") != expected_source_id
    ):
        return AuditBackendProbeResult(
            AuditBackendState.WRONG_ROOT, "backend served a different runtime source"
        )
    if served_root != target:
        return AuditBackendProbeResult(
            AuditBackendState.WRONG_ROOT,
            (f"backend served data_root={served_root!r}; expected {target!r}"),
            data_root=served_root,
        )

    try:
        if expected_source_id:
            reports = _read_json_payload(
                REPORTS_URL,
                opener=opener,
                timeout_seconds=_bounded_request_timeout(
                    deadline=deadline, monotonic=monotonic
                ),
            )
            if (
                reports.get("source_identity_status") != "healthy"
                or reports.get("source_identity_actual") != expected_source_id
                or reports.get("source_identity_expected") != expected_source_id
            ):
                return AuditBackendProbeResult(
                    AuditBackendState.WRONG_ROOT,
                    "backend served unverified report source",
                    data_root=served_root,
                )
        catalog_payload = _read_json_payload(
            CATALOG_URL,
            opener=opener,
            timeout_seconds=_bounded_request_timeout(
                deadline=deadline,
                monotonic=monotonic,
            ),
        )
    except TimeoutError as exc:
        return AuditBackendProbeResult(
            AuditBackendState.TIMEOUT,
            f"catalog request timed out: {exc}",
            data_root=served_root,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return AuditBackendProbeResult(
            AuditBackendState.DOWN,
            f"catalog request failed: {type(exc).__name__}: {exc}",
            data_root=served_root,
        )

    items = catalog_payload.get("items")
    if not isinstance(items, list):
        return AuditBackendProbeResult(
            AuditBackendState.DOWN,
            "catalog response is missing a list-valued items field",
            data_root=served_root,
        )
    state = AuditBackendState.POPULATED if items else AuditBackendState.VALID_EMPTY
    return AuditBackendProbeResult(
        state,
        f"audit catalog contains {len(items)} pipeline item(s)",
        data_root=served_root,
        item_count=len(items),
    )


def start_and_verify_audit_stack(
    *,
    data_root: Path,
    log_root: Path,
    reports_root: Path,
    app_image: str,
    producer_root: Path | None = None,
    timeout_seconds: float,
    run: Callable[..., subprocess.CompletedProcess[object]] = subprocess.run,
    opener: Callable[..., Any] = urlopen,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> AuditBackendProbeResult:
    """Start the audit stack and prove backend routing and catalog access."""
    roots = {
        DATA_TARGET: data_root,
        REPORT_TARGET: reports_root,
        LOG_TARGET: log_root,
    }
    plan, source_id = _audit_plan(roots, app_image, producer_root)
    project = "bioetl-audit-" + uuid4().hex[:12]
    print(f"Isolated audit project {project}", flush=True)
    # The resolved plan may contain credentials. Never write it to disk or logs.
    run(
        build_compose_command(project),
        cwd=REPO_ROOT,
        input=json.dumps(plan).replace("$", "$$"),
        text=True,
        check=True,
        capture_output=True,
        timeout=max(600, timeout_seconds),
    )

    deadline = monotonic() + timeout_seconds
    last_result = AuditBackendProbeResult(
        AuditBackendState.DOWN,
        "backend not probed",
    )
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0.0:
            break
        last_result = probe_audit_backend(
            expected_data_root=data_root,
            expected_source_id=source_id,
            opener=opener,
            deadline=deadline,
            monotonic=monotonic,
        )
        if last_result.state in {
            AuditBackendState.VALID_EMPTY,
            AuditBackendState.POPULATED,
        }:
            return last_result
        if last_result.state is AuditBackendState.WRONG_ROOT:
            raise RuntimeError(
                "read-only audit backend verification failed: "
                f"state={last_result.state.value}; {last_result.detail}"
            )
        sleep(min(1.0, remaining))
    raise RuntimeError(
        "read-only audit stack verification failed: "
        f"backend_state={last_result.state.value}; {last_result.detail}"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--log-root", required=True)
    parser.add_argument("--reports-root", required=True)
    parser.add_argument("--app-image", required=True)
    parser.add_argument("--producer-root", type=Path)
    parser.add_argument("--timeout-seconds", type=float, default=300.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse explicit roots, launch the isolated stack, and verify routing."""
    args = _build_parser().parse_args(argv)
    try:
        data_root = require_absolute_directory(
            args.data_root,
            option_name="--data-root",
        )
        log_root = require_absolute_directory(
            args.log_root,
            option_name="--log-root",
        )
        start_and_verify_audit_stack(
            data_root=data_root,
            log_root=log_root,
            reports_root=require_absolute_directory(
                args.reports_root, option_name="--reports-root"
            ),
            app_image=args.app_image,
            producer_root=args.producer_root,
            timeout_seconds=args.timeout_seconds,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        _build_parser().error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
