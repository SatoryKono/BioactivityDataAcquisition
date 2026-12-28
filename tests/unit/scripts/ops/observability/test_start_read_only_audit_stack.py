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
"""Tests for the fail-closed read-only observability stack launcher."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit


def _load_subject() -> ModuleType:
    path = Path("scripts/ops/observability/start_read_only_audit_stack.py")
    spec = importlib.util.spec_from_file_location("start_read_only_audit_stack", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Response:
    def __init__(self, payload: object) -> None:
        self.payload = payload

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        if isinstance(self.payload, bytes):
            return self.payload
        return json.dumps(self.payload).encode("utf-8")


def test_require_absolute_directory_is_fail_closed(tmp_path: Path) -> None:
    subject = _load_subject()

    assert (
        subject.require_absolute_directory(str(tmp_path), option_name="--data-root")
        == tmp_path.resolve()
    )
    with pytest.raises(ValueError, match="must be an absolute path"):
        subject.require_absolute_directory("relative", option_name="--data-root")
    file_path = tmp_path / "not-a-directory"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="must identify a directory"):
        subject.require_absolute_directory(str(file_path), option_name="--data-root")


def test_bounded_request_timeout_uses_only_remaining_budget() -> None:
    subject = _load_subject()

    assert subject._bounded_request_timeout(
        deadline=2.0,
        monotonic=lambda: 1.75,
    ) == pytest.approx(0.25)
    with pytest.raises(TimeoutError, match="budget exhausted"):
        subject._bounded_request_timeout(
            deadline=2.0,
            monotonic=lambda: 2.0,
        )


@pytest.mark.parametrize("mode", ["valid", "wrong-root", "wrong-id", "foreign-reports"])
def test_start_and_verify_routes_grafana_backend_to_requested_root(
    tmp_path: Path, monkeypatch, mode
) -> None:
    subject = _load_subject()
    roots = {
        key: tmp_path / key.split("/")[-1]
        for key in ("/app/data", "/app/logs", "/app/reports")
    }
    for root in roots.values():
        root.mkdir()
    calls = []

    def plan(actual, image, producer_root):
        assert producer_root == tmp_path
        assert roots == actual
        assert image == "bioetl:obs-123456789abc"
        return {"services": {"bioetl": {"image": image}}}, "a" * 64

    monkeypatch.setattr(subject, "_audit_plan", plan)

    def run(command, **kwargs):
        calls.append((command, kwargs))

    def open_url(url: str, **_kwargs) -> _Response:
        if url == subject.READY_URL:
            return _Response(
                {
                    "data_root": "/wrong" if mode == "wrong-root" else "/app/data",
                    "runtime_source_id": ("b" if mode == "wrong-id" else "a") * 64,
                }
            )
        if url == subject.REPORTS_URL:
            return _Response(
                {
                    "source_identity_status": "healthy",
                    "source_identity_expected": "a" * 64,
                    "source_identity_actual": (
                        "b" if mode == "foreign-reports" else "a"
                    )
                    * 64,
                }
            )
        assert url == subject.CATALOG_URL
        return _Response({"items": []})

    kwargs = {
        "data_root": roots["/app/data"],
        "log_root": roots["/app/logs"],
        "reports_root": roots["/app/reports"],
        "app_image": "bioetl:obs-123456789abc",
        "timeout_seconds": 5,
        "producer_root": tmp_path,
        "run": run,
        "opener": open_url,
    }
    if mode == "valid":
        result = subject.start_and_verify_audit_stack(**kwargs)
        assert result.state is subject.AuditBackendState.VALID_EMPTY
        assert result.item_count == 0
    else:
        with pytest.raises(RuntimeError, match="backend served"):
            subject.start_and_verify_audit_stack(**kwargs)
    command, options = calls[0]
    assert command[:3] == ("docker", "compose", "--project-name")
    assert command[3].startswith("bioetl-audit-")
    assert command[4:] == ("-f", "-", "up", "--no-build", "--pull", "never", "-d")
    assert str(subject.BASE_COMPOSE) not in command
    assert options["capture_output"]
    assert (
        json.loads(options["input"])["services"]["bioetl"]["image"]
        == kwargs["app_image"]
    )
    assert not list(roots["/app/logs"].iterdir())


def test_shared_compose_names_are_forbidden():
    subject = _load_subject()
    for name in ["bioetl-monitoring", "bioetl-main", "bioetl-alertmanager", ""]:
        with pytest.raises(ValueError):
            subject.build_compose_command(name)


def test_audit_plan_disjoins_services_and_confines_mutable_state(tmp_path, monkeypatch):
    subject = _load_subject()
    roots = {
        key: tmp_path / key.split("/")[-1]
        for key in ("/app/data", "/app/logs", "/app/reports")
    }
    for root in roots.values():
        root.mkdir()

    from scripts.ops.runtime.docker import docker_runtime_preflight as preflight

    def verified(release, contract, data, reports, producer):
        assert release == subject.REPO_ROOT
        assert (data, reports) == (roots["/app/data"], roots["/app/reports"])
        assert producer == tmp_path
        return {"BIOETL_RUNTIME_SOURCE_ID": "a" * 64}

    monkeypatch.setattr(preflight, "verified_dashboard_source", verified)

    def base(name):
        return {
            "container_name": "live",
            "networks": {"live": {}},
            "extra_hosts": ["host.docker.internal:host-gateway"],
            "environment": {},
            "ports": ["0.0.0.0:3000:3000"],
            "volumes": [
                {"source": "live", "target": "/var/lib/" + name, "type": "volume"}
            ],
        }

    def load(path, env):
        if path == subject.BASE_COMPOSE:
            return {
                "services": {
                    **{
                        name: base(name)
                        for name in ("prometheus", "pushgateway", "grafana")
                    },
                    "renderer": {},
                }
            }
        if path.name == "alertmanager.yml":
            return {"services": {"alertmanager": base("alertmanager")}}
        return {
            "services": {
                "bioetl": {
                    "build": {},
                    "volumes": [
                        {"source": "ignored", "target": key, "type": "bind"}
                        for key in roots
                    ],
                }
            }
        }

    monkeypatch.setattr(subject, "_checkout_config", load)
    monkeypatch.setattr(subject, "_audit_image_id", lambda _: "sha256:" + "f" * 64)
    plan, source = subject._audit_plan(roots, "bioetl:obs-123456789abc", tmp_path)
    assert len(source) == 64
    for name in ("grafana", "adaptive"):
        env = plan["services"][name]["environment"]
        assert env["GF_DATABASE_QUERY_RETRIES"] == "15"
        assert env["GF_DATABASE_TRANSACTION_RETRIES"] == "15"
        assert env["GF_PLUGINS_PREINSTALL_DISABLED"] == "true"
    for name in ("grafana", "adaptive"):
        from urllib.parse import urlsplit

        callback = urlsplit(
            plan["services"][name]["environment"]["GF_RENDERING_CALLBACK_URL"]
        )
        assert callback.hostname == name
        assert callback.port == 3000
        assert callback.username is None and not callback.query
    assert len(plan["volumes"]) == 5
    assert plan["networks"] == {"audit": {}}
    for name, service in plan["services"].items():
        assert not ({"container_name", "extra_hosts", "build"} & service.keys())
        assert service["networks"] == {"audit": {}}
        assert all(port.startswith("127.0.0.1:") for port in service.get("ports", []))
        for mount in service.get("volumes", []):
            if mount["type"] == "volume":
                assert mount["source"] == name + "-state"
            else:
                assert mount["source"] == str(roots[mount["target"]])
                assert mount["read_only"] == (mount["target"] != "/app/logs")
    (roots["/app/logs"] / "used").touch()
    with pytest.raises(ValueError, match="fresh"):
        subject._audit_plan(roots, "bioetl:obs-123456789abc", tmp_path)


def test_unknown_bind_source_cannot_become_audit_configuration(tmp_path):
    subject = _load_subject()
    foreign = {
        "source": str(tmp_path),
        "target": "/etc/prometheus/rules",
        "type": "bind",
        "read_only": True,
    }
    with pytest.raises(ValueError, match="Foreign"):
        subject._isolated_mounts("prometheus", [foreign], {})


def test_probe_classifies_backend_down(tmp_path: Path) -> None:
    subject = _load_subject()

    def unavailable(*_args: object, **_kwargs: object) -> _Response:
        raise OSError("connection refused")

    result = subject.probe_audit_backend(
        expected_data_root=tmp_path.resolve(),
        opener=unavailable,
    )

    assert result.state is subject.AuditBackendState.DOWN
    assert "connection refused" in result.detail


def test_probe_classifies_backend_timeout(tmp_path: Path) -> None:
    subject = _load_subject()

    def timed_out(*_args: object, **_kwargs: object) -> _Response:
        raise TimeoutError("deadline exceeded")

    result = subject.probe_audit_backend(
        expected_data_root=tmp_path.resolve(),
        opener=timed_out,
    )

    assert result.state is subject.AuditBackendState.TIMEOUT
    assert "deadline exceeded" in result.detail


def test_probe_classifies_backend_wrong_root(tmp_path: Path) -> None:
    subject = _load_subject()
    result = subject.probe_audit_backend(
        expected_data_root=tmp_path.resolve(),
        opener=lambda *_args, **_kwargs: _Response({"data_root": "/wrong"}),
    )

    assert result.state is subject.AuditBackendState.WRONG_ROOT
    assert result.data_root == "/wrong"


def test_probe_classifies_valid_empty_backend(tmp_path: Path) -> None:
    subject = _load_subject()

    def fake_open(url: str, **_kwargs: object) -> _Response:
        if url == subject.READY_URL:
            return _Response({"data_root": str(tmp_path.resolve())})
        assert url == subject.CATALOG_URL
        return _Response({"items": []})

    result = subject.probe_audit_backend(
        expected_data_root=tmp_path.resolve(),
        opener=fake_open,
    )

    assert result.state is subject.AuditBackendState.VALID_EMPTY
    assert result.item_count == 0


def test_probe_classifies_populated_backend(tmp_path: Path) -> None:
    subject = _load_subject()

    def fake_open(url: str, **_kwargs: object) -> _Response:
        if url == subject.READY_URL:
            return _Response({"data_root": str(tmp_path.resolve())})
        assert url == subject.CATALOG_URL
        return _Response({"items": ["chembl_activity", "chembl_assay"]})

    result = subject.probe_audit_backend(
        expected_data_root=tmp_path.resolve(),
        opener=fake_open,
    )

    assert result.state is subject.AuditBackendState.POPULATED
    assert result.item_count == 2


def test_audit_rejects_retagged_app_and_uses_local_image_id(monkeypatch):
    subject = _load_subject()
    revision = "a" * 40
    digest = "sha256:" + "f" * 64

    class Inspect:
        stdout = json.dumps(
            [
                {
                    "Id": digest,
                    "Config": {
                        "Labels": {"org.opencontainers.image.revision": revision}
                    },
                }
            ]
        )

    monkeypatch.setattr(subject.subprocess, "run", lambda *a, **k: Inspect())
    with pytest.raises(ValueError, match="revision"):
        subject._audit_image_id("bioetl:obs-123456789abc")
    assert subject._audit_image_id("bioetl:obs-" + revision[:12]) == digest
