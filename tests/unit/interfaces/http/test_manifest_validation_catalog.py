"""Manifest-validation uses both catalogs before declaring a run missing."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

import pytest
from bioetl.interfaces.http import (
    _health_server_control_plane_evidence_scope as scope_module,
)

from bioetl.application.observability.control_plane_evidence.models import (
    unresolved_scope_check,
)
from bioetl.application.observability.control_plane_evidence.service import (
    ControlPlaneEvidenceService,
)
from bioetl.application.observability.control_plane_evidence.service_support import (
    EvidenceScopeContext,
)
from bioetl.domain.types import RunID
from bioetl.interfaces.http._health_server_control_plane_evidence_routing import (
    _service_payload,
    reconcile_manifest_validation_scope,
)
from bioetl.interfaces.http._health_server_control_plane_scope import _IdentityScope

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_validation_read_error_is_unknown_without_exposing_exception(monkeypatch):
    import json

    import bioetl.interfaces.http._health_server_control_plane_evidence_routing as routing

    service = ControlPlaneEvidenceService()

    async def resolved(*_args, **_kwargs):
        return _scope(resolved_via="selected_run_id_not_found"), None

    def fail(_self, **_kwargs):
        raise OSError("private filesystem diagnostic")

    monkeypatch.setattr(routing, "resolve_evidence_scope", resolved)
    monkeypatch.setattr(ControlPlaneEvidenceService, "trust_summary", fail)
    payload = await _service_payload(
        SimpleNamespace(_control_plane_evidence_service=service),
        {},
        endpoint="trust-summary",
    )
    assert payload["rows"][0]["status"] == "UNKNOWN"
    assert payload["rows"][0]["reason"] == "trust_evidence_read_error"
    assert "private filesystem diagnostic" not in json.dumps(payload)


_RUN_ID = "ee3ce1ed-9487-572f-ae24-c98c6f6e3a37"


def _scope(*, resolved_via: str, manifest: object | None = None) -> _IdentityScope:
    return _IdentityScope(
        requested_pipeline=".*",
        selected_pipelines=(".*",),
        selected_run_types=(),
        selected_run_id=_RUN_ID,
        resolved_manifest=manifest,
        resolved_via=resolved_via,
    )


def test_report_catalog_run_without_manifest_is_not_a_missing_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def _identity(run_id: str, scopes: dict[str, tuple[str, ...]], **kwargs: object):
        seen["run_id"] = run_id
        seen["scopes"] = scopes
        seen["store"] = kwargs.get("store")
        return {"run_id": run_id, "pipeline_name": "uniprot_protein"}

    monkeypatch.setattr(
        "bioetl.interfaces.http._health_server_control_plane_evidence_scope.verified_report_identity_for_run",
        _identity,
    )
    store = SimpleNamespace()
    resolved = reconcile_manifest_validation_scope(
        _scope(resolved_via="selected_run_id_not_found"),
        report_store=store,  # type: ignore[arg-type]
    )

    assert resolved.resolved_via == "resolved_without_manifest"
    assert seen["run_id"] == _RUN_ID
    assert seen["scopes"] == {
        "workflow": (),
        "pipeline": (),
        "run_type": (),
        "run_status": (),
    }
    assert seen["store"] is store
    payload = ControlPlaneEvidenceService().manifest_validation(
        scope=EvidenceScopeContext(
            requested_pipeline=resolved.requested_pipeline,
            selected_run_id=resolved.selected_run_id,
            selected_run_types=resolved.selected_run_types,
            resolved_via=resolved.resolved_via,
            manifest=None,
        )
    )
    assert payload["resolved_via"] == "resolved_without_manifest"
    assert payload["rows"] == [
        {
            "check": "manifest_not_recorded",
            "status": "UNKNOWN",
            "reason": "manifest_not_recorded",
            "reason_display": "manifest_not_recorded",
            "detail": (
                "The run is in the report catalog, but its manifest was not recorded."
            ),
        }
    ]


def test_run_absent_from_both_catalogs_stays_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "bioetl.interfaces.http._health_server_control_plane_evidence_scope.verified_report_identity_for_run",
        lambda *_args, **_kwargs: None,
    )
    resolved = reconcile_manifest_validation_scope(
        _scope(resolved_via="selected_run_id_not_found"),
        report_store=SimpleNamespace(),  # type: ignore[arg-type]
    )

    assert resolved.resolved_via == "selected_run_id_not_found"
    check = unresolved_scope_check(resolved.resolved_via)
    assert check.reason == "selected_run_id_not_found"
    assert check.check == "scope_resolution"


def test_manifest_catalog_hit_does_not_consult_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("report catalog must not be read for a manifest hit")

    monkeypatch.setattr(
        "bioetl.interfaces.http._health_server_control_plane_evidence_scope.verified_report_identity_for_run",
        _forbidden,
    )
    manifest = SimpleNamespace(run_id=RunID(UUID(_RUN_ID)))
    resolved = reconcile_manifest_validation_scope(
        _scope(resolved_via="selected_run_id", manifest=manifest),
        report_store=SimpleNamespace(),  # type: ignore[arg-type]
    )

    assert resolved.resolved_via == "selected_run_id"
    assert resolved.resolved_manifest is manifest


def test_missing_report_store_keeps_not_found() -> None:
    resolved = reconcile_manifest_validation_scope(
        _scope(resolved_via="selected_run_id_not_found"),
        report_store=None,
    )
    assert resolved.resolved_via == "selected_run_id_not_found"


@pytest.mark.asyncio
async def test_corrupt_report_catalog_returns_evidence_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import bioetl.interfaces.http._health_server_control_plane_evidence_routing as routing

    scope = _scope(resolved_via="selected_run_id_not_found")

    async def _resolved(*_args: object, **_kwargs: object) -> tuple[object, None]:
        return scope, None

    scheduled: list[str] = []

    async def _to_thread(fn, /, *args, **kwargs):  # type: ignore[no-untyped-def]
        scheduled.append(fn.__name__)
        return fn(*args, **kwargs)

    monkeypatch.setattr(routing, "resolve_evidence_scope", _resolved)
    monkeypatch.setattr(routing.asyncio, "to_thread", _to_thread)
    monkeypatch.setattr(
        scope_module,
        "verified_report_identity_for_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("Persisted selector report is unreadable")
        ),
    )
    payload = await _service_payload(
        SimpleNamespace(  # type: ignore[arg-type]
            _control_plane_evidence_service=object(),
            _run_report_store=object(),
        ),
        {},
        endpoint="manifest-validation",
    )
    assert scheduled == ["reconcile_manifest_validation_scope"]
    assert payload["endpoint"] == "manifest-validation"
    assert payload["status"] == "UNKNOWN"
    rows = payload["rows"]
    assert isinstance(rows, list)
    assert rows[0]["reason"] == "manifest_parse_error"
    assert rows[0]["check"] == "parse"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "resolver_error",
    [
        OSError("unavailable"),
        ValueError("invalid locator"),
        AttributeError("unavailable ports"),
    ],
)
async def test_report_only_run_rejects_source_errors(monkeypatch, resolver_error):
    import bioetl.interfaces.http._health_server_control_plane_evidence_routing as routing
    from bioetl.application.services.evidence_location.resolver import (
        EvidenceLocationResolver,
    )

    async def resolved(*_args, **_kwargs):
        return _scope(resolved_via="selected_run_id_not_found"), None

    def fail_resolve(*_args, **_kwargs):
        raise resolver_error

    monkeypatch.setattr(EvidenceLocationResolver, "resolve", fail_resolve)

    monkeypatch.setattr(routing, "resolve_evidence_scope", resolved)
    monkeypatch.setattr(
        scope_module,
        "verified_report_identity_for_run",
        lambda *_args, **_kwargs: {
            "run_id": _RUN_ID,
            "pipeline_name": "chembl_activity",
        },
    )
    payload = await _service_payload(
        SimpleNamespace(
            _control_plane_evidence_service=ControlPlaneEvidenceService(),
            _run_report_store=object(),
            _evidence_location_resolver=EvidenceLocationResolver(
                locations=None, aliases=None, opener=None
            ),
        ),
        {},
        endpoint="manifest-validation",
    )
    assert payload["resolved_via"] == "resolved_without_manifest"
    assert payload["rows"][0]["reason"] == "manifest_parse_error"
    assert payload["rows"][0]["check"] == "parse"
    assert payload["rows"][0]["status"] == "UNKNOWN"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lookup_code, via, expected_check, expected_reason",
    [
        (
            "found",
            "selected_run_id_not_found",
            "scope_resolution",
            "selected_run_id_not_found",
        ),
        (
            "location_missing",
            "selected_run_id_not_found",
            "scope_resolution",
            "selected_run_id_not_found",
        ),
        (
            "identity_conflict",
            "selected_run_id_not_found",
            "parse",
            "manifest_parse_error",
        ),
        (
            "location_invalid",
            "selected_run_id_not_found",
            "parse",
            "manifest_parse_error",
        ),
        ("found", "selected_run_id", "parse", "manifest_parse_error"),
        (
            "found",
            "resolved_without_manifest",
            "manifest_not_recorded",
            "manifest_not_recorded",
        ),
        (
            "location_missing",
            "resolved_without_manifest",
            "manifest_not_recorded",
            "manifest_not_recorded",
        ),
        (
            "identity_conflict",
            "resolved_without_manifest",
            "parse",
            "manifest_parse_error",
        ),
        (
            "location_invalid",
            "resolved_without_manifest",
            "parse",
            "manifest_parse_error",
        ),
        (
            "context_missing",
            "resolved_without_manifest",
            "parse",
            "manifest_parse_error",
        ),
    ],
)
async def test_bound_missing_uuid_preserves_diagnostic_after_root_validation(
    monkeypatch, lookup_code, via, expected_check, expected_reason
):
    from dataclasses import replace
    from unittest.mock import Mock
    import bioetl.interfaces.http._health_server_control_plane_evidence_routing as routing
    from bioetl.application.services.evidence_location.resolver import (
        EvidenceLocationResolver,
    )

    selected = replace(
        _scope(resolved_via=via),
        requested_pipeline="chembl_activity",
        selected_pipelines=("chembl_activity",),
    )

    async def resolved(*_args, **_kwargs):
        return selected, None

    manifest_read = Mock(return_value=None)
    service_getter = Mock(
        side_effect=AssertionError("missing UUID must not bind evidence ports")
    )
    context = SimpleNamespace(
        get_manifest_by_run_id=manifest_read, get_validation_service=service_getter
    )
    location_reads = []

    def resolve_location(_self, **kwargs):
        location_reads.append(kwargs)
        return SimpleNamespace(
            code=SimpleNamespace(
                value="found" if lookup_code == "context_missing" else lookup_code
            ),
            context=None if lookup_code == "context_missing" else context,
        )

    monkeypatch.setattr(routing, "resolve_evidence_scope", resolved)
    monkeypatch.setattr(
        scope_module, "verified_report_identity_for_run", lambda *_a, **_k: None
    )
    monkeypatch.setattr(EvidenceLocationResolver, "resolve", resolve_location)
    payload = await _service_payload(
        SimpleNamespace(
            _control_plane_evidence_service=ControlPlaneEvidenceService(),
            _run_report_store=object(),
            _runtime_source_id="selected-source",
            _evidence_location_resolver=EvidenceLocationResolver(None, None, None),
        ),
        {},
        endpoint="manifest-validation",
    )
    assert payload["rows"][0]["check"] == expected_check
    assert payload["rows"][0]["reason"] == expected_reason
    assert location_reads == [
        {
            "kind": "pipeline",
            "owner": "chembl_activity",
            "run_id": _RUN_ID,
            "expected_runtime_source_id": "selected-source",
        }
    ]
    service_getter.assert_not_called()
    if lookup_code in {"identity_conflict", "location_invalid", "context_missing"}:
        manifest_read.assert_not_called()
    else:
        manifest_read.assert_called_once_with(_RUN_ID)


@pytest.mark.asyncio
@pytest.mark.parametrize("pipeline", ["chembl_activity", "All", ".*"])
async def test_missing_uuid_keeps_scope_diagnostic_with_real_selected_file_context(
    monkeypatch, tmp_path, pipeline
):
    from dataclasses import replace
    import bioetl.interfaces.http._health_server_control_plane_evidence_routing as routing
    from bioetl.application.services.evidence_location.resolver import (
        EvidenceLocationResolver,
    )
    from bioetl.application.services.run_reports.evidence_location_paths import (
        default_evidence_root_alias_registry,
    )
    from bioetl.composition.control_plane_paths import FileEvidenceReadContextFactory
    from bioetl.infrastructure.control_plane.file_evidence_location_store import (
        FileEvidenceLocationStore,
    )

    selected = replace(
        _scope(resolved_via="selected_run_id_not_found"),
        requested_pipeline=pipeline,
        selected_pipelines=(pipeline,),
    )

    async def resolved(*_args, **_kwargs):
        return selected, None

    monkeypatch.setattr(routing, "resolve_evidence_scope", resolved)
    root = tmp_path / "selected"
    root.mkdir()
    resolver = EvidenceLocationResolver(
        locations=FileEvidenceLocationStore(report_root=tmp_path / "reports"),
        aliases=default_evidence_root_alias_registry(dashboard_data_root=root),
        opener=FileEvidenceReadContextFactory(),
    )
    payload = await _service_payload(
        SimpleNamespace(
            _control_plane_evidence_service=ControlPlaneEvidenceService(),
            _evidence_location_resolver=resolver,
            _run_report_store=None,
        ),
        {},
        endpoint="manifest-validation",
    )
    assert payload["rows"][0]["check"] == "scope_resolution"
    assert payload["rows"][0]["reason"] == "selected_run_id_not_found"
    assert not (tmp_path / "reports").exists()
    assert list(root.rglob("*")) == []


def _nested_report_owner(tmp_path, monkeypatch, source_matches):
    import json

    from bioetl.application.services.evidence_location.resolver import (
        EvidenceLocationResolver,
    )
    from bioetl.application.services.run_reports.evidence_location_paths import (
        default_evidence_root_alias_registry,
    )
    from bioetl.composition.control_plane_paths import FileEvidenceReadContextFactory
    from bioetl.domain.control_plane import RunManifest
    from bioetl.domain.control_plane.run_evidence_location import (
        build_run_evidence_location,
    )
    from bioetl.domain.types import RunType
    from bioetl.infrastructure.control_plane.file_evidence_location_store import (
        FileEvidenceLocationStore,
    )

    owner = "chembl_activity"
    alias = tmp_path / "data"
    nested = alias / "nested"
    nested.mkdir(parents=True)
    reports = tmp_path / "reports"
    report = reports / "pipeline" / owner / _RUN_ID / "pipeline-run-report.json"
    report.parent.mkdir(parents=True)
    report.write_text(
        json.dumps(
            {
                "schema_version": "pipeline_run_report_v1",
                "identity": {
                    "pipeline_name": owner,
                    "run_id": _RUN_ID,
                    "run_type": "incremental",
                    "status": "success",
                    "started_at": "2026-11-13T00:00:00Z",
                },
            }
        ),
        encoding="utf-8",
    )
    opener = FileEvidenceReadContextFactory()
    manifest = RunManifest(
        manifest_id="nested-manifest",
        run_id=RunID(UUID(_RUN_ID)),
        pipeline_name=owner,
        run_type=RunType.INCREMENTAL,
    )
    opener.open(nested, trusted_alias_base=alias).manifest_port.save(manifest)
    locations = FileEvidenceLocationStore(report_root=reports)
    locations.register(
        build_run_evidence_location(
            kind="pipeline",
            owner=owner,
            run_id=_RUN_ID,
            workflow_run_id=None,
            runtime_source_id=("a" if source_matches else "b") * 64,
            root_alias="dashboard_data",
            relative_data_root="nested",
        )
    )
    resolver = EvidenceLocationResolver(
        locations=locations,
        aliases=default_evidence_root_alias_registry(dashboard_data_root=alias),
        opener=opener,
    )
    verifier = scope_module.verified_report_identity_for_run

    def verify(run_id, scopes, **kwargs):
        return verifier(run_id, scopes, root=reports, **kwargs)

    monkeypatch.setattr(scope_module, "verified_report_identity_for_run", verify)
    return owner, manifest, resolver


@pytest.mark.parametrize(
    "pipeline", ["chembl_activity", "All", ".*", "uniprot_protein"]
)
@pytest.mark.parametrize("source_matches", [True, False])
def test_report_owned_nested_locator_preserves_selector_and_source(
    tmp_path, monkeypatch, pipeline, source_matches
):
    """Verified report ownership must select a real nested root for All tokens."""
    from bioetl.composition.observability_runtime import create_run_report_store

    owner, manifest, resolver = _nested_report_owner(
        tmp_path, monkeypatch, source_matches
    )
    scope = _IdentityScope(
        requested_pipeline=pipeline,
        selected_pipelines=(pipeline,),
        selected_run_types=("incremental",),
        selected_run_id=_RUN_ID,
        resolved_manifest=None,
        resolved_via="selected_run_id_not_found",
    )
    selected = reconcile_manifest_validation_scope(
        scope,
        report_store=create_run_report_store(),
    )
    assert selected.requested_pipeline == pipeline
    assert selected.selected_pipelines == (pipeline,)
    host = SimpleNamespace(
        _evidence_location_resolver=resolver, _runtime_source_id="a" * 64
    )
    service = ControlPlaneEvidenceService()
    if pipeline == "uniprot_protein":
        with pytest.raises(ValueError, match="identity does not match"):
            scope_module._bind_selected_validation(host, selected, service)
    elif not source_matches:
        with pytest.raises(ValueError, match="unavailable"):
            scope_module._bind_selected_validation(host, selected, service)
    else:
        bound, _ = scope_module._bind_selected_validation(host, selected, service)
        assert bound.resolved_manifest == manifest
        assert bound.requested_pipeline == pipeline


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        "retention-compliance",
        "lineage-validation",
        "manifest-validation",
        "trust-summary",
        "failure-reasons",
        "checkpoint-validation",
    ],
)
async def test_nested_validation_uses_the_same_exact_owner_for_all_and_concrete(
    tmp_path, monkeypatch, endpoint
):
    from unittest.mock import AsyncMock, Mock

    from bioetl.interfaces.http._health_server_control_plane_evidence_routing import (
        _checkpoint_payload,
    )
    from bioetl.interfaces.http.health_server import (
        HealthServer,
        HealthServerControlPlaneDeps,
    )
    from tests.helpers.control_plane import InMemoryRunManifestStore

    owner, manifest, resolver = _nested_report_owner(tmp_path, monkeypatch, True)
    checkpoint = Mock()
    checkpoint.load_for_manifest_id = AsyncMock(return_value=None)
    checkpoint.load_for_run = AsyncMock(return_value=None)
    select_checkpoint = Mock(return_value=checkpoint)
    global_service = Mock(wraps=ControlPlaneEvidenceService())
    host = HealthServer(
        control_plane=HealthServerControlPlaneDeps(
            run_manifest_port=InMemoryRunManifestStore(),
            control_plane_evidence_service=global_service,
            evidence_location_resolver=resolver,
            runtime_source_id="a" * 64,
            checkpoint_port_for_selected_run=select_checkpoint,
        )
    )
    checks = []
    for pipeline in (".*", owner):
        q = {"pipeline": pipeline, "run_type": ".*", "run_id": _RUN_ID}
        if endpoint == "checkpoint-validation":
            payload = await _checkpoint_payload(host, q)
            select_checkpoint.assert_called_with(owner, _RUN_ID, "a" * 64)
            checkpoint.load_for_manifest_id.assert_awaited_with(manifest.manifest_id)
            checkpoint.load_for_run.assert_awaited_with(owner, manifest.run_id)
        else:
            payload = await _service_payload(host, q, endpoint=endpoint)
        assert payload["run_id"] == _RUN_ID
        assert payload["resolved_via"] == "selected_run_id"
        assert payload["rows"]
        checks.append([(r.get("status"), r.get("reason")) for r in payload["rows"]])
    assert checks[0] == checks[1]
    assert not global_service.mock_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", [True, False])
async def test_checkpoint_lookup_requires_verified_selected_root(
    tmp_path, monkeypatch, missing
):
    from unittest.mock import Mock

    from bioetl.interfaces.http._health_server_control_plane_evidence_routing import (
        _checkpoint_payload,
    )
    from bioetl.interfaces.http.health_server import (
        HealthServer,
        HealthServerControlPlaneDeps,
    )
    from tests.helpers.control_plane import InMemoryRunManifestStore

    _, _, resolver = _nested_report_owner(tmp_path, monkeypatch, False)
    if missing:
        monkeypatch.setattr(
            scope_module, "verified_report_identity_for_run", lambda *a, **kw: None
        )
    select = Mock(side_effect=AssertionError("unverified checkpoint"))
    host = HealthServer(
        control_plane=HealthServerControlPlaneDeps(
            run_manifest_port=InMemoryRunManifestStore(),
            control_plane_evidence_service=ControlPlaneEvidenceService(),
            evidence_location_resolver=resolver,
            runtime_source_id="a" * 64,
            checkpoint_port_for_selected_run=select,
        )
    )
    result = await _checkpoint_payload(
        host, {"pipeline": ".*", "run_type": ".*", "run_id": _RUN_ID}
    )
    assert result["status"] == "UNKNOWN"
    assert result["rows"][0]["reason"] == (
        "selected_run_id_not_found" if missing else "checkpoint_parse_error"
    )
    select.assert_not_called()
