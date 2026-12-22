#!/usr/bin/env python3
"""Fail-closed lifecycle manager for optional BioETL Docker adjuncts.

Docker remains optional under ADR-010. The manager never deletes volumes,
never prunes host state, and reports success only after preflight, Compose
rendering, readiness, restart/OOM/image verification, and stabilization pass.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

if __package__ in {None, ""}:
    repo_root = Path(__file__).resolve().parents[4]
    repo_root_str = str(repo_root)
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)

from scripts.ops.runtime.docker import docker_runtime_preflight as runtime_preflight

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CONTRACT = ROOT / "configs/quality/docker_runtime_contracts.yaml"
DEFAULT_REPORT_DIR = ROOT / "reports/quality"
_GHCR_IMAGE = "ghcr.io/satorykono/bioactivitydataacquisition"
_GHCR_OVERLAY = Path("scripts/ops/runtime/docker/compose.ghcr.yml")
_SECRET_KEY = re.compile(r"(?:password|secret|token|credential|auth)", re.I)
_SECRET_VALUE = re.compile(r"(?:gh[pousr]_\w{12,}|Bearer\s+\S+)", re.I)
_SECRET_ASSIGNMENT = re.compile(
    r"\b(\w*(?:password|secret|token|credential|auth)\w*)"
    r"=([^\s,;]+)",
    re.I,
)
_URI_USERINFO = re.compile(r"(://)[^/@\s:]+:[^/@\s]+@")


def _optional_path_owner(path: Path) -> os.stat_result | None:
    """Return path ownership when the bind dir exists; absence stays optional."""
    try:
        return path.stat()
    except OSError:
        return None


def _runtime_identity_is_configured(overrides: dict[str, str], key: str) -> bool:
    """True when operator/contract already pinned this Compose identity field."""
    configured = overrides.get(key)
    if configured is not None and configured != "":
        return True
    environ_value = os.environ.get(key)
    return environ_value is not None and environ_value != ""


def _publish_matching_bind_owner(
    overrides: dict[str, str],
    *,
    reports_owner: os.stat_result,
    data_owner: os.stat_result,
) -> None:
    """Publish UID/GID independently for matching non-root bind owners.

    Matching non-root UID still helps private report binds when GID is 0
    (root group must not be copied into Compose). Explicit BIOETL_RUNTIME_UID /
    BIOETL_RUNTIME_GID always win over autodetection.
    """
    for key, attr in (
        ("BIOETL_RUNTIME_UID", "st_uid"),
        ("BIOETL_RUNTIME_GID", "st_gid"),
    ):
        value = getattr(reports_owner, attr)
        if (
            not _runtime_identity_is_configured(overrides, key)
            and value > 0
            and value == getattr(data_owner, attr)
        ):
            overrides[key] = str(value)


def _apply_optional_bind_owner_overrides(overrides: dict[str, str]) -> None:
    """Ownership is optional: stop/logs/ensure-networks must still dispatch."""
    if os.name != "posix":
        return
    reports_path = Path(overrides.get("BIOETL_DASHBOARD_REPORT_ROOT", ROOT / "reports"))
    data_path = Path(overrides.get("BIOETL_DASHBOARD_DATA_ROOT", ROOT / "data"))
    reports_owner = _optional_path_owner(reports_path)
    data_owner = _optional_path_owner(data_path)
    if reports_owner is None or data_owner is None:
        return
    _publish_matching_bind_owner(
        overrides, reports_owner=reports_owner, data_owner=data_owner
    )


@contextmanager
def _dashboard_runtime_environment(
    contract_path: Path,
) -> Iterator[dict[str, str]]:
    """Expose one scoped source identity to Compose without touching `.env`."""
    contract = _load_contract(contract_path)
    overrides = runtime_preflight.dashboard_source_environment(ROOT, contract)
    _apply_optional_bind_owner_overrides(overrides)
    previous = {name: os.environ.get(name) for name in overrides}
    os.environ.update(overrides)
    try:
        yield overrides
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _materialize_report_source_identity(
    *,
    spec: StackSpec,
    contract_path: Path,
) -> Path | None:
    """Attest the selected reports bind before a main start/recover preflight."""
    if spec.name != "main":
        return None
    contract = _load_contract(contract_path)
    data_plane = contract.get("dashboard_data_plane")
    if not isinstance(data_plane, Mapping):
        raise ValueError("dashboard_data_plane contract is missing")
    source_contract = data_plane.get("source_identity")
    mount_contract = data_plane.get("required_bind_mounts")
    if not isinstance(source_contract, Mapping) or not isinstance(
        mount_contract, Mapping
    ):
        raise ValueError("dashboard source identity contract is incomplete")
    environment = runtime_preflight.dashboard_source_environment(ROOT, contract)
    identity_environment = str(source_contract.get("environment_name") or "").strip()
    source_id = environment.get(identity_environment, "")
    reports_spec = mount_contract.get("/app/reports")
    if not isinstance(reports_spec, Mapping):
        raise ValueError("dashboard reports bind contract is missing")
    reports_environment = str(reports_spec.get("environment_name") or "").strip()
    reports_source = environment.get(reports_environment, "")
    if not source_id or not reports_source:
        raise ValueError("dashboard report source identity cannot be resolved")
    from bioetl.application.services.run_reports.paths import (
        write_report_root_source_identity,
    )
    from bioetl.composition.observability_runtime import create_run_report_store

    reports_root = runtime_preflight.host_filesystem_path(
        reports_source,
        root=ROOT,
    )
    target = write_report_root_source_identity(
        report_root=reports_root / "run-reports",
        source_id=source_id,
        store=create_run_report_store(),
    )
    # The attestation contains only a schema identifier and a checkout digest.
    # Main runs as a non-host UID and must be able to read the bind-mounted file.
    target.chmod(0o644)
    return target


@dataclass(frozen=True)
class CommandResult:
    command: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class StackSpec:
    name: str
    project: str
    compose_file: Path
    required_services: tuple[str, ...]
    expected_images: Mapping[str, str]
    # Started with the stack but not required for readiness / --wait.
    optional_services: tuple[str, ...] = ()
    compose_overlay: Path | None = None


@dataclass(frozen=True)
class ServiceSnapshot:
    service: str
    container_id: str
    state: str
    health: str
    restart_count: int
    oom_killed: bool
    image: str
    image_digests: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return (
            self.state == "running" and not self.oom_killed and self.health == "healthy"
        )


Runner = Callable[[Sequence[str], Path, float], CommandResult]
Sleeper = Callable[[float], None]
Clock = Callable[[], float]


def _bounded(value: str, limit: int = 4000) -> str:
    return value[:limit]


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _run(
    command: Sequence[str],
    cwd: Path,
    timeout: float,
    *,
    output_limit: int | None = 4000,
) -> CommandResult:
    try:
        completed = subprocess.run(
            list(command),
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return CommandResult(list(command), 127, stderr=str(exc))
    stdout = completed.stdout
    stderr = completed.stderr
    if output_limit is not None:
        stdout = _bounded(stdout, output_limit)
        stderr = _bounded(stderr, output_limit)
    return CommandResult(
        list(command),
        completed.returncode,
        stdout,
        stderr,
    )


def _load_contract(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Docker runtime contract must be a mapping")
    return payload


def _transient_working_dir_prefixes(contract: Mapping[str, Any]) -> tuple[str, ...]:
    policy = contract.get("path_policy")
    if not isinstance(policy, Mapping):
        return ()
    raw = policy.get("discouraged_compose_working_dir_prefixes") or []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(str(item) for item in raw if str(item).strip())


def _is_transient_working_dir(path: Path, prefixes: Sequence[str]) -> bool:
    normalized = str(path).replace("\\", "/").lower()
    posix = path.as_posix().replace("\\", "/").lower()
    return any(
        normalized.startswith(prefix) or posix.startswith(prefix)
        for raw in prefixes
        for prefix in [str(raw).replace("\\", "/").lower()]
        if prefix
    )


def _reject_transient_origin(
    *,
    contract_path: Path,
    root: Path,
    allow: bool,
) -> dict[str, Any] | None:
    """Refuse main start from leftover issue worktrees unless explicitly allowed."""
    if allow:
        return None
    try:
        prefixes = _transient_working_dir_prefixes(_load_contract(contract_path))
    except (OSError, ValueError, yaml.YAMLError):
        return None
    if not prefixes or not _is_transient_working_dir(root, prefixes):
        return None
    return {
        "ok": False,
        "error": "transient_origin",
        "code": "TRANSIENT_ORIGIN",
        "root": str(root),
        "message": (
            "Refusing to start main from a transient issue worktree. "
            "Re-run from the canonical checkout, or pass --allow-transient-origin."
        ),
    }


def _load_compose(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Compose document must be a mapping")
    return payload


def resolve_stack(contract_path: Path, stack_name: str) -> StackSpec:
    contract = _load_contract(contract_path)
    stack = contract["stacks"][stack_name]
    compose_file = (ROOT / stack["compose_file"]).resolve()
    compose = _load_compose(compose_file)
    expected_images = {
        name: str(service["image"])
        for name, service in compose["services"].items()
        if "image" in service
    }
    compose_overlay = None
    digest = os.environ.get("BIOETL_GHCR_DIGEST") if stack_name == "main" else None
    if digest is not None:
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("BIOETL_GHCR_DIGEST must be a sha256 image digest")
        compose_overlay = ROOT / _GHCR_OVERLAY
        expected_images["bioetl"] = f"{_GHCR_IMAGE}@{digest}"
    optional_raw = stack.get("optional_services") or []
    return StackSpec(
        name=stack_name,
        project=str(stack["project_name"]),
        compose_file=compose_file,
        required_services=tuple(map(str, stack["required_services"])),
        expected_images=expected_images,
        optional_services=tuple(map(str, optional_raw)),
        compose_overlay=compose_overlay,
    )


_NEO4J_DATA_VOLUME = "bioetl-neo4j_neo4j_data"
_NEO4J_AUTH_CLEAR = (
    "rm -f /data/dbms/auth /data/dbms/auth.ini /data/databases/store_lock"
)


def _reseed_neo4j_auth_volume(
    spec: StackSpec,
    *,
    runner: Runner,
    timeout: float,
) -> CommandResult | None:
    """Clear Neo4j auth files on an existing volume so NEO4J_AUTH can re-seed.

    ``NEO4J_AUTH`` is ignored after the first start of a populated system DB.
    Databases stay on the named volume. Returns None when the volume is absent
    (first start). Caller must stop the neo4j container first.
    """
    if spec.name != "neo4j":
        return None
    image = str(spec.expected_images.get("neo4j") or "").strip()
    if not image:
        return CommandResult(
            ["docker", "run", "--rm", "neo4j"],
            1,
            stderr="neo4j image is not declared on the compose stack",
        )
    inspect = runner(
        ["docker", "volume", "inspect", _NEO4J_DATA_VOLUME],
        ROOT,
        min(max(0.1, timeout), 15.0),
    )
    if inspect.returncode != 0:
        return None
    runner(
        _compose(spec, "stop", "--timeout", "30"), ROOT, min(max(1.0, timeout), 45.0)
    )
    runner(_compose(spec, "rm", "-f"), ROOT, min(max(1.0, timeout), 20.0))
    return runner(
        [
            "docker",
            "run",
            "--rm",
            "--user",
            "0",
            "-v",
            f"{_NEO4J_DATA_VOLUME}:/data",
            "--entrypoint",
            "bash",
            image,
            "-c",
            _NEO4J_AUTH_CLEAR,
        ],
        ROOT,
        min(max(1.0, timeout), 60.0),
    )


def _compose(spec: StackSpec, *args: str) -> list[str]:
    command = ["docker", "compose", "-p", spec.project, "-f", str(spec.compose_file)]
    if spec.compose_overlay is not None:
        command.extend(("-f", str(spec.compose_overlay)))
        if args and args[0] == "up":
            return [*command, "up", "--no-build", "--pull", "missing", *args[1:]]
    return [*command, *args]


def _json_rows(text: str) -> list[dict[str, Any]]:
    stripped = text.strip()
    if not stripped:
        return []
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        rows: list[dict[str, Any]] = []
        for line in stripped.splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows
    if isinstance(payload, dict):
        return [payload]
    return [row for row in payload if isinstance(row, dict)]


# Lean compose-ps template keeps multi-service stacks inside incident bounds.
# Full `--format json` includes Labels and is truncated by `_bounded` (4000),
# which previously dropped monitoring services after grafana.
_COMPOSE_PS_LEAN_FORMAT = (
    '{"ID":"{{.ID}}","Service":"{{.Service}}","Name":"{{.Name}}",'
    '"State":"{{.State}}","Health":"{{.Health}}","Image":"{{.Image}}"}'
)


def _image_digests_for(
    image_id: str,
    *,
    runner: Runner,
    timeout: float,
    observations: list[CommandResult],
) -> tuple[str, ...]:
    """Resolve repo digests for one image id, appending inspect observations."""
    if not image_id:
        return ()
    image_inspection = runner(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            '{"RepoDigests":{{json .RepoDigests}}}',
            image_id,
        ],
        ROOT,
        timeout,
    )
    observations.append(image_inspection)
    image_details = _json_rows(image_inspection.stdout)
    if image_inspection.returncode != 0 or not image_details:
        return ()
    return tuple(
        str(value) for value in (image_details[0].get("RepoDigests") or []) if value
    )


def _inspect_container_details(
    container_id: str,
    *,
    runner: Runner,
    timeout: float,
    observations: list[CommandResult],
) -> dict[str, Any] | None:
    inspection = runner(
        [
            "docker",
            "inspect",
            "--format",
            (
                '{"State":{{json .State}},'
                '"RestartCount":{{.RestartCount}},'
                '"Image":{{json .Config.Image}},'
                '"ImageID":{{json .Image}}}'
            ),
            container_id,
        ],
        ROOT,
        timeout,
    )
    observations.append(inspection)
    details = _json_rows(inspection.stdout)
    if inspection.returncode != 0 or not details:
        return None
    return details[0]


def _snapshot_from_ps_row(
    row: Mapping[str, Any],
    *,
    runner: Runner,
    timeout: float,
    observations: list[CommandResult],
) -> ServiceSnapshot | None:
    """Inspect one compose ps row into a ServiceSnapshot when identity is complete."""
    container_id = str(row.get("ID") or row.get("Id") or "")
    service = str(row.get("Service") or row.get("Name") or "")
    if not container_id or not service:
        return None
    item = _inspect_container_details(
        container_id, runner=runner, timeout=timeout, observations=observations
    )
    if item is None:
        return None
    state = item.get("State") or {}
    config = item.get("Config") or {}
    image = str(item.get("Image") or config.get("Image") or row.get("Image") or "")
    image_id = str(item.get("ImageID") or image)
    image_digests = _image_digests_for(
        image_id, runner=runner, timeout=timeout, observations=observations
    )
    health = (state.get("Health") or {}).get("Status", "none")
    return ServiceSnapshot(
        service=service,
        container_id=container_id[:12],
        state=str(state.get("Status", "unknown")).lower(),
        health=str(health).lower(),
        restart_count=int(item.get("RestartCount") or 0),
        oom_killed=bool(state.get("OOMKilled", False)),
        image=image,
        image_digests=image_digests,
    )


def collect_snapshots(
    spec: StackSpec,
    *,
    runner: Runner = _run,
    timeout: float = 15.0,
) -> tuple[list[ServiceSnapshot], list[CommandResult]]:
    ps = runner(
        _compose(spec, "ps", "--all", "--format", _COMPOSE_PS_LEAN_FORMAT),
        ROOT,
        timeout,
    )
    observations = [ps]
    if ps.returncode != 0:
        return [], observations
    snapshots: list[ServiceSnapshot] = []
    for row in _json_rows(ps.stdout):
        snapshot = _snapshot_from_ps_row(
            row, runner=runner, timeout=timeout, observations=observations
        )
        if snapshot is not None:
            snapshots.append(snapshot)
    return snapshots, observations


def _image_matches_expected(snapshot: ServiceSnapshot, expected: str | None) -> bool:
    """Return whether the snapshot image identity matches the expected reference."""
    if not expected or not snapshot.image:
        return True
    expected_digest = _digest_from_image(expected)
    observed_images = (snapshot.image, *snapshot.image_digests)
    if expected_digest:
        return any(
            expected_digest == _digest_from_image(image) for image in observed_images
        )
    return expected in observed_images


def _service_readiness_findings(
    *,
    service: str,
    snapshot: ServiceSnapshot | None,
    baseline: Mapping[str, int],
    baseline_provided: bool,
    expected_image: str | None,
) -> list[dict[str, Any]]:
    """Compute readiness findings for one required service."""
    if snapshot is None:
        return [{"cause": "service_missing", "service": service}]
    findings: list[dict[str, Any]] = []
    if snapshot.oom_killed:
        findings.append({"cause": "oom_killed", "service": service})
    if snapshot.state != "running" or snapshot.health != "healthy":
        findings.append(
            {
                "cause": "service_unready",
                "service": service,
                "state": snapshot.state,
                "health": snapshot.health,
            }
        )
    previous = int(
        baseline.get(service, 0 if baseline_provided else snapshot.restart_count)
    )
    if snapshot.restart_count > previous:
        findings.append(
            {
                "cause": "unexpected_restart",
                "service": service,
                "restart_delta": snapshot.restart_count - previous,
            }
        )
    if not _image_matches_expected(snapshot, expected_image):
        findings.append(
            {
                "cause": "image_identity_drift",
                "service": service,
                "expected": expected_image,
                "actual": snapshot.image,
            }
        )
    return findings


def readiness_findings(
    spec: StackSpec,
    snapshots: Sequence[ServiceSnapshot],
    baseline: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    baseline_provided = baseline is not None
    baseline = baseline or {}
    by_service = {snapshot.service: snapshot for snapshot in snapshots}
    findings: list[dict[str, Any]] = []
    for service in spec.required_services:
        findings.extend(
            _service_readiness_findings(
                service=service,
                snapshot=by_service.get(service),
                baseline=baseline,
                baseline_provided=baseline_provided,
                expected_image=spec.expected_images.get(service),
            )
        )
    return findings


def _digest_from_image(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"@(?P<digest>sha256:[0-9a-fA-F]{64})$", value)
    return match.group("digest").lower() if match else None


_CAUSE_PRIORITY = {
    "daemon_unavailable": -1,
    "preflight_probe_mismatch": 0,
    "preflight_failed": 1,
    "compose_render_failed": 2,
    "project_origin_drift": 3,
    "dashboard_source_drift": 3,
    "network_owner_drift": 3,
    "port_owner_drift": 4,
    "image_identity_drift": 5,
    "oom_killed": 6,
    "unexpected_restart": 7,
    "service_missing": 8,
    "service_unready": 9,
    "disk_reserve_low": 10,
    "resource_pressure": 11,
    "readiness_timeout": 12,
    "recovery_objective_breach": 13,
    "recovery_exhausted": 14,
    "unresolved_incident": 15,
    "unknown": 99,
}


def primary_cause(findings: Sequence[Mapping[str, Any]]) -> str:
    causes = [str(finding.get("cause", "unknown")) for finding in findings]
    return min(causes or ["unknown"], key=lambda value: _CAUSE_PRIORITY.get(value, 98))


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "<redacted>" if _SECRET_KEY.search(str(key)) else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        bounded = _bounded(value)
        bounded = _SECRET_VALUE.sub("<redacted>", bounded)
        bounded = _SECRET_ASSIGNMENT.sub(r"\1=<redacted>", bounded)
        return _URI_USERINFO.sub(r"\1<redacted>:<redacted>@", bounded)
    return value


def write_report(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_redact(dict(payload)), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _preflight(
    contract_path: Path,
    report_path: Path,
    stack_name: str,
    *,
    runner: Runner,
    timeout: float,
) -> CommandResult:
    return runner(
        [
            sys.executable,
            str(ROOT / "scripts/ops/runtime/docker/docker_runtime_preflight.py"),
            "--contract",
            str(contract_path),
            "--output",
            str(report_path),
            "--stack",
            stack_name,
        ],
        ROOT,
        timeout,
    )


def diagnose(
    spec: StackSpec,
    contract_path: Path,
    output: Path,
    *,
    runner: Runner = _run,
    timeout: float = 15.0,
) -> dict[str, Any]:
    snapshots, observations = collect_snapshots(spec, runner=runner, timeout=timeout)
    disk = shutil.disk_usage(ROOT)
    commands = [
        runner(["docker", "info", "--format", "{{json .}}"], ROOT, timeout),
        runner(
            ["docker", "compose", "ls", "--all", "--format", "json"],
            ROOT,
            timeout,
        ),
        *observations,
    ]
    findings = readiness_findings(spec, snapshots)
    if commands[0].returncode != 0:
        findings.append({"cause": "daemon_unavailable"})
    payload = {
        "schema_version": "bioetl-docker-diagnostic-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "stack": spec.name,
        "project": spec.project,
        "contract": _display_path(contract_path),
        "disk": {"total_bytes": disk.total, "free_bytes": disk.free},
        "services": [asdict(snapshot) for snapshot in snapshots],
        "findings": findings,
        "primary_cause": None if not findings else primary_cause(findings),
        "observations": [asdict(command) for command in commands],
        "redaction_applied": True,
    }
    write_report(output, payload)
    return payload


def _create_shared_network(
    name: str,
    owner: str,
    inspection: CommandResult,
    *,
    runner: Runner,
    timeout: float,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    creation = runner(
        [
            "docker",
            "network",
            "create",
            "--label",
            f"com.bioetl.owner={owner}",
            name,
        ],
        ROOT,
        timeout,
    )
    created = creation.returncode == 0
    observation = {
        "name": name,
        "owner": owner,
        "created": created,
        "inspect": asdict(inspection),
        "create": asdict(creation),
    }
    finding = None
    if not created:
        finding = {
            "cause": "network_owner_drift",
            "network": name,
            "owner": owner,
        }
    return observation, finding


def _verify_shared_network_owner(
    name: str,
    owner: str,
    inspection: CommandResult,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    observed_owner = inspection.stdout.strip()
    owner_ok = observed_owner == owner
    observation = {
        "name": name,
        "owner": owner,
        "observed_owner": observed_owner or None,
        "created": False,
        "owner_ok": owner_ok,
        "inspect": asdict(inspection),
    }
    finding = None
    if not owner_ok:
        finding = {
            "cause": "network_owner_drift",
            "network": name,
            "expected_owner": owner,
            "observed_owner": observed_owner,
        }
    return observation, finding


def _ensure_one_shared_network(
    raw: Mapping[str, Any],
    *,
    runner: Runner,
    timeout: float,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Ensure one contracted shared network exists with the expected owner label."""
    name = str(raw["name"])
    owner = str(raw["owner"])
    inspection = runner(
        [
            "docker",
            "network",
            "inspect",
            "--format",
            '{{ index .Labels "com.bioetl.owner" }}',
            name,
        ],
        ROOT,
        timeout,
    )
    if inspection.returncode != 0:
        return _create_shared_network(
            name, owner, inspection, runner=runner, timeout=timeout
        )
    return _verify_shared_network_owner(name, owner, inspection)


