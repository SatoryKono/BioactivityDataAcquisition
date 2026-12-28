"""Build or compare a local observability release receipt without starting services.

Use in a clean, complete release checkout. The Docker preflight covers host
health separately. Never persist the expanded Compose configuration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from scripts.ops.observability.grafana.generate_prometheus_only_dashboards import (
    render_notices,
)
from scripts.ops.observability.grafana.render_nav_bus import (
    build_adaptive_profile_outputs,
    collect_adaptive_profile_drift,
)
from scripts.ops.runtime.docker.docker_runtime_preflight import (
    DEFAULT_CONTRACT,
    dashboard_source_environment,
)

ROOT = Path(__file__).resolve().parents[4]
STACKS = (
    "docker-compose.yml",
    "docker-compose.monitoring.yml",
    "scripts/ops/runtime/docker/compose/alertmanager.yml",
)
SELECTOR = "grafana/plugins/bioetl-selectorshell-panel/dist-adaptive"
CHROME = "grafana/plugins/bioetl-compactchrome-app"
MODELS = ("dashboards", "dashboards-adaptive", "dashboards-prometheus-only")
STATE = {"/app/reports", "/app/data", "/app/logs"}
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
Json = dict[str, Any]


def _run(*args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        env=env,
        timeout=90,
    ).stdout.strip()


def _read(root: Path, relative: str) -> bytes:
    path = root / relative
    if (
        not path.is_relative_to(root)
        or path.resolve(strict=True) != path
        or ".." in path.parts
    ):
        raise ValueError("Unexpected link or external release file")
    return path.read_bytes()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _check_bundle(root: Path) -> None:
    provenance = json.loads(_read(root, SELECTOR + "/build-provenance.json"))
    for name, digest in provenance["inputs_sha256_lf"].items():
        if _sha(_read(root, name).replace(b"\r\n", b"\n")) != digest:
            raise ValueError("Selector Shell source drift")
    for name, digest in provenance["outputs_sha256"].items():
        if _sha(_read(root, SELECTOR + "/" + name)) != digest:
            raise ValueError("Selector Shell output drift")
    if (
        "module.js" not in provenance["outputs_sha256"]
        or not provenance["inputs_sha256_lf"]
    ):
        raise ValueError("Missing Selector Shell provenance")


def _models(root: Path) -> Json:
    _check_bundle(root)
    if collect_adaptive_profile_drift(build_adaptive_profile_outputs(root), root=root):
        raise ValueError("Adaptive profile drift")
    if not render_notices(root, check=True):
        raise ValueError("Fallback notice drift")
    result = {}
    for directory in MODELS:
        entries = {}
        for path in sorted((root / "grafana" / directory).rglob("*.json")):
            if path.name == "profile.json" and directory == "dashboards-adaptive":
                continue
            raw = _read(root, path.relative_to(root).as_posix())
            uid = json.loads(raw)["uid"]
            if uid in entries or not uid:
                raise ValueError("Missing or duplicate dashboard UID")
            entries[uid] = _sha(raw)
        result[directory] = entries
    native, adaptive, fallback = (set(result[key]) for key in MODELS)
    if (
        len(native) != 7
        or adaptive != native
        or len(fallback) != 5
        or not fallback < native
    ):
        raise ValueError("Inconsistent dashboard set")
    return result


def _verify_image(name: str, image: Json, expected: str, revision: str) -> str:
    config_id = str(image.get("Id", ""))
    if not DIGEST.fullmatch(config_id):
        raise ValueError("Invalid image identity")
    if name == "bioetl":
        labels = image["Config"].get("Labels") or {}
        if labels.get("org.opencontainers.image.revision") != revision:
            raise ValueError("Ops image revision drift")
    else:
        digest = expected.partition("@")[2]
        if not DIGEST.fullmatch(digest) or not any(
            value.endswith("@" + digest) for value in image.get("RepoDigests") or []
        ):
            raise ValueError(f"Image drift for {name}")
    return config_id


def _binds(root: Path, service: Json, state: dict[str, Path]) -> dict[str, str]:
    result = {}
    for mount in service.get("volumes", []):
        target = mount["target"]
        if target in result:
            raise ValueError("Duplicate mount")
        if mount["type"] == "volume":
            result[target] = "volume:" + mount["source"]
            continue
        if mount["type"] != "bind":
            raise ValueError("Unknown mount type")
        source = Path(mount["source"]).resolve(strict=target != "/app/logs")
        if target in STATE:
            if source != state[target] or (
                target != "/app/logs" and not mount.get("read_only")
            ):
                raise ValueError("Unexpected external state binding")
            result[target] = "external:" + _sha(source.as_posix().encode())
        else:
            if not source.is_relative_to(root) or not mount.get("read_only"):
                raise ValueError("Foreign or writable configuration")
            result[target] = source.relative_to(root).as_posix()
    return result


def _require_mounts(actual: dict[str, str], expected: dict[str, str]) -> None:
    if not expected.items() <= actual.items():
        raise ValueError("Missing or incorrect component mount")


def _verify_inputs(services: Json, origin: str, profile: str) -> None:
    if set(services) != {
        "bioetl",
        "prometheus",
        "grafana",
        "pushgateway",
        "renderer",
        "alertmanager",
    }:
        raise ValueError("Incomplete service set")
    app = services["bioetl"]
    grafana = services["grafana"]
    expected = "grafana/provisioning/" + profile
    if (
        app["identity"] != origin
        or grafana["identity"] != origin
        or not STATE <= app["mounts"].keys()
        or app["mounts"].get("/app/configs") != "configs"
    ):
        raise ValueError("Unverified dashboard source")
    if (
        services["prometheus"]["mounts"].get("/etc/prometheus/rules")
        != "grafana/prometheus-rules"
    ):
        raise ValueError("Wrong Prometheus rules directory")
    _require_mounts(
        services["prometheus"]["mounts"],
        {"/etc/prometheus/prometheus.yml": "grafana/prometheus.yml"},
    )
    _require_mounts(
        services["alertmanager"]["mounts"], {"/etc/bioetl-grafana": "grafana"}
    )
    mounts = grafana["mounts"]
    _require_mounts(
        mounts,
        {
            "/etc/bioetl-grafana/dashboard-models/" + name: "grafana/" + name
            for name in MODELS
        },
    )
    _require_mounts(
        mounts,
        {
            "/etc/bioetl-grafana/dashboard-providers/prometheus-only": "grafana/provisioning/dashboards-prometheus-only",
            "/etc/bioetl-grafana/datasources-core": "grafana/provisioning/datasources-core",
            "/usr/local/bin/bioetl-bootstrap-grafana.sh": "grafana/scripts/bootstrap-datasources.sh",
            "/etc/grafana/provisioning/plugins/bioetl-compactchrome.yaml": "grafana/provisioning/plugins/bioetl-compactchrome.yaml",
        },
    )
    if mounts.get("/etc/bioetl-grafana/dashboard-providers/full") != expected:
        raise ValueError("Wrong full dashboard profile")
    if (
        mounts.get("/var/lib/grafana/plugins/bioetl-selectorshell-panel") != SELECTOR
        or mounts.get("/var/lib/grafana/plugins/bioetl-compactchrome-app") != CHROME
    ):
        raise ValueError("Wrong local plugin mount")


def _stack(
    path: str, env: dict[str, str], state: dict[str, Path], app_image: str
) -> Json:
    rendered = json.loads(
        _run("docker", "compose", "-f", path, "config", "--format", "json", env=env)
    )
    info = {}
    for name, svc in rendered["services"].items():
        ref = app_image if name == "bioetl" else svc["image"]
        image = json.loads(_run("docker", "image", "inspect", "--", ref))[0]
        version = _verify_image(name, image, ref, env["OBS_RELEASE_REVISION"])
        item: Json = {"image_id": version, "mounts": _binds(ROOT, svc, state)}
        item["volumes"] = {
            v["target"]: rendered["volumes"][v["source"]]["name"]
            for v in svc.get("volumes", [])
            if v["type"] == "volume"
        }
        if name != "bioetl":
            item["digest"] = ref.partition("@")[2]
        if name in {"bioetl", "grafana"}:
            field = (
                "BIOETL_RUNTIME_SOURCE_ID"
                if name == "bioetl"
                else "BIOETL_EXPECTED_RUNTIME_SOURCE_ID"
            )
            item["identity"] = svc["environment"][field]
        info[name] = item
    return info


def build(app_image: str, data: Path, reports: Path, profile: str) -> Json:
    """Require a complete clean release tree, then return only safe identity fields."""
    if (
        _run("git", "status", "--porcelain")
        or _run("git", "config", "--get", "--default=false", "core.sparseCheckout")
        == "true"
    ):
        raise ValueError("Require a clean full release checkout")
    revision = _run("git", "rev-parse", "HEAD")
    state = {
        "/app/reports": reports.resolve(strict=True),
        "/app/data": data.resolve(strict=True),
        "/app/logs": ROOT / "logs",
    }
    explicit = {
        "BIOETL_DASHBOARD_DATA_ROOT": str(data.resolve()),
        "BIOETL_DASHBOARD_REPORT_ROOT": str(reports.resolve()),
    }
    contract = yaml.safe_load(_read(ROOT, DEFAULT_CONTRACT.as_posix()))
    identity = dashboard_source_environment(
        ROOT, contract, process_environment=explicit, repository_environment={}
    )
    env = {
        **os.environ,
        **identity,
        "OBS_RELEASE_REVISION": revision,
        "BIOETL_GRAFANA_DASHBOARD_PROFILE_DIR": str(
            ROOT / "grafana/provisioning" / profile
        ),
    }
    services = {}
    for path in STACKS:
        stack = _stack(path, env, state, app_image)
        if services.keys() & stack.keys():
            raise ValueError("Overlapping services")
        services.update(stack)
    _verify_inputs(services, identity["BIOETL_RUNTIME_SOURCE_ID"], profile)
    files = {
        key: _sha(_read(ROOT, key))
        for key in (
            *STACKS,
            "Dockerfile.bioetl",
            "grafana/prometheus.yml",
            "grafana/alertmanager.yml",
            "grafana/scripts/bootstrap-datasources.sh",
            "grafana/dashboards-adaptive/profile.json",
            SELECTOR + "/build-provenance.json",
        )
    }
    for directory in (
        "grafana/prometheus-rules",
        "grafana/provisioning",
        SELECTOR,
        CHROME,
    ):
        for p in sorted((ROOT / directory).rglob("*")):
            if p.is_file() and p.suffix in {".yml", ".yaml", ".js", ".json", ".svg"}:
                key = p.relative_to(ROOT).as_posix()
                files[key] = _sha(_read(ROOT, key))
    versions = {
        k: json.loads(_read(ROOT, k + "/plugin.json"))["info"]["version"]
        for k in (SELECTOR, CHROME)
    }
    models = _models(ROOT)
    if _run("git", "rev-parse", "HEAD") != revision or _run(
        "git", "status", "--porcelain"
    ):
        raise ValueError("Checkout changed during inventory")
    return {
        "revision": revision,
        "services": services,
        "profile": profile,
        "files": files,
        "models": models,
        "plugin_versions": versions,
    }


def main() -> int:
    """Print a fresh receipt or require exact equality to a previous receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-image", required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--profile", choices=MODELS[:2], required=True)
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
    try:
        receipt = build(args.app_image, args.data, args.reports, args.profile)
        if args.check and json.loads(_read(ROOT, args.check.as_posix())) != receipt:
            raise ValueError("Release changed")
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
        yaml.YAMLError,
    ) as exc:
        print(f"Observability release blocked ({type(exc).__name__})")
        return 2
    print(json.dumps(receipt, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
