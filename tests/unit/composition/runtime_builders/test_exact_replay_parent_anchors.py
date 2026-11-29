"""Regression coverage for exact-replay parent locator consistency (#13501)."""

from __future__ import annotations

from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import pytest

from bioetl.composition.runtime_builders import inputs_resolver
from bioetl.composition.runtime_builders import runner_builder
from bioetl.composition.runtime_builders import _run_manifest_refs
from bioetl.composition.runtime_builders.runner_builder_wiring import (
    LegacyRunnerBuilderOverrides,
    resolve_runner_builder_wiring,
)
from bioetl.composition.runtime_builders.input_snapshot_resolution import (
    resolve_replay_parent_manifest,
)
from bioetl.infrastructure.control_plane import FileRunManifestStore
from tests.unit.application.services.run_manifest_test_support import (
    build_source_refs,
    make_run_manifest,
)
from tests.unit.composition.runtime_builders.test_inputs_resolver import (
    _make_context,
    _make_yaml_config,
    _resolver_callables,
)
from tests.unit.composition.runtime_builders.runner_builder_test_support import (
    _build_context,
    _FakeFactory,
    _FakeRegistry,
    _namespace_observability,
)

pytestmark = pytest.mark.unit

PARENT_RUN = UUID("11111111-1111-4111-8111-111111111111")
OTHER_RUN = UUID("22222222-2222-4222-8222-222222222222")


@pytest.fixture
def parent_and_settings(tmp_path: Path):
    settings = SimpleNamespace(
        data_dir=tmp_path,
        bronze_path=tmp_path / "output" / "bronze",
        test_mode=False,
        pipeline=SimpleNamespace(heartbeat_interval=30, health_check_mode="strict"),
    )
    parent = make_run_manifest(
        manifest_id="manifest-parent",
        run_id=PARENT_RUN,
        source_refs=build_source_refs(
            immutable_uri="bronze://2026-01-01/batch_2026-01-01_demo.jsonl.zst"
        ),
    )
    store = FileRunManifestStore(
        base_path=tmp_path / "output" / "control" / "run_manifest"
    )
    store.save(parent)
    store.save(make_run_manifest(manifest_id="manifest-other", run_id=OTHER_RUN))
    return parent, settings


@pytest.mark.parametrize("enabled", [False, True], ids=["automatic", "explicit"])
def test_mismatched_parent_locators_fail_before_cached_bronze_assembly(
    parent_and_settings, enabled: bool
) -> None:
    parent, settings = parent_and_settings
    cached = SimpleNamespace(
        enabled=enabled, bronze_path="bronze", bronze_date="2026-05-08"
    )
    assemble = Mock(return_value=cached)
    ctx = _make_context(
        exact_replay=True,
        replay_of_manifest_id=parent.manifest_id,
        replay_of_run_id=str(OTHER_RUN),
        cached_bronze=cached,
    )

    with pytest.raises(
        (ValueError, RuntimeError),
        match="(?i)(mismatch|conflict|inconsisten|different)",
    ):
        inputs_resolver.prepare_runner_inputs(
            ctx=ctx,
            get_settings_fn=lambda: settings,
            load_pipeline_config_fn=lambda _: _make_yaml_config(),
            build_observability_bundle_fn=lambda **_: SimpleNamespace(
                logger=SimpleNamespace(info=lambda *args, **kwargs: None)
            ),
            **_resolver_callables(assemble_cached_bronze_context_fn=assemble),
        )
    assemble.assert_not_called()


@pytest.mark.parametrize("locator", ["both", "manifest", "run"])
def test_parent_locators_resolve_to_same_parent_ids(
    parent_and_settings, locator: str
) -> None:
    parent, settings = parent_and_settings
    ctx = SimpleNamespace(
        replay_of_manifest_id=parent.manifest_id if locator != "run" else None,
        replay_of_run_id=str(parent.run_id) if locator != "manifest" else None,
    )

    resolved = resolve_replay_parent_manifest(ctx=ctx, settings=settings)

    assert resolved.manifest_id == parent.manifest_id
    assert resolved.run_id == parent.run_id