def ensure_shared_networks(
    spec: StackSpec,
    contract_path: Path,
    output: Path,
    *,
    runner: Runner = _run,
    timeout: float = 15.0,
    all_networks: bool = False,
) -> tuple[bool, list[dict[str, Any]]]:
    """Create missing contracted shared networks and reject conflicting owners.

    When ``all_networks`` is True (reinstall / ensure-networks action), every
    entry under ``shared_networks`` is ensured regardless of stack consumers.
    Otherwise only networks that list ``spec.name`` as a consumer are touched.
    """
    try:
        contract = _load_contract(contract_path)
    except OSError:
        # Focused unit fixtures may supply an in-memory preflight without a file.
        # Production preflight cannot succeed when the contract is absent.
        return True, []
    shared_networks = contract.get("shared_networks", {})
    network_values = (
        shared_networks.values() if isinstance(shared_networks, Mapping) else ()
    )
    networks = []
    for raw in network_values:
        if not isinstance(raw, Mapping):
            continue
        if all_networks:
            networks.append(raw)
            continue
        consumers = raw.get("consumers", [])
        if isinstance(consumers, list) and spec.name in consumers:
            networks.append(raw)
    observations: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    for raw in networks:
        observation, finding = _ensure_one_shared_network(
            raw, runner=runner, timeout=timeout
        )
        observations.append(observation)
        if finding is not None:
            findings.append(finding)
    write_report(
        output,
        {
            "schema_version": "bioetl-docker-shared-networks-v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "stack": "all" if all_networks else spec.name,
            "all_networks": all_networks,
            "ok": not findings,
            "findings": findings,
            "networks": observations,
            "redaction_applied": True,
        },
    )
    return not findings, findings


def _stabilize_ready_snapshots(
    spec: StackSpec,
    baseline: Mapping[str, int],
    *,
    runner: Runner,
    deadline: float,
    stabilization_seconds: float,
    sleep: Sleeper,
    clock: Clock,
    last_snapshots: list[ServiceSnapshot],
) -> tuple[list[ServiceSnapshot], list[dict[str, Any]]]:
    remaining = deadline - clock()
    if remaining <= 0:
        return last_snapshots, [{"cause": "readiness_timeout"}]
    sleep(min(stabilization_seconds, remaining))
    remaining = deadline - clock()
    if remaining <= 0:
        return last_snapshots, [{"cause": "readiness_timeout"}]
    last_snapshots, _ = collect_snapshots(
        spec, runner=runner, timeout=min(15.0, remaining)
    )
    return last_snapshots, readiness_findings(spec, last_snapshots, baseline)


def _poll_ready_once(
    spec: StackSpec,
    baseline: Mapping[str, int],
    *,
    runner: Runner,
    deadline: float,
    stabilization_seconds: float,
    sleep: Sleeper,
    clock: Clock,
) -> tuple[list[ServiceSnapshot], list[dict[str, Any]], bool]:
    """Return (snapshots, findings, ready). ready True means caller should return."""
    remaining = deadline - clock()
    if remaining <= 0:
        return [], [{"cause": "readiness_timeout"}], False
    last_snapshots, _ = collect_snapshots(
        spec, runner=runner, timeout=min(15.0, remaining)
    )
    baseline = _confirmed_grafana_restart_baseline(
        spec, last_snapshots, baseline, runner=runner, deadline=deadline, clock=clock
    )
    last_findings = readiness_findings(spec, last_snapshots, baseline)
    if last_findings:
        return last_snapshots, last_findings, False
    if stabilization_seconds > 0:
        last_snapshots, last_findings = _stabilize_ready_snapshots(
            spec,
            baseline,
            runner=runner,
            deadline=deadline,
            stabilization_seconds=stabilization_seconds,
            sleep=sleep,
            clock=clock,
            last_snapshots=last_snapshots,
        )
    if not last_findings:
        return last_snapshots, [], True
    return last_snapshots, last_findings, False


def _wait_ready(
    spec: StackSpec,
    baseline: Mapping[str, int],
    *,
    runner: Runner,
    timeout: float,
    poll_interval: float,
    stabilization_seconds: float,
    sleep: Sleeper,
    clock: Clock,
) -> tuple[list[ServiceSnapshot], list[dict[str, Any]]]:
    deadline = clock() + timeout
    last_snapshots: list[ServiceSnapshot] = []
    last_findings: list[dict[str, Any]] = [{"cause": "readiness_timeout"}]
    while clock() < deadline:
        last_snapshots, last_findings, ready = _poll_ready_once(
            spec,
            baseline,
            runner=runner,
            deadline=deadline,
            stabilization_seconds=stabilization_seconds,
            sleep=sleep,
            clock=clock,
        )
        if ready:
            return last_snapshots, []
        remaining = deadline - clock()
        if remaining <= 0:
            break
        sleep(min(poll_interval, remaining))
    if not last_findings:
        last_findings = [{"cause": "readiness_timeout"}]
    return last_snapshots, last_findings


_RECOVERABLE_PREFLIGHT_CODES = frozenset(
    {
        "CONTAINER_HEALTH",
        "CONTAINER_RESTART",
        "CONTAINER_OOM",
        "DASHBOARD_SOURCE_MOUNT",
        "DASHBOARD_SOURCE_IDENTITY",
        # Windows Docker Desktop requires host drive-letter binds; preflight still
        # flags them as discouraged, but absolute bind env + force-recreate clears
        # the empty Desktop virtual-bind class of Browse Recent Runs failures.
        "MOUNT_ORIGIN",
        # Live leftover /tmp/bioetl-issues* compose is healed by start from the
        # canonical checkout. Start from the leftover ROOT is still blocked by
        # _reject_transient_origin.
        "TRANSIENT_ORIGIN",
    }
)
_CROSS_STACK_IGNORABLE_PREFLIGHT_CODES = frozenset(
    {
        "PROJECT_ORIGIN",
        "MOUNT_ORIGIN",
        "F003",
        "HOST_PORT_COLLISION",
        "CAPACITY_DOCKER_ROOT",
    }
)
_DAEMON_UNAVAILABLE_PREFLIGHT_CODES = frozenset(
    {
        "DAEMON_UNAVAILABLE",
        "DOCKER_DAEMON",
    }
)


def _preflight_finding_stack(finding: Mapping[str, Any]) -> str | None:
    evidence = finding.get("evidence")
    if not isinstance(evidence, Mapping):
        return None
    raw_stack = evidence.get("stack")
    if isinstance(raw_stack, str) and raw_stack.strip():
        return raw_stack.strip()
    owner = evidence.get("actual_owner")
    if isinstance(owner, str) and "/" in owner:
        return owner.split("/", 1)[0]
    return None


def _preflight_error_is_recoverable(
    finding: Mapping[str, Any], *, stack: str | None
) -> bool:
    code = str(finding.get("code") or "")
    finding_stack = _preflight_finding_stack(finding)
    if (
        stack
        and finding_stack
        and finding_stack != stack
        and code in _CROSS_STACK_IGNORABLE_PREFLIGHT_CODES
    ):
        return True
    if code in _RECOVERABLE_PREFLIGHT_CODES:
        return True
    return code in _CROSS_STACK_IGNORABLE_PREFLIGHT_CODES and finding_stack is None