def test_parent_manifest_rejects_disagreeing_run_locator(parent_and_settings) -> None:
    parent, settings = parent_and_settings
    ctx = SimpleNamespace(
        replay_of_manifest_id=parent.manifest_id,
        replay_of_run_id=str(OTHER_RUN),
    )

    with pytest.raises(
        (ValueError, RuntimeError),
        match="(?i)(mismatch|conflict|inconsisten|different)",
    ):
        resolve_replay_parent_manifest(ctx=ctx, settings=settings)


@pytest.mark.parametrize("locator", ["both", "manifest", "run"])
@pytest.mark.parametrize("explicit_cache", [False, True])
def test_runner_publishes_verified_parent_and_preserves_history(
    parent_and_settings, tmp_path: Path, locator: str, explicit_cache: bool
) -> None:
    parent, settings = parent_and_settings
    parent_path = (
        tmp_path / "output" / "control" / "run_manifest" / "manifest-parent.json"
    )
    before = parent_path.read_bytes()
    bronze_root = settings.bronze_path / "chembl" / "activity"
    bronze_day = bronze_root / "2026-01-01"
    bronze_day.mkdir(parents=True)
    (bronze_day / "batch_2026-01-01_demo.jsonl.zst").write_bytes(b"snapshot-bytes")
    factory = _FakeFactory()
    ctx = _build_context(
        exact_replay=True,
        replay_of_manifest_id=parent.manifest_id if locator != "run" else None,
        replay_of_run_id=str(parent.run_id) if locator != "manifest" else None,
    )
    wiring = resolve_runner_builder_wiring(
        legacy_overrides=LegacyRunnerBuilderOverrides(
            ensure_providers_loaded_fn=lambda: None,
            register_all_pipelines_fn=lambda registry=None: None,
            get_settings_fn=lambda: settings,
            load_pipeline_config_fn=lambda _: SimpleNamespace(
                provider="chembl",
                entity_type="activity",
                version="2.0.0",
                maintenance={"retain_days": 7},
                input_filter=SimpleNamespace(),
                business_primary_keys=["activity_id"],
                technical_primary_key="entity_id",
            ),
            build_observability_bundle_fn=lambda **_: _namespace_observability(),
            assemble_vacuum_settings_fn=lambda **_: "vacuum",
            assemble_runtime_config_fn=lambda **_: SimpleNamespace(
                run_type="incremental", exact_replay=True
            ),
            assemble_filter_config_fn=lambda **_: None,
            assemble_cached_bronze_context_fn=lambda _: SimpleNamespace(
                enabled=explicit_cache,
                bronze_path=str(bronze_root) if explicit_cache else None,
                bronze_date="2026-01-01" if explicit_cache else None,
            ),
        )
    )
    with (
        patch(
            "bioetl.composition.runtime_builders._run_manifest_builder_policy.get_code_revision_provenance",
            return_value=SimpleNamespace(
                git_commit="deadbeef" * 5,
                source_revision_state="clean",
                dependency_lock_hash="sha256:test-lock",
            ),
        ),
        patch.object(
            _run_manifest_refs,
            "resolve_cached_bronze_input_snapshot_refs",
            wraps=_run_manifest_refs.resolve_cached_bronze_input_snapshot_refs,
        ) as read_snapshots,
    ):
        runner_builder.build_pipeline_runner(
            ctx, registry=_FakeRegistry(factory=factory), wiring=wiring
        )
    assert read_snapshots.call_count == 1
    result_path = parent_path.parent / f"{factory.kwargs['manifest_id']}.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["replay_of_run_id"] == str(parent.run_id)
    assert result["replay_of_manifest_id"] == parent.manifest_id
    assert parent_path.read_bytes() == before