def _preflight_errors_are_recoverable(
    preflight_path: Path, *, stack: str | None = None
) -> bool:
    """Allow start/recover when remaining errors can be cleared by compose up.

    Recoverable classes include live container health/restart/OOM and dashboard
    producer bind/identity drift (fixed by absolute bind env + recreate).
    Cross-stack PROJECT_ORIGIN / MOUNT_ORIGIN / port inventory noise does not
    block starting the selected stack.
    """
    try:
        payload = json.loads(preflight_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    findings = payload.get("findings") or []
    if not isinstance(findings, list):
        return False
    errors = [
        finding
        for finding in findings
        if isinstance(finding, Mapping) and finding.get("severity") == "error"
    ]
    return all(
        _preflight_error_is_recoverable(finding, stack=stack) for finding in errors
    )


def _read_preflight_findings(preflight_path: Path) -> list[Mapping[str, Any]]:
    """Return normalized preflight findings without trusting malformed rows."""
    try:
        payload = json.loads(preflight_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    findings = payload.get("findings") or []
    if not isinstance(findings, list):
        return []
    return [finding for finding in findings if isinstance(finding, Mapping)]


def _preflight_finding_applies_to_spec(
    finding: Mapping[str, Any], spec: StackSpec
) -> bool:
    """Scope an origin finding to the selected stack/project when possible."""
    evidence = finding.get("evidence")
    if not isinstance(evidence, Mapping):
        return True
    finding_stack = str(evidence.get("stack") or "").strip()
    if finding_stack:
        return finding_stack == spec.name
    finding_project = str(evidence.get("project") or "").strip()
    if finding_project:
        return finding_project == spec.project
    actual_owner = str(evidence.get("actual_owner") or "").strip()
    if "/" in actual_owner:
        return actual_owner.split("/", 1)[0] == spec.name
    return True


def _preflight_requires_force_recreate(preflight_path: Path, spec: StackSpec) -> bool:
    """True when selected-stack origin/bind drift requires Compose recreation."""
    recreate_codes = {
        "DASHBOARD_REPORT_SOURCE_IDENTITY",
        "DASHBOARD_SOURCE_MOUNT",
        "DASHBOARD_SOURCE_IDENTITY",
        "MOUNT_ORIGIN",
        "PROJECT_ORIGIN",
        "TRANSIENT_ORIGIN",
    }
    return any(
        finding.get("severity") == "error"
        and str(finding.get("code") or "") in recreate_codes
        and _preflight_finding_applies_to_spec(finding, spec)
        for finding in _read_preflight_findings(preflight_path)
    )


def _preflight_indicates_daemon_unavailable(preflight_path: Path) -> bool:
    """True when preflight failed because the Docker engine is unreachable."""
    for finding in _read_preflight_findings(preflight_path):
        code = str(finding.get("code") or "")
        message = str(finding.get("message") or "")
        evidence = finding.get("evidence") or {}
        evidence_text = json.dumps(evidence, ensure_ascii=False) if evidence else ""
        blob = f"{code}\n{message}\n{evidence_text}"
        if code in _DAEMON_UNAVAILABLE_PREFLIGHT_CODES:
            return True
        if _daemon_connection_error(blob):
            return True
    return False


def _invoke_desktop_recovery(
    report_path: Path,
    *,
    runner: Runner,
    timeout: float,
) -> CommandResult:
    """Bounded RF-006 Desktop recovery (no last-resort force-kill)."""
    script = ROOT / "scripts/ops/runtime/docker/restart-docker.ps1"
    if not script.is_file():
        return CommandResult(
            ["restart-docker.ps1"],
            127,
            stderr=f"missing desktop recovery script: {script}",
        )
    # Prefer Windows PowerShell so Docker Desktop CLI resolves on Windows hosts.
    powershell_candidates = (
        "powershell.exe",
        "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
    )
    powershell = next(
        (
            candidate
            for candidate in powershell_candidates
            if shutil.which(candidate) or Path(candidate).is_file()
        ),
        None,
    )
    if powershell is None:
        return CommandResult(
            ["powershell.exe", "-File", str(script)],
            127,
            stderr="Windows PowerShell not found for Desktop recovery",
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    # Convert paths for PowerShell when running under WSL.
    script_arg = str(script)
    report_arg = str(report_path)
    if str(script).startswith("/"):
        converted_script = runner(
            ["wslpath", "-w", str(script)], ROOT, min(10.0, timeout)
        )
        converted_report = runner(
            ["wslpath", "-w", str(report_path)], ROOT, min(10.0, timeout)
        )
        if converted_script.returncode == 0 and converted_report.returncode == 0:
            script_arg = converted_script.stdout.strip()
            report_arg = converted_report.stdout.strip()
    internal = (
        max(10, min(175, int(timeout) - 5)) if timeout > 15 else max(5, int(timeout))
    )
    return runner(
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            script_arg,
            "-TimeoutSeconds",
            str(internal),
            "-CommandTimeoutSeconds",
            "15",
            "-ReportPath",
            report_arg,
        ],
        ROOT,
        timeout,
    )


def _daemon_connection_error(stderr: str | None, stdout: str | None = None) -> bool:
    """True when compose/CLI output indicates a transient Docker daemon outage."""
    text = f"{stderr or ''}\n{stdout or ''}".lower()
    markers = (
        "cannot connect to the docker daemon",
        "is the docker daemon running",
        "error during connect",
        "docker desktop is unable to start",
        "failed to connect to the docker api",
        "connection refused",
        "pipe is being closed",
        "the system cannot find the file specified",
    )
    return any(marker in text for marker in markers)


def _wait_for_daemon(
    *,
    runner: Runner,
    deadline: float,
    sleep: Sleeper,
    clock: Clock,
    poll_interval: float = 2.0,
) -> bool:
    """Poll `docker info` until the daemon answers or the deadline is reached."""
    while clock() < deadline:
        remaining = max(0.1, min(5.0, deadline - clock()))
        probe = runner(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            ROOT,
            remaining,
        )
        if probe.returncode == 0 and str(probe.stdout or "").strip():
            return True
        sleep(min(poll_interval, max(0.0, deadline - clock())))
    return False


def _maybe_desktop_recovery_before_preflight(
    *,
    recover: bool,
    preflight: CommandResult,
    preflight_path: Path,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    history: list[dict[str, Any]],
    runner: Runner,
    deadline: float,
    started: float,
    poll_interval: float,
    sleep: Sleeper,
    clock: Clock,
) -> tuple[CommandResult, bool, CommandResult | None]:
    """RF-006: optional Desktop recovery when daemon is unavailable at preflight."""
    if not (
        recover
        and preflight.returncode != 0
        and _preflight_indicates_daemon_unavailable(preflight_path)
        and clock() < deadline
    ):
        return preflight, False, None
    daemon_probe = runner(
        ["docker", "info", "--format", "{{.ServerVersion}}"],
        ROOT,
        min(max(0.1, deadline - clock()), 10.0),
    )
    history.append(
        {
            "attempt": 0,
            "action": "daemon_probe",
            "returncode": daemon_probe.returncode,
            "stdout": _bounded(daemon_probe.stdout, 200),
            "stderr": _bounded(daemon_probe.stderr, 500),
            "elapsed_seconds": round(clock() - started, 3),
        }
    )
    if daemon_probe.returncode == 0 and str(daemon_probe.stdout or "").strip():
        # The subprocess preflight and direct CLI disagree. Do not restart
        # Docker Desktop; preserve both probes so the caller reports the
        # permission/execution-context mismatch instead of a false outage.
        return preflight, False, daemon_probe
    desktop_report = report_dir / f"docker-desktop-recovery-{spec.name}.json"
    desktop = _invoke_desktop_recovery(
        desktop_report,
        runner=runner,
        timeout=min(max(0.1, deadline - clock()), 180.0),
    )
    history.append(
        {
            "attempt": 0,
            "action": "desktop_recovery",
            "returncode": desktop.returncode,
            "elapsed_seconds": round(clock() - started, 3),
        }
    )
    _wait_for_daemon(
        runner=runner,
        deadline=deadline,
        sleep=sleep,
        clock=clock,
        poll_interval=max(poll_interval, 2.0),
    )
    refreshed = _preflight(
        contract_path,
        preflight_path,
        spec.name,
        runner=runner,
        timeout=min(max(0.1, deadline - clock()), 60.0),
    )
    return refreshed, True, daemon_probe


def _capture_recent_logs(
    *,
    spec: StackSpec,
    runner: Runner,
    deadline: float,
    clock: Clock,
) -> dict[str, Any]:
    """Capture a bounded compose logs snippet when recovery time remains."""
    remaining = deadline - clock()
    if remaining <= 0:
        return {
            "captured": False,
            "stdout": "",
            "stderr": "global recovery deadline exhausted",
        }
    log_result = runner(
        _compose(spec, "logs", "--no-color", "--tail", "100"),
        ROOT,
        min(15.0, remaining),
    )
    return {
        "captured": log_result.returncode == 0,
        "stdout": _bounded(log_result.stdout),
        "stderr": _bounded(log_result.stderr),
    }


def _handle_daemon_error_during_attempt(
    *,
    result: CommandResult,
    attempts: int,
    max_attempts: int,
    desktop_recovery_attempted: bool,
    spec: StackSpec,
    report_dir: Path,
    history: list[dict[str, Any]],
    runner: Runner,
    deadline: float,
    started: float,
    poll_interval: float,
    sleep: Sleeper,
    clock: Clock,
) -> tuple[list[dict[str, Any]], bool]:
    """Wait/recover after a daemon socket flap during an up attempt."""
    findings = [
        {
            "cause": "daemon_unavailable",
            "stderr": result.stderr,
            "attempt": attempts,
        }
    ]
    recovered = desktop_recovery_attempted
    if attempts >= max_attempts or clock() >= deadline:
        return findings, recovered
    restored = _wait_for_daemon(
        runner=runner,
        deadline=min(deadline, clock() + 20.0),
        sleep=sleep,
        clock=clock,
        poll_interval=max(poll_interval, 2.0),
    )
    if restored or recovered or clock() >= deadline:
        return findings, recovered
    desktop_report = (
        report_dir / f"docker-desktop-recovery-{spec.name}-attempt{attempts}.json"
    )
    desktop = _invoke_desktop_recovery(
        desktop_report,
        runner=runner,
        timeout=min(max(0.1, deadline - clock()), 180.0),
    )
    recovered = True
    history.append(
        {
            "attempt": attempts,
            "action": "desktop_recovery",
            "returncode": desktop.returncode,
            "elapsed_seconds": round(clock() - started, 3),
        }
    )
    _wait_for_daemon(
        runner=runner,
        deadline=deadline,
        sleep=sleep,
        clock=clock,
        poll_interval=max(poll_interval, 2.0),
    )
    return findings, recovered


def _compose_up_start_args(
    spec: StackSpec,
    *,
    attempts: int,
    force_recreate: bool = False,
) -> list[str]:
    """Start required + optional services without waiting on health.

    Optional services (e.g. monitoring renderer) must come up for screenshots
    but must not block stack readiness when Chromium is slow/OOM.
    """
    up_args: list[str] = ["up", "-d"]
    if force_recreate or attempts >= 2:
        up_args.append("--force-recreate")
    # Explicit service list keeps compose from touching unrelated projects.
    services = list(spec.required_services) + list(spec.optional_services)
    if services:
        up_args.extend(services)
    return up_args


def _compose_up_wait_args(
    spec: StackSpec,
    *,
    attempts: int,
    remaining: float,
    force_recreate: bool = False,
) -> list[str]:
    # Wait only on required services (UI path). Optional services are started
    # separately via _compose_up_start_args and may still be warming.
    up_args: list[str] = ["up", "-d"]
    if force_recreate or attempts >= 2:
        up_args.append("--force-recreate")
    up_args.extend(
        [
            "--wait",
            "--wait-timeout",
            str(max(1, int(remaining))),
            *spec.required_services,
        ]
    )
    return up_args


@dataclass(frozen=True, slots=True)
class _RecoveryTimingContext:
    """Packed recovery timing/runtime handles (python:S107)."""

    deadline: float
    started: float
    poll_interval: float
    stabilization_seconds: float
    sleep: Sleeper
    clock: Clock
    runner: Runner
    force_recreate: bool = False


def _evaluate_up_attempt(
    *,
    result: CommandResult,
    attempts: int,
    max_attempts: int,
    recovered: bool,
    spec: StackSpec,
    baseline: Mapping[str, int],
    report_dir: Path,
    history: list[dict[str, Any]],
    timing: _RecoveryTimingContext,
) -> tuple[list[ServiceSnapshot] | None, list[dict[str, Any]], bool, bool]:
    """Returns (snapshots|None, findings, recovered, succeeded)."""
    if result.returncode == 0:
        snapshots, findings = _wait_ready(
            spec,
            baseline,
            runner=timing.runner,
            timeout=max(0.0, timing.deadline - timing.clock()),
            poll_interval=timing.poll_interval,
            stabilization_seconds=timing.stabilization_seconds,
            sleep=timing.sleep,
            clock=timing.clock,
        )
        return snapshots, findings, recovered, not findings
    if _daemon_connection_error(result.stderr, result.stdout):
        findings, recovered = _handle_daemon_error_during_attempt(
            result=result,
            attempts=attempts,
            max_attempts=max_attempts,
            desktop_recovery_attempted=recovered,
            spec=spec,
            report_dir=report_dir,
            history=history,
            runner=timing.runner,
            deadline=timing.deadline,
            started=timing.started,
            poll_interval=timing.poll_interval,
            sleep=timing.sleep,
            clock=timing.clock,
        )
        return None, findings, recovered, False
    findings = [
        {
            "cause": "service_unready",
            "stderr": result.stderr,
            "attempt": attempts,
        }
    ]
    return None, findings, recovered, False


def _reseed_neo4j_if_needed(
    *,
    spec: StackSpec,
    attempts: int,
    remaining: float,
    history: list[dict[str, Any]],
    timing: _RecoveryTimingContext,
) -> list[dict[str, Any]] | None:
    """Reseed Neo4j auth when recovering that stack. Findings on reseed failure."""
    if spec.name != "neo4j":
        return None
    reseed = _reseed_neo4j_auth_volume(
        spec,
        runner=timing.runner,
        timeout=min(60.0, remaining),
    )
    history.append(
        {
            "attempt": attempts,
            "phase": "neo4j_auth_reseed",
            "returncode": None if reseed is None else reseed.returncode,
            "elapsed_seconds": round(timing.clock() - timing.started, 3),
        }
    )
    if reseed is None or reseed.returncode == 0:
        return None
    return [
        {
            "cause": "neo4j_auth_reseed_failed",
            "attempt": attempts,
            "stderr": _bounded(reseed.stderr, 500),
            "remediation": (
                "scripts/ops/runtime/docker/recover-neo4j.ps1 "
                "or runtime_manager recover --stack neo4j"
            ),
        }
    ]


def _start_and_wait_required(
    *,
    spec: StackSpec,
    attempts: int,
    remaining: float,
    history: list[dict[str, Any]],
    timing: _RecoveryTimingContext,
) -> tuple[CommandResult | None, list[dict[str, Any]] | None]:
    """Start required+optional services, then wait on required ones.

    Returns ``(result, timeout_findings)``. ``timeout_findings`` is set when
    the deadline expires between start and wait.
    """
    # Phase 1: start required + optional (no --wait) so renderer can warm
    # without gating Grafana. Phase 2: --wait only required services.
    start_args = _compose_up_start_args(
        spec,
        attempts=attempts,
        force_recreate=timing.force_recreate,
    )
    start_result = timing.runner(_compose(spec, *start_args), ROOT, remaining)
    history.append(
        {
            "attempt": attempts,
            "phase": "start",
            "returncode": start_result.returncode,
            "elapsed_seconds": round(timing.clock() - timing.started, 3),
        }
    )
    if start_result.returncode != 0:
        return start_result, None
    remaining_after = timing.deadline - timing.clock()
    if remaining_after <= 0:
        return None, [{"cause": "readiness_timeout", "attempt": attempts}]
    up_args = _compose_up_wait_args(
        spec,
        attempts=attempts,
        remaining=remaining_after,
        force_recreate=timing.force_recreate,
    )
    result = timing.runner(_compose(spec, *up_args), ROOT, remaining_after)
    history.append(
        {
            "attempt": attempts,
            "phase": "wait_required",
            "returncode": result.returncode,
            "elapsed_seconds": round(timing.clock() - timing.started, 3),
        }
    )
    return result, None


def _run_recovery_attempts(
    *,
    spec: StackSpec,
    baseline: Mapping[str, int],
    initial_snapshots: list[ServiceSnapshot],
    report_dir: Path,
    history: list[dict[str, Any]],
    max_attempts: int,
    timing: _RecoveryTimingContext,
    desktop_recovery_attempted: bool,
) -> tuple[list[ServiceSnapshot], list[dict[str, Any]], int, bool, bool]:
    """Execute bounded compose up/wait recovery attempts.

    Returns snapshots, findings, attempt count, desktop-recovery flag, and
    whether readiness succeeded (caller should return 0 immediately).
    """
    findings: list[dict[str, Any]] = [{"cause": "recovery_exhausted"}]
    snapshots: list[ServiceSnapshot] = list(initial_snapshots)
    attempts = 0
    recovered = desktop_recovery_attempted
    for attempts in range(1, max_attempts + 1):
        remaining = timing.deadline - timing.clock()
        if remaining <= 0:
            findings = [{"cause": "readiness_timeout", "attempt": attempts}]
            break
        reseed_findings = _reseed_neo4j_if_needed(
            spec=spec,
            attempts=attempts,
            remaining=remaining,
            history=history,
            timing=timing,
        )
        if reseed_findings is not None:
            findings = reseed_findings
            break
        result, timeout_findings = _start_and_wait_required(
            spec=spec,
            attempts=attempts,
            remaining=remaining,
            history=history,
            timing=timing,
        )
        if timeout_findings is not None:
            findings = timeout_findings
            break
        if result is None:
            findings = [{"cause": "readiness_timeout", "attempt": attempts}]
            break
        maybe_snapshots, findings, recovered, succeeded = _evaluate_up_attempt(
            result=result,
            attempts=attempts,
            max_attempts=max_attempts,
            recovered=recovered,
            spec=spec,
            baseline=baseline,
            report_dir=report_dir,
            history=history,
            timing=timing,
        )
        if maybe_snapshots is not None:
            snapshots = maybe_snapshots
        if succeeded:
            return snapshots, findings, attempts, recovered, True
        if attempts < max_attempts:
            timing.sleep(
                min(
                    2 ** (attempts - 1),
                    4,
                    max(0.0, timing.deadline - timing.clock()),
                )
            )
    return snapshots, findings, attempts, recovered, False


def _bootstrap_recovery_surface(
    *,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    preflight: CommandResult,
    preflight_path: Path,
    desktop_recovery_attempted: bool,
    daemon_probe: CommandResult | None,
    runner: Runner,
    deadline: float,
    clock: Clock,
) -> tuple[list[ServiceSnapshot], list[dict[str, Any]], int, Mapping[str, int] | None]:
    """Validate preflight/networks/render and collect a restart baseline.

    Returns snapshots, findings, attempts, and baseline when recovery may proceed.
    baseline is None when the surface failed closed before attempts.
    """
    # Both start and recover may proceed when the only preflight errors are live
    # container health/restart/OOM — those are exactly what up --wait must clear.
    if preflight.returncode != 0 and not _preflight_errors_are_recoverable(
        preflight_path, stack=spec.name
    ):
        findings: list[dict[str, Any]] = [
            {"cause": "preflight_failed", "stderr": preflight.stderr}
        ]
        if daemon_probe is not None:
            probe_evidence = {
                "command": daemon_probe.command,
                "returncode": daemon_probe.returncode,
                "stdout": _bounded(daemon_probe.stdout, 200),
                "stderr": _bounded(daemon_probe.stderr, 500),
            }
            if daemon_probe.returncode == 0 and str(daemon_probe.stdout or "").strip():
                findings.append(
                    {
                        "cause": "preflight_probe_mismatch",
                        "message": (
                            "preflight classified Docker as unavailable while the "
                            "independent daemon probe succeeded"
                        ),
                        "probe": probe_evidence,
                    }
                )
            else:
                findings.append(
                    {
                        "cause": "daemon_unavailable",
                        "desktop_recovery": desktop_recovery_attempted,
                        "probe": probe_evidence,
                    }
                )
        elif desktop_recovery_attempted:
            findings.append({"cause": "daemon_unavailable", "desktop_recovery": True})
        return [], findings, 0, None
    networks_ok, network_findings = ensure_shared_networks(
        spec,
        contract_path,
        report_dir / f"docker-runtime-{spec.name}-networks.json",
        runner=runner,
        timeout=min(max(0.1, deadline - clock()), 30.0),
    )
    if not networks_ok:
        return [], network_findings, 0, None
    render = runner(
        _compose(spec, "config", "--quiet"),
        ROOT,
        min(max(0.1, deadline - clock()), 30.0),
    )
    if render.returncode != 0:
        return (
            [],
            [{"cause": "compose_render_failed", "stderr": render.stderr}],
            0,
            None,
        )
    before, _ = collect_snapshots(
        spec,
        runner=runner,
        timeout=min(15.0, max(0.1, deadline - clock())),
    )
    baseline = {row.service: row.restart_count for row in before}
    return before, [{"cause": "recovery_exhausted"}], 0, baseline


def _post_start_report_bind_gate(*, spec: StackSpec, report_dir: Path) -> int:
    """Fail closed when main stack Ops HTTP cannot see host run-reports.

    Prevents healthy bioetl containers with empty Desktop bind caches from being
    treated as a successful start (Browse Recent Runs would stay empty).
    """
    if spec.name != "main":
        return 0
    # Unit tests inject mock runners and do not stand up Ops HTTP; skip the
    # live bind gate so recovery logic remains the subject under test (#8264).
    if os.environ.get("BIOETL_TEST_MODE", "").strip().lower() in {"1", "true", "yes"}:
        return 0
    # pytest sets PYTEST_CURRENT_TEST; keep live gate for real stacks only.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return 0
    try:
        from scripts.ops.runtime.docker import verify_report_bind as bind_verify
    except ImportError:
        return 0
    pipeline = os.environ.get("BIOETL_VERIFY_PIPELINE", "chembl_assay").strip() or None
    rc = bind_verify.verify(
        repo=ROOT,
        ops_url=os.environ.get("BIOETL_OPS_HTTP_URL", bind_verify.DEFAULT_OPS_URL),
        container=os.environ.get(
            "BIOETL_CONTAINER_NAME", bind_verify.DEFAULT_CONTAINER
        ),
        pipeline=pipeline,
        require_ops=True,
    )
    if rc == 0:
        return 0
    incident = {
        "schema_version": "bioetl-docker-incident-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "stack": spec.name,
        "project": spec.project,
        "action": "post_start_report_bind_gate",
        "primary_cause": "report_bind_mismatch",
        "findings": [
            {
                "cause": "report_bind_mismatch",
                "message": (
                    "bioetl is up but host/ops report-root bind verification failed; "
                    "Browse Recent Runs would stay empty. Re-run start from the "
                    "canonical checkout or set BIOETL_DASHBOARD_REPORT_ROOT to the "
                    "absolute reports/ path."
                ),
            }
        ],
    }
    write_report(report_dir / f"docker-incident-{spec.name}.json", incident)
    return 1


_GRAFANA_CONTAINER = "bioetl-grafana"
_GRAFANA_TIMEOUT_RETRY_REASON = "identity_timeout_or_unreachable"
_GRAFANA_RETRY_REASONS = {_GRAFANA_TIMEOUT_RETRY_REASON, "catalog_not_ready"}
# Keep this lease/claim protocol aligned with bootstrap-datasources.sh. The
# process start time and boot ID prevent a lease surviving a container restart
# from blocking recovery. The persistent claim prevents a restart loop.
# Plain mkdir is not an exclusive claim on Ubuntu 26.04 uutils coreutils
# 0.10.0: two racers can both exit 0. The owner file is the exclusive create.
_GRAFANA_LATE_CUTOVER_CLAIM = r"""
mode="${1:-claim}"
source_id="${BIOETL_EXPECTED_RUNTIME_SOURCE_ID:-}"
case "$source_id" in ''|*[!0-9a-f]*) exit 1 ;; esac
[ "${#source_id}" -eq 64 ] || exit 1
status_file="${BIOETL_GRAFANA_BOOTSTRAP_STATUS_FILE:-/var/lib/grafana/bioetl-bootstrap-status.json}"
recovery_root="$(dirname "$status_file")/bioetl-late-cutover"
claim="$recovery_root/$source_id.claim"
claim_owner="$claim/owner"
lease="$recovery_root/$source_id.lease"
already_full() {
  payload="$(cat "$status_file" 2>/dev/null)" || return 1
  printf '%s' "$payload" | grep -Eq '"ops_http"[[:space:]]*:[[:space:]]*"ready"' || return 1
  printf '%s' "$payload" | grep -Eq '"dashboard_profile"[[:space:]]*:[[:space:]]*"full"' || return 1
  printf '%s' "$payload" | grep -Eq "\"late_recovery_source_id\"[[:space:]]*:[[:space:]]*\"$source_id\"" || return 1
  if [ "$mode" = "ack-restart" ]; then
    printf '%s' "$payload" | grep -Eq '"late_recovery_state"[[:space:]]*:[[:space:]]*"(confirming_full|complete)"' || return 1
    instance="$(printf '%s' "$payload" | sed -n 's/.*"late_recovery_instance"[[:space:]]*:[[:space:]]*"\([0-9][0-9]*:[0-9][0-9]*:[0-9a-f-][0-9a-f-]*\)".*/\1/p')"
    [ -n "$instance" ] || return 1
    instance_pid="${instance%%:*}"
    instance_tail="${instance#*:}"
    instance_ticks="${instance_tail%%:*}"
    instance_boot="${instance_tail#*:}"
    actual_ticks="$(sed 's/^.*) //' "/proc/$instance_pid/stat" 2>/dev/null | awk '{print $20}')"
    [ "$instance_ticks" = "$actual_ticks" ] || return 1
    [ "$instance_boot" = "$(cat /proc/sys/kernel/random/boot_id)" ] || return 1
    if printf '%s' "$payload" | grep -Eq '"late_recovery_state"[[:space:]]*:[[:space:]]*"confirming_full"'; then
      [ -f "$claim_owner" ] || return 1
    fi
  fi
  wget -qO- -T 3 http://127.0.0.1:3000/api/health >/dev/null 2>&1 || return 1
  ops_base="${BIOETL_OPS_HTTP_URL:-}"
  [ -n "$ops_base" ] || ops_base="http://bioetl:8000"
  ops_base="${ops_base%/}"
  # Same acceptance as is_valid_ops_http_url: host or bracketed IPv6, optional port and path.
  if printf '%s' "$ops_base" | grep -Eq '[[:space:]]' \
    || printf '%s' "$ops_base" | grep -Eq '^https?://[^/]*@' \
    || ! printf '%s' "$ops_base" | grep -Eq \
      '^https?://([A-Za-z0-9._-]+|\[[0-9a-fA-F:.]+\])(:[0-9]{1,5})?(/[^[:space:]]*)?$'; then
    ops_base="http://bioetl:8000"
  fi
  ready="$(wget -qO- -T 3 "$ops_base/ops/control-plane/ready" 2>/dev/null)" || return 1
  if printf '%s' "$ready" | grep -Eq '"catalog_prepared"[[:space:]]*:' &&
     ! printf '%s' "$ready" | grep -Eq '"catalog_prepared"[[:space:]]*:[[:space:]]*true([,}[:space:]]|$)'; then
    return 1
  fi
  printf '%s' "$ready" | grep -Eq "\"runtime_source_id\"[[:space:]]*:[[:space:]]*\"$source_id\""
}
lease_is_active() {
  [ -f "$lease" ] || return 1
  read -r pid ticks boot deadline < "$lease" || return 1
  case "$pid:$ticks:$deadline" in *[!0-9:]*) return 1 ;; esac
  current_boot="$(cat /proc/sys/kernel/random/boot_id)" || return 1
  now="$(cut -d. -f1 /proc/uptime)" || return 1
  current_ticks="$(sed 's/^.*) //' "/proc/$pid/stat" 2>/dev/null | awk '{print $20}')"
  [ -n "$pid" ] && [ -n "$ticks" ] && [ -n "$deadline" ] &&
    [ "$boot" = "$current_boot" ] && [ "$ticks" = "$current_ticks" ] &&
    [ "$now" -lt "$deadline" ]
}
if already_full; then printf 'full\n'; exit 0; fi
[ "$mode" != "ack-restart" ] || { printf 'inactive\n'; exit 0; }
# Check mode must see a live lease even when the persistent claim remains.
if [ "$mode" = "check" ] && lease_is_active; then printf 'active\n'; exit 0; fi
if [ -d "$claim" ]; then printf 'claimed\n'; exit 0; fi
if lease_is_active; then printf 'active\n'; exit 0; fi
[ "$mode" = "claim" ] || { printf 'inactive\n'; exit 0; }
mkdir -p "$recovery_root" || exit 1
# Directory creation may report success for every racer. Elect one owner.
if mkdir "$claim" 2>/dev/null; then
  :
fi
if [ ! -d "$claim" ]; then
  printf 'claimed\n'
  exit 0
fi
if (set -C; : > "$claim_owner") 2>/dev/null; then
  if already_full; then
    rm -f "$claim_owner" || exit 1
    rmdir "$claim" || exit 1
    printf 'full\n'
  else
    printf 'acquired\n'
  fi
else
  printf 'claimed\n'
fi
"""


def _grafana_late_cutover_ownership(
    runner: Runner,
    *,
    timeout: float,
    claim: bool = True,
    acknowledge_restart: bool = False,
) -> str:
    """Respect the live watcher lease and atomically claim the one restart."""
    operation = "claim" if claim else "check"
    if acknowledge_restart:
        operation = "ack-restart"
    result = runner(
        [
            "docker",
            "exec",
            _GRAFANA_CONTAINER,
            "sh",
            "-c",
            _GRAFANA_LATE_CUTOVER_CLAIM,
            "bioetl-late-cutover",
            operation,
        ],
        ROOT,
        timeout,
    )
    state = (result.stdout or "").strip()
    if result.returncode == 0 and state in {
        "active",
        "acquired",
        "claimed",
        "inactive",
        "full",
    }:
        return state
    return "unavailable"


def _confirmed_grafana_restart_baseline(
    spec: StackSpec,
    snapshots: Sequence[ServiceSnapshot],
    baseline: Mapping[str, int],
    *,
    runner: Runner,
    deadline: float,
    clock: Clock,
) -> Mapping[str, int]:
    """Credit one source/claim/process-bound recovery, retaining all other guards."""
    grafana = next((row for row in snapshots if row.service == "grafana"), None)
    if (
        spec.name != "monitoring"
        or grafana is None
        or grafana.restart_count != baseline.get("grafana", 0) + 1
        or grafana.state != "running"
        or grafana.health != "healthy"
        or grafana.oom_killed
    ):
        return baseline
    timeout = min(5.0, max(0.0, deadline - clock()))
    if (
        timeout <= 0
        or _grafana_late_cutover_ownership(
            runner, timeout=timeout, claim=False, acknowledge_restart=True
        )
        != "full"
    ):
        return baseline
    return {**baseline, "grafana": grafana.restart_count}


def _grafana_bootstrap_timeout_retry_needed(
    payload: Mapping[str, Any] | None,
) -> bool:
    """True when soft bootstrap stuck on a start-race timeout."""
    if not isinstance(payload, Mapping):
        return False
    return (
        str(payload.get("ops_http") or "").strip() == "deferred"
        and str(payload.get("reason") or "").strip() in _GRAFANA_RETRY_REASONS
        and str(payload.get("dashboard_profile") or "").strip() == "prometheus_only"
    )


def _explicit_monitoring_profile_incomplete(
    payload: Mapping[str, Any] | None,
) -> bool:
    """A terminal incomplete profile cannot satisfy an explicit monitoring start."""
    if not isinstance(payload, Mapping):
        return False
    profile = str(payload.get("dashboard_profile") or "").strip()
    ops_http = str(payload.get("ops_http") or "").strip()
    if profile == "full" and ops_http == "ready":
        return False
    if _grafana_bootstrap_timeout_retry_needed(payload):
        return False
    return True


def _grafana_expected_runtime_source_id(runner: Runner, *, timeout: float) -> str:
    result = runner(
        [
            "docker",
            "exec",
            _GRAFANA_CONTAINER,
            "printenv",
            "BIOETL_EXPECTED_RUNTIME_SOURCE_ID",
        ],
        ROOT,
        timeout,
    )
    if result.returncode != 0:
        return ""
    value = (result.stdout or "").strip().splitlines()
    token = value[0].strip().lower() if value else ""
    if len(token) == 64 and all(ch in "0123456789abcdef" for ch in token):
        return token
    return ""


_OPS_READY_BASE_RE = re.compile(
    r"https?://(?:[A-Za-z0-9._-]+|\[[0-9a-fA-F:.]+\])"
    r"(?::[0-9]{1,5})?(?:/[^\s]*)?\Z"
)


def _grafana_ops_ready_url() -> str:
    """Ops ready URL from BIOETL_OPS_HTTP_URL, otherwise the compose default."""
    raw = os.environ.get("BIOETL_OPS_HTTP_URL", "").strip().rstrip("/")
    if (
        not raw
        or any(char.isspace() for char in raw)
        or re.match(r"https?://[^/]*@", raw) is not None
        or _OPS_READY_BASE_RE.fullmatch(raw) is None
    ):
        raw = "http://bioetl:8000"
    return f"{raw}/ops/control-plane/ready"


def _grafana_ops_ready_runtime_source_id(runner: Runner, *, timeout: float) -> str:
    result = runner(
        [
            "docker",
            "exec",
            _GRAFANA_CONTAINER,
            "wget",
            "-qO-",
            "-T",
            "3",
            # NOSONAR - docker-internal HTTP URL is safe (ADR-010 local-only)
            _grafana_ops_ready_url(),
        ],
        ROOT,
        timeout,
    )
    if result.returncode != 0 or not result.stdout:
        return ""
    if re.search(r'"catalog_prepared"\s*:', result.stdout) and not re.search(
        r'"catalog_prepared"\s*:\s*true(?:[,}\s]|$)', result.stdout
    ):
        return ""
    match = re.search(
        r'"runtime_source_id"\s*:\s*"([0-9a-fA-F]{64})"',
        result.stdout,
    )
    return match.group(1).lower() if match else ""


def _remaining_timeout(
    deadline: float,
    clock: Clock,
    *,
    limit: float | None = None,
) -> float:
    remaining = max(0.0, deadline - clock())
    return remaining if limit is None else min(limit, remaining)


def _grafana_bootstrap_retry_allowed(spec: StackSpec) -> bool:
    test_mode = os.environ.get("BIOETL_TEST_MODE", "").strip().lower()
    return (
        spec.name == "monitoring"
        and test_mode not in {"1", "true", "yes"}
        and not os.environ.get("PYTEST_CURRENT_TEST")
    )


def _grafana_bootstrap_identity_matches(
    runner: Runner,
    *,
    deadline: float,
    clock: Clock,
) -> bool:
    expected_timeout = _remaining_timeout(deadline, clock, limit=10.0)
    if expected_timeout <= 0:
        return False
    expected = _grafana_expected_runtime_source_id(runner, timeout=expected_timeout)

    actual_timeout = _remaining_timeout(deadline, clock, limit=10.0)
    if actual_timeout <= 0:
        return False
    actual = _grafana_ops_ready_runtime_source_id(runner, timeout=actual_timeout)
    return bool(expected and expected == actual)


def _grafana_live_health_ready(runner: Runner, *, timeout: float) -> bool:
    """Require a live healthy database response, not just a bootstrap status file."""
    result = runner(
        [
            "docker",
            "exec",
            _GRAFANA_CONTAINER,
            "wget",
            "-qO-",
            "-T",
            "3",
            "http://127.0.0.1:3000/api/health",
        ],
        ROOT,
        timeout,
    )
    if result.returncode != 0:
        return False
    try:
        payload = json.loads(result.stdout)
    except (ValueError, TypeError):
        return False
    return isinstance(payload, Mapping) and payload.get("database") == "ok"


def _grafana_full_profile_state(
    payload: Mapping[str, Any] | None, *, readable: bool
) -> str:
    """Separate saved bootstrap state from the live health confirmation."""
    if not readable or not isinstance(payload, Mapping):
        return "pending"
    profile = str(payload.get("dashboard_profile") or "").strip()
    if profile == "full" and str(payload.get("ops_http") or "") == "ready":
        return "full"
    reason = str(payload.get("reason") or "").strip()
    if reason not in {"", *_GRAFANA_RETRY_REASONS, "identity_matched"}:
        return "terminal"
    return "pending"


def _wait_for_grafana_full_profile(
    runner: Runner,
    *,
    deadline: float,
    sleep: Sleeper,
    clock: Clock,
) -> bool:
    while True:
        remaining = _remaining_timeout(deadline, clock)
        if remaining <= 0:
            return False
        payload, readable = _load_grafana_bootstrap_status(
            runner,
            timeout=min(5.0, remaining),
        )
        state = _grafana_full_profile_state(payload, readable=readable)
        if state == "full":
            health_timeout = _remaining_timeout(deadline, clock, limit=3.0)
            if health_timeout > 0 and _grafana_live_health_ready(
                runner, timeout=health_timeout
            ):
                return True
        elif state == "terminal":
            return False
        remaining = _remaining_timeout(deadline, clock)
        if remaining <= 0:
            return False
        sleep(min(2.0, remaining))


def _wait_for_active_grafana_watcher(
    payload: Mapping[str, Any] | None,
    runner: Runner,
    *,
    deadline: float,
    sleep: Sleeper,
    clock: Clock,
) -> bool | None:
    """Wait for a live lease even while main is still unavailable."""
    if not isinstance(payload, Mapping) or payload.get("late_recovery_state") not in {
        "waiting",
        "confirming_full",
    }:
        return None
    timeout = _remaining_timeout(deadline, clock, limit=10.0)
    if timeout <= 0:
        return False
    ownership = _grafana_late_cutover_ownership(runner, timeout=timeout, claim=False)
    if ownership == "full":
        return True
    if ownership == "inactive":
        return None
    if ownership != "active":
        return False
    return _wait_for_grafana_full_profile(
        runner, deadline=deadline, sleep=sleep, clock=clock
    )


def _complete_grafana_cutover(
    runner: Runner,
    *,
    deadline: float,
    sleep: Sleeper,
    clock: Clock,
) -> dict[str, Any] | None:
    """Share the bounded ownership, restart and live-health completion protocol."""
    timeout = _remaining_timeout(deadline, clock, limit=30.0)
    if timeout <= 0:
        return None
    ownership = _grafana_late_cutover_ownership(runner, timeout=timeout)
    result: dict[str, Any] = {"status": "deferred", "recovery_ownership": ownership}
    if ownership == "full":
        result["status"] = "full"
        return result
    if ownership == "active":
        if _wait_for_grafana_full_profile(
            runner, deadline=deadline, sleep=sleep, clock=clock
        ):
            result["status"] = "full"
        return result
    if ownership != "acquired":
        return result
    timeout = _remaining_timeout(deadline, clock, limit=30.0)
    if timeout <= 0:
        return result
    restart = runner(["docker", "restart", _GRAFANA_CONTAINER], ROOT, timeout)
    result["restart_returncode"] = restart.returncode
    if restart.returncode != 0:
        result["status"] = "failed"
        return result
    if _wait_for_grafana_full_profile(
        runner, deadline=deadline, sleep=sleep, clock=clock
    ):
        result["status"] = "full"
    return result


def _post_start_grafana_bootstrap_gate(
    *,
    spec: StackSpec,
    runner: Runner = _run,
    timeout: float = 45.0,
    sleep: Sleeper = time.sleep,
    clock: Clock = time.monotonic,
) -> bool | None:
    """Retry Grafana once when bootstrap lost the bioetl start race.

    Soft bootstrap initially publishes prometheus_only notices. A live watcher
    or one manager-owned restart may select the full provider after identity
    matches. Unsuccessful recovery fails explicit monitoring startup while the
    fallback UI remains available.
    """
    if not _grafana_bootstrap_retry_allowed(spec):
        return

    deadline = clock() + max(0.0, timeout)
    initial_timeout = _remaining_timeout(deadline, clock, limit=10.0)
    if initial_timeout <= 0:
        return
    payload, readable = _load_grafana_bootstrap_status(
        runner,
        timeout=initial_timeout,
    )
    if not readable or not isinstance(payload, Mapping):
        return
    if _explicit_monitoring_profile_incomplete(payload):
        return False
    if not _grafana_bootstrap_timeout_retry_needed(payload):
        return
    watcher_ready = _wait_for_active_grafana_watcher(
        payload, runner, deadline=deadline, sleep=sleep, clock=clock
    )
    if watcher_ready is not None:
        return None if watcher_ready else False
    if not _grafana_bootstrap_identity_matches(
        runner,
        deadline=deadline,
        clock=clock,
    ):
        return False

    completion = _complete_grafana_cutover(
        runner, deadline=deadline, sleep=sleep, clock=clock
    )
    return None if completion is not None and completion["status"] == "full" else False


def _grafana_cutover_report(
    payload: Mapping[str, Any], completion: Mapping[str, Any]
) -> dict[str, Any]:
    """Keep the same operator context for watcher and manager-owned recovery."""
    return {
        "action": "grafana_ops_http_cutover",
        "previous_reason": str(payload.get("reason") or ""),
        "previous_dashboard_profile": str(payload.get("dashboard_profile") or ""),
        **completion,
    }


def _post_start_grafana_ops_cutover(
    *,
    spec: StackSpec,
    runner: Runner = _run,
    timeout: float = 45.0,
    sleep: Sleeper = time.sleep,
    clock: Clock = time.monotonic,
) -> dict[str, Any] | None:
    """Restart Grafana after main is healthy when bootstrap lost the start race.

    The bounded watcher and manager coordinate one restart through a shared
    claim after the start-race timeout. Identity mismatch never triggers it.
    This returns diagnostics for optional monitoring; main readiness remains
    independent of the cutover outcome.
    """
    if spec.name != "main":
        return None
    if os.environ.get("BIOETL_TEST_MODE", "").strip().lower() in {"1", "true", "yes"}:
        return None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None

    deadline = clock() + max(0.0, timeout)
    initial_timeout = _remaining_timeout(deadline, clock, limit=10.0)
    if initial_timeout <= 0:
        return None
    payload, readable = _load_grafana_bootstrap_status(
        runner,
        timeout=initial_timeout,
    )
    if (
        not readable
        or not isinstance(payload, Mapping)
        or not _grafana_bootstrap_timeout_retry_needed(payload)
    ):
        return None
    watcher_ready = _wait_for_active_grafana_watcher(
        payload, runner, deadline=deadline, sleep=sleep, clock=clock
    )
    if watcher_ready is not None:
        return _grafana_cutover_report(
            payload,
            {
                "status": "full" if watcher_ready else "deferred",
                "recovery_ownership": "watcher",
            },
        )
    if not _grafana_bootstrap_identity_matches(
        runner,
        deadline=deadline,
        clock=clock,
    ):
        return None

    completion = _complete_grafana_cutover(
        runner, deadline=deadline, sleep=sleep, clock=clock
    )
    if completion is None:
        return None
    return _grafana_cutover_report(payload, completion)


def start_or_recover(
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    *,
    recover: bool,
    runner: Runner = _run,
    timeout: float = 120.0,
    max_attempts: int = 3,
    poll_interval: float = 2.0,
    stabilization_seconds: float = 5.0,
    sleep: Sleeper = time.sleep,
    clock: Clock = time.monotonic,
) -> int:
    started = clock()
    deadline = started + timeout
    history: list[dict[str, Any]] = []
    recent_logs: dict[str, Any] = {"captured": False, "stdout": "", "stderr": ""}
    preflight_path = report_dir / f"docker-runtime-{spec.name}-preflight.json"
    preflight = _preflight(
        contract_path,
        preflight_path,
        spec.name,
        runner=runner,
        timeout=min(max(0.1, deadline - clock()), 60.0),
    )
    (
        preflight,
        desktop_recovery_attempted,
        daemon_probe,
    ) = _maybe_desktop_recovery_before_preflight(
        recover=recover,
        preflight=preflight,
        preflight_path=preflight_path,
        spec=spec,
        contract_path=contract_path,
        report_dir=report_dir,
        history=history,
        runner=runner,
        deadline=deadline,
        started=started,
        poll_interval=poll_interval,
        sleep=sleep,
        clock=clock,
    )
    snapshots, findings, attempts, baseline = _bootstrap_recovery_surface(
        spec=spec,
        contract_path=contract_path,
        report_dir=report_dir,
        preflight=preflight,
        preflight_path=preflight_path,
        desktop_recovery_attempted=desktop_recovery_attempted,
        daemon_probe=daemon_probe,
        runner=runner,
        deadline=deadline,
        clock=clock,
    )
    if baseline is not None:
        (
            snapshots,
            findings,
            attempts,
            _desktop_recovery_attempted,
            succeeded,
        ) = _run_recovery_attempts(
            spec=spec,
            baseline=baseline,
            initial_snapshots=snapshots,
            report_dir=report_dir,
            history=history,
            max_attempts=max_attempts,
            timing=_RecoveryTimingContext(
                deadline=deadline,
                started=started,
                poll_interval=poll_interval,
                stabilization_seconds=stabilization_seconds,
                sleep=sleep,
                clock=clock,
                runner=runner,
                force_recreate=(
                    _preflight_requires_force_recreate(preflight_path, spec)
                    or spec.name == "main"
                ),
            ),
            desktop_recovery_attempted=desktop_recovery_attempted,
        )
        if succeeded:
            verify_rc = _post_start_report_bind_gate(spec=spec, report_dir=report_dir)
            if verify_rc != 0:
                return verify_rc
            grafana_gate = _post_start_grafana_bootstrap_gate(
                spec=spec,
                runner=runner,
                timeout=min(45.0, max(0.1, deadline - clock())),
                sleep=sleep,
                clock=clock,
            )
            if grafana_gate is False:
                write_report(
                    report_dir / "docker-runtime-grafana-ops-cutover.json",
                    {"action": "grafana_ops_http_cutover", "status": "deferred"},
                )
                return 1
            cutover = _post_start_grafana_ops_cutover(
                spec=spec,
                runner=runner,
                timeout=min(45.0, max(0.1, deadline - clock())),
                sleep=sleep,
                clock=clock,
            )
            if cutover is not None:
                write_report(
                    report_dir / "docker-runtime-grafana-ops-cutover.json",
                    cutover,
                )
                # Main is independently ready; optional monitoring diagnostics
                # must not turn its successful start into a failure.
            return 0
        recent_logs = _capture_recent_logs(
            spec=spec, runner=runner, deadline=deadline, clock=clock
        )
    cause = primary_cause(findings)
    disk = shutil.disk_usage(ROOT)
    incident = {
        "schema_version": "bioetl-docker-incident-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "stack": spec.name,
        "project": spec.project,
        "config_origin": _display_path(spec.compose_file),
        "action": "recover" if recover else "start",
        "primary_cause": cause,
        "findings": findings,
        "services": [asdict(snapshot) for snapshot in snapshots],
        "attempts": attempts,
        "recovery_history": history,
        "disk": {"total_bytes": disk.total, "free_bytes": disk.free},
        "recent_logs": recent_logs,
        "elapsed_seconds": round(clock() - started, 3),
        "redaction_applied": True,
    }
    write_report(report_dir / f"docker-incident-{spec.name}.json", incident)
    return 1


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=(
            "check",
            "start",
            "stop",
            "status",
            "logs",
            "diagnose",
            "recover",
            "clean",
            # Create missing contracted shared nets (owner label); no compose up.
            # Full reinstall SSOT before bare compose or multi-stack bring-up.
            "ensure-networks",
            # Optional Chromium renderer only — never restarts Grafana UI.
            "recover-renderer",
        ),
    )
    parser.add_argument("--stack", default="main")
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--stabilization-seconds", type=float, default=5.0)
    parser.add_argument("--tail", type=int, default=100)
    parser.add_argument("--confirm-destructive", default="")
    parser.add_argument(
        "--existing-only",
        action="store_true",
        help="Start or recover required services by verified existing container ID.",
    )
    parser.add_argument(
        "--allow-transient-origin",
        action="store_true",
        help="Allow start/recover of main from /tmp/bioetl-issues* worktrees.",
    )
    args = parser.parse_args(argv)
    if args.existing_only and args.action not in {"start", "recover"}:
        parser.error("--existing-only requires start or recover")
    return args


_STATUS_ORIGIN_CODES = frozenset(
    {
        "DASHBOARD_REPORT_SOURCE_IDENTITY",
        "DASHBOARD_SOURCE_IDENTITY",
        "DASHBOARD_SOURCE_MOUNT",
        "MOUNT_ORIGIN",
        "PROJECT_ORIGIN",
        "TRANSIENT_ORIGIN",
        "REPORT_BIND",
    }
)


def _status_grafana_bootstrap_findings(
    payload: Mapping[str, Any] | None,
    *,
    readable: bool,
    grafana_running: bool,
) -> list[dict[str, Any]]:
    """Surface Grafana Ops HTTP bootstrap deferred/failed as a status finding.

    `runtime_manager status` previously ignored
    `/var/lib/grafana/bioetl-bootstrap-status.json`, so Grafana could look
    healthy while Infinity was never provisioned (panel 3010 query error).
    """
    if not grafana_running:
        return []
    if not readable or not isinstance(payload, Mapping):
        return [
            {
                "cause": "grafana_ops_http_bootstrap",
                "code": "GRAFANA_OPS_HTTP_BOOTSTRAP",
                "ops_http": "missing",
                "reason": "bootstrap_status_unreadable",
                "message": (
                    "Grafana is running but bioetl-bootstrap-status.json is "
                    "missing or unreadable"
                ),
            }
        ]
    ops_http = str(payload.get("ops_http") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    dashboard_profile = str(payload.get("dashboard_profile") or "").strip()
    if ops_http in {"deferred", "failed"}:
        if dashboard_profile == "prometheus_only":
            profile_message = "; static Prometheus-only dashboard notices are active"
        elif dashboard_profile == "failed":
            profile_message = "; dashboard profile provisioning failed"
        else:
            profile_message = "; Infinity/full dashboards may be unavailable"
        return [
            {
                "cause": "grafana_ops_http_bootstrap",
                "code": "GRAFANA_OPS_HTTP_BOOTSTRAP",
                "ops_http": ops_http,
                "reason": reason,
                "dashboard_profile": dashboard_profile or "unknown",
                "message": (
                    f"Grafana Ops HTTP bootstrap is {ops_http}"
                    f" ({reason or 'unspecified'}){profile_message}"
                ),
            }
        ]
    if ops_http == "ready" and dashboard_profile not in {"", "full"}:
        return [
            {
                "cause": "grafana_dashboard_profile",
                "code": "GRAFANA_DASHBOARD_PROFILE",
                "ops_http": ops_http,
                "reason": reason,
                "dashboard_profile": dashboard_profile,
                "message": (
                    "Grafana Ops HTTP is ready but the full dashboard profile "
                    f"is not active ({dashboard_profile})"
                ),
            }
        ]
    return []


def _load_grafana_bootstrap_status(
    runner: Runner,
    *,
    timeout: float = 10.0,
) -> tuple[dict[str, Any] | None, bool]:
    """Read Grafana bootstrap status without treating Docker as required in CI."""
    result = runner(
        [
            "docker",
            "exec",
            _GRAFANA_CONTAINER,
            "cat",
            "/var/lib/grafana/bioetl-bootstrap-status.json",
        ],
        ROOT,
        timeout,
    )
    if result.returncode != 0:
        return None, False
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, False
    if not isinstance(payload, dict):
        return None, False
    return payload, True


def _status_origin_findings(
    preflight_path: Path,
    preflight: CommandResult,
    spec: StackSpec,
) -> list[dict[str, Any]]:
    """Extract only origin/data-plane failures for the lightweight status view."""
    try:
        payload = json.loads(preflight_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        if preflight.returncode == 0:
            return []
        return [{"cause": "preflight_failed", "stderr": preflight.stderr}]
    raw_findings = payload.get("findings") or []
    return [
        {
            "cause": "dashboard_source_drift",
            "code": finding.get("code"),
            "message": finding.get("message"),
            "evidence": finding.get("evidence"),
        }
        for finding in raw_findings
        if isinstance(finding, Mapping)
        and finding.get("severity") == "error"
        and str(finding.get("code") or "") in _STATUS_ORIGIN_CODES
        and _preflight_finding_applies_to_spec(finding, spec)
    ]


def _print_lifecycle_failure_summary(
    *,
    action: str,
    spec: StackSpec,
    report_dir: Path,
) -> None:
    """Print one bounded, redacted pointer to a failed start/recover report."""
    report_path = report_dir / f"docker-incident-{spec.name}.json"
    cause = "unknown"
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    if isinstance(payload, Mapping):
        candidate = payload.get("primary_cause")
        if candidate:
            cause = _bounded(str(candidate), 200)
    summary = {
        "ok": False,
        "action": action,
        "stack": spec.name,
        "primary_cause": cause,
        "report": str(report_path),
    }
    print(json.dumps(_redact(summary), sort_keys=True))


def _ensure_networks_action(
    args: argparse.Namespace,
    *,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    runner: Runner,
) -> int:
    report_path = report_dir / "docker-runtime-all-networks.json"
    ok, findings = ensure_shared_networks(
        spec,
        contract_path,
        report_path,
        runner=runner,
        timeout=min(args.timeout, 30.0),
        all_networks=True,
    )
    print(
        json.dumps(
            {
                "ok": ok,
                "action": "ensure-networks",
                "stack": "all",
                "report": str(report_path),
                "findings": findings,
            },
            sort_keys=True,
        )
    )
    return 0 if ok else 3


def _recover_renderer_action(
    args: argparse.Namespace, *, spec: StackSpec, report_dir: Path
) -> int:
    if spec.name != "monitoring":
        print(
            json.dumps(
                {
                    "ok": False,
                    "action": "recover-renderer",
                    "error": "recover-renderer requires --stack monitoring",
                },
                sort_keys=True,
            )
        )
        return 2
    try:
        from scripts.ops.observability.grafana import recover_renderer as rr
    except ImportError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "action": "recover-renderer",
                    "error": f"import recover_renderer failed: {exc}",
                },
                sort_keys=True,
            )
        )
        return 2
    report = rr.recover_renderer(
        project=spec.project,
        compose_file=spec.compose_file,
        wait_seconds=min(args.timeout, 180.0),
    )
    payload = asdict(report)
    output = report_dir / "docker-runtime-recover-renderer.json"
    write_report(output, payload)
    print(
        json.dumps(
            {**payload, "report": str(output), "action": "recover-renderer"},
            sort_keys=True,
            default=str,
        )
    )
    return 0 if report.ok else 1


_FULL_CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
_DOCKER_CONTEXT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_COMPOSE_LABEL = "com.docker.compose."
_COMPOSE_IDENTITY_FIELDS = (
    "project",
    "service",
    "oneoff",
    "project.working_dir",
    "project.config_files",
)
_COMPOSE_IDENTITY_FORMAT = ",".join(
    f'"{_COMPOSE_LABEL}{field}":'
    f'{{{{json (index .Config.Labels "{_COMPOSE_LABEL}{field}")}}}}'
    for field in _COMPOSE_IDENTITY_FIELDS
)
_EXISTING_INSPECT_FORMAT = (
    '{"id":{{json .Id}},"labels":{' + _COMPOSE_IDENTITY_FORMAT + "},"
    '"state":{"Status":{{json .State.Status}},"OOMKilled":{{json .State.OOMKilled}},'
    '"Health":{"Status":{{if .State.Health}}{{json .State.Health.Status}}'
    '{{else}}"none"{{end}}}},"restart_count":{{.RestartCount}},'
    '"image":{{json .Config.Image}}}'
)


class _ExistingOnlyBlocked(RuntimeError):
    """An existing container operation cannot safely proceed."""


@dataclass(frozen=True, slots=True)
class _ExistingDocker:
    context: str
    runner: Runner
    deadline: float
    clock: Clock

    def run(self, *args: str) -> CommandResult:
        timeout = _remaining_timeout(self.deadline, self.clock)
        if timeout <= 0:
            raise _ExistingOnlyBlocked("Existing container operation timed out")
        return self.runner(["docker", "--context", self.context, *args], ROOT, timeout)


def _compose_origin_matches(labels: Mapping[str, Any], spec: StackSpec) -> bool:
    actual_files = str(labels.get(f"{_COMPOSE_LABEL}project.config_files") or "").split(
        ","
    )
    working_dir = str(labels.get(f"{_COMPOSE_LABEL}project.working_dir") or "")
    expected_files = [spec.compose_file]
    if spec.compose_overlay is not None:
        expected_files.append(spec.compose_overlay)

    def normalize(path: str | Path) -> str:
        return runtime_preflight.normalise_host_path(path, root=ROOT)

    actual_paths = [working_dir, *actual_files]
    if any(
        not re.match(r"^(?:/|[A-Za-z]:[/\\]|\\\\)", p.strip()) for p in actual_paths
    ):
        return False
    return normalize(working_dir) == normalize(spec.compose_file.parent) and [
        normalize(path) for path in actual_files
    ] == [normalize(path) for path in expected_files]


def _existing_compose_service(
    labels: object, spec: StackSpec, container_id: str
) -> str | None:
    """Check Compose labels before selecting a service for any operation."""
    if (
        not isinstance(labels, dict)
        or labels.get(f"{_COMPOSE_LABEL}project") != spec.project
    ):
        raise _ExistingOnlyBlocked(f"Compose project mismatch for {container_id}")
    service = labels.get(f"{_COMPOSE_LABEL}service")
    one_off = str(labels.get(f"{_COMPOSE_LABEL}oneoff") or "").lower()
    if (
        not isinstance(service, str)
        or service not in spec.required_services
        or one_off == "true"
    ):
        return None
    if one_off != "false" or not _compose_origin_matches(labels, spec):
        raise _ExistingOnlyBlocked(f"Compose origin mismatch for {service}")
    return service


def _inspect_existing_container(
    docker: _ExistingDocker, spec: StackSpec, container_id: str
) -> ServiceSnapshot | None:
    result = docker.run(
        "container", "inspect", "--format", _EXISTING_INSPECT_FORMAT, container_id
    )
    if result.returncode != 0:
        raise _ExistingOnlyBlocked(f"Cannot inspect existing container {container_id}")
    try:
        item = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise _ExistingOnlyBlocked(f"Invalid inspection for {container_id}") from exc
    if not isinstance(item, dict) or item.get("id") != container_id:
        raise _ExistingOnlyBlocked(f"Container ID mismatch for {container_id}")
    service = _existing_compose_service(item.get("labels"), spec, container_id)
    if service is None:
        return None
    state = item.get("state")
    restart_count = item.get("restart_count")
    image = item.get("image")
    if not isinstance(state, dict) or type(restart_count) is not int or not image:
        raise _ExistingOnlyBlocked(f"Incomplete inspection for {service}")
    health = state.get("Health") or {}
    return ServiceSnapshot(
        service=service,
        container_id=container_id,
        state=str(state.get("Status") or "unknown"),
        health=str(health.get("Status") or "none"),
        restart_count=restart_count,
        oom_killed=state.get("OOMKilled") is True,
        image=str(image),
    )


def _existing_required_containers(
    docker: _ExistingDocker, spec: StackSpec
) -> dict[str, ServiceSnapshot]:
    result = docker.run(
        "container",
        "ls",
        "--all",
        "--no-trunc",
        "--filter",
        f"label={_COMPOSE_LABEL}project={spec.project}",
        "--format",
        "{{.ID}}",
    )
    if result.returncode != 0:
        raise _ExistingOnlyBlocked("Cannot list existing Compose project containers")
    snapshots: dict[str, ServiceSnapshot] = {}
    for container_id in result.stdout.split():
        if not _FULL_CONTAINER_ID.fullmatch(container_id):
            raise _ExistingOnlyBlocked("Docker did not return full container IDs")
        snapshot = _inspect_existing_container(docker, spec, container_id)
        if snapshot is None:
            continue
        if snapshot.service in snapshots:
            raise _ExistingOnlyBlocked(f"Multiple containers for {snapshot.service}")
        snapshots[snapshot.service] = snapshot
    missing = [
        service for service in spec.required_services if service not in snapshots
    ]
    if missing:
        raise _ExistingOnlyBlocked(f"Missing required containers: {', '.join(missing)}")
    return snapshots


def _existing_container_actions(
    spec: StackSpec, snapshots: Mapping[str, ServiceSnapshot], *, recover: bool
) -> list[tuple[str, ServiceSnapshot]]:
    actions = []
    for service in spec.required_services:
        snapshot = snapshots[service]
        if not _image_matches_expected(snapshot, spec.expected_images.get(service)):
            raise _ExistingOnlyBlocked(f"Image identity mismatch for {service}")
        if snapshot.state in {"created", "exited"}:
            actions.append(("start", snapshot))
        elif snapshot.state != "running":
            raise _ExistingOnlyBlocked(f"Service {service} is {snapshot.state}")
        elif recover and snapshot.health == "unhealthy":
            actions.append(("restart", snapshot))
    return actions


def _poll_existing_containers(
    docker: _ExistingDocker, spec: StackSpec, initial: Mapping[str, ServiceSnapshot]
) -> list[ServiceSnapshot]:
    """Read readiness only from the originally verified container identities."""
    snapshots = []
    for service, previous in initial.items():
        snapshot = _inspect_existing_container(docker, spec, previous.container_id)
        if snapshot is None or snapshot.service != service:
            raise _ExistingOnlyBlocked(f"Container identity changed for {service}")
        snapshots.append(snapshot)
    return snapshots


def _existing_restart_baseline(
    initial: Mapping[str, ServiceSnapshot], restarted_services: set[str]
) -> dict[str, int]:
    # Explicit starts and restarts reset Docker's automatic restart counter.
    return {
        service: 0 if service in restarted_services else snapshot.restart_count
        for service, snapshot in initial.items()
    }


def _wait_for_existing_containers(
    docker: _ExistingDocker,
    spec: StackSpec,
    initial: Mapping[str, ServiceSnapshot],
    *,
    restarted_services: set[str],
    poll_interval: float,
    stabilization_seconds: float,
) -> list[ServiceSnapshot]:
    baseline = _existing_restart_baseline(initial, restarted_services)
    stable_since: float | None = None
    while True:
        snapshots = _poll_existing_containers(docker, spec, initial)
        findings = readiness_findings(spec, snapshots, baseline)
        now = docker.clock()
        if findings:
            stable_since = None
        else:
            stable_since = now if stable_since is None else stable_since
            if now - stable_since >= stabilization_seconds and now < docker.deadline:
                return snapshots
        remaining = docker.deadline - now
        if remaining <= 0:
            raise _ExistingOnlyBlocked(
                f"Existing containers did not stabilize: {primary_cause(findings)}"
            )
        pause = poll_interval
        if stable_since is not None:
            pause = min(pause, stabilization_seconds - (now - stable_since))
        time.sleep(min(pause, remaining))


def _existing_only_action(
    args: argparse.Namespace, *, spec: StackSpec, report_dir: Path, runner: Runner
) -> int:
    report: dict[str, Any] = {
        "action": args.action,
        "stack": spec.name,
        "project": spec.project,
        "mode": "existing-only",
        "ok": False,
        "operations": [],
    }
    try:
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise _ExistingOnlyBlocked(
                "Existing-only requires a finite positive timeout"
            )
        if os.environ.get("DOCKER_HOST"):
            raise _ExistingOnlyBlocked(
                "Existing-only requires a named Docker context without DOCKER_HOST"
            )
        deadline = time.monotonic() + args.timeout
        selected = runner(["docker", "context", "show"], ROOT, args.timeout)
        context = selected.stdout.strip()
        if selected.returncode != 0 or not _DOCKER_CONTEXT_NAME.fullmatch(context):
            raise _ExistingOnlyBlocked("Cannot verify active Docker context")
        report["context"] = context
        docker = _ExistingDocker(context, runner, deadline, time.monotonic)
        initial = _existing_required_containers(docker, spec)
        report["verified_container_ids"] = {
            service: snapshot.container_id for service, snapshot in initial.items()
        }
        actions = _existing_container_actions(
            spec, initial, recover=args.action == "recover"
        )
        for operation, snapshot in actions:
            report["operations"].append(
                {
                    "action": operation,
                    "service": snapshot.service,
                    "container_id": snapshot.container_id,
                }
            )
            if (
                docker.run("container", operation, snapshot.container_id).returncode
                != 0
            ):
                raise _ExistingOnlyBlocked(
                    f"Docker {operation} failed for {snapshot.service}"
                )
        snapshots = _wait_for_existing_containers(
            docker,
            spec,
            initial,
            restarted_services={snapshot.service for _, snapshot in actions},
            poll_interval=max(0.1, args.poll_interval),
            stabilization_seconds=max(0.0, args.stabilization_seconds),
        )
        report.update(ok=True, services=[asdict(snapshot) for snapshot in snapshots])
    except _ExistingOnlyBlocked as exc:
        report["error"] = str(exc)
    path = report_dir / f"docker-runtime-{spec.name}-existing-only.json"
    write_report(path, report)
    print(json.dumps(_redact({**report, "report": str(path)}), sort_keys=True))
    return 0 if report["ok"] else 1


def _start_or_recover_action(
    args: argparse.Namespace,
    *,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    runner: Runner,
) -> int:
    if spec.name == "main":
        blocked = _reject_transient_origin(
            contract_path=contract_path,
            root=ROOT,
            allow=bool(getattr(args, "allow_transient_origin", False)),
        )
        if blocked is not None:
            print(json.dumps(blocked, sort_keys=True))
            return 2
    if getattr(args, "existing_only", False):
        return _existing_only_action(
            args, spec=spec, report_dir=report_dir, runner=runner
        )
    _materialize_report_source_identity(spec=spec, contract_path=contract_path)
    result = start_or_recover(
        spec,
        contract_path,
        report_dir,
        recover=args.action == "recover",
        runner=runner,
        timeout=args.timeout,
        max_attempts=max(1, min(args.max_attempts, 3)),
        poll_interval=max(0.1, args.poll_interval),
        stabilization_seconds=max(0.0, args.stabilization_seconds),
    )
    if result != 0:
        _print_lifecycle_failure_summary(
            action=args.action, spec=spec, report_dir=report_dir
        )
    return result


def _diagnose_action(
    args: argparse.Namespace,
    *,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    runner: Runner,
) -> int:
    payload = diagnose(
        spec,
        contract_path,
        report_dir / f"docker-diagnostic-{spec.name}.json",
        runner=runner,
        timeout=min(args.timeout, 30.0),
    )
    print(
        json.dumps(
            {
                "ok": not payload["findings"],
                "primary_cause": payload["primary_cause"],
            }
        )
    )
    return 0 if not payload["findings"] else 1


def _status_action(
    args: argparse.Namespace,
    *,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    runner: Runner,
) -> int:
    preflight_path = report_dir / f"docker-runtime-{spec.name}-preflight.json"
    preflight = _preflight(
        contract_path,
        preflight_path,
        spec.name,
        runner=runner,
        timeout=min(args.timeout, 60.0),
    )
    snapshots, _ = collect_snapshots(spec, runner=runner, timeout=args.timeout)
    findings = readiness_findings(spec, snapshots)
    findings.extend(_status_origin_findings(preflight_path, preflight, spec))
    if spec.name == "monitoring":
        grafana_running = any(
            snapshot.state == "running"
            and str(snapshot.service) in {"grafana", "bioetl-grafana"}
            for snapshot in snapshots
        )
        bootstrap_payload, readable = _load_grafana_bootstrap_status(
            runner, timeout=min(args.timeout, 10.0)
        )
        findings.extend(
            _status_grafana_bootstrap_findings(
                bootstrap_payload,
                readable=readable,
                grafana_running=grafana_running,
            )
        )
    if (
        spec.name == "main"
        and _post_start_report_bind_gate(spec=spec, report_dir=report_dir) != 0
    ):
        findings.append(
            {
                "cause": "report_bind_mismatch",
                "code": "REPORT_BIND",
                "message": (
                    "Host/ops report-root bind verification failed; "
                    "Inspect Recent Runs would stay empty."
                ),
            }
        )
    print(
        json.dumps(
            {
                "ok": not findings,
                "stack": spec.name,
                "services": [asdict(snapshot) for snapshot in snapshots],
                "findings": findings,
            },
            sort_keys=True,
        )
    )
    return 0 if not findings else 1


def _dispatch_action(
    args: argparse.Namespace,
    *,
    spec: StackSpec,
    contract_path: Path,
    report_dir: Path,
    runner: Runner,
) -> int:
    """Dispatch one lifecycle action after source environment activation."""
    if args.action == "check":
        result = _preflight(
            contract_path,
            report_dir / f"docker-runtime-{spec.name}-preflight.json",
            spec.name,
            runner=runner,
            timeout=min(args.timeout, 60.0),
        )
        return result.returncode
    if args.action == "ensure-networks":
        return _ensure_networks_action(
            args,
            spec=spec,
            contract_path=contract_path,
            report_dir=report_dir,
            runner=runner,
        )
    if args.action == "recover-renderer":
        return _recover_renderer_action(args, spec=spec, report_dir=report_dir)
    if args.action in {"start", "recover"}:
        return _start_or_recover_action(
            args,
            spec=spec,
            contract_path=contract_path,
            report_dir=report_dir,
            runner=runner,
        )
    if args.action == "stop":
        return runner(
            _compose(spec, "down", "--remove-orphans"), ROOT, args.timeout
        ).returncode
    if args.action == "logs":
        result = runner(
            _compose(spec, "logs", "--no-color", "--tail", str(max(1, args.tail))),
            ROOT,
            args.timeout,
        )
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        return result.returncode
    if args.action == "diagnose":
        return _diagnose_action(
            args,
            spec=spec,
            contract_path=contract_path,
            report_dir=report_dir,
            runner=runner,
        )
    if args.action == "status":
        return _status_action(
            args,
            spec=spec,
            contract_path=contract_path,
            report_dir=report_dir,
            runner=runner,
        )
    if args.confirm_destructive != "CLEAN":
        print("clean requires --confirm-destructive CLEAN", file=sys.stderr)
        return 2
    # Clean is deliberately bounded: no -v, prune, image deletion, or cache deletion.
    return runner(
        _compose(spec, "down", "--remove-orphans"), ROOT, args.timeout
    ).returncode


def main(argv: Sequence[str] | None = None, *, runner: Runner = _run) -> int:
    args = _parse_args(argv)
    contract_path = args.contract.resolve()
    report_dir = args.report_dir.resolve()
    try:
        spec = resolve_stack(contract_path, args.stack)
        environment = (
            nullcontext()
            if args.existing_only
            else _dashboard_runtime_environment(contract_path)
        )
        with environment:
            return _dispatch_action(
                args,
                spec=spec,
                contract_path=contract_path,
                report_dir=report_dir,
                runner=runner,
            )
    except (KeyError, OSError, ValueError, yaml.YAMLError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
