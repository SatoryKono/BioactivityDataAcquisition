"""Target dependency is shared across bootstrap, execution, and offline replay."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    get_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly import (
    target_classification_runtime as composite_target_binding,
)
from bioetl.composition.bootstrap.runtime import _composite_plan_support as plan_support
from bioetl.composition.bootstrap.runtime._runner_assembly_support import (
    CompositePipelineRunner,
    _TargetBoundCompositeRunner,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    bind_target_replay,
)
from bioetl.composition.bootstrap.runtime.assay_replay_capture import (
    _capture_reviewed_enzyme_sources,
    _capture_target_classification,
)
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.infrastructure.adapters.iuphar.reviewed_enzyme_sources import (
    load_reviewed_enzyme_evidence,
    read_reviewed_enzyme_sources,
)
from bioetl.infrastructure.storage.composite_replay_bundle import digest_bytes

pytestmark = pytest.mark.unit


def test_standalone_binding_loads_target_once_and_workflow_binding_is_reused(
    monkeypatch,
):
    calls = []
    config = load_pipeline_config("chembl_target")
    monkeypatch.setattr(
        composite_target_binding,
        "load_pipeline_config",
        lambda name: calls.append(name) or config,
    )
    monkeypatch.setattr(
        composite_target_binding, "resolve_target_runtime_config", lambda value: value
    )
    monkeypatch.setattr(
        composite_target_binding, "load_target_runtime_profile", lambda value: None
    )
    binding = composite_target_binding.resolve_composite_target_binding(
        "composite_target"
    )
    assert binding == {"target_config": config.model_dump(mode="json")}
    assert calls == ["chembl_target"]
    token = bind_target_classification_dependency(binding)
    try:
        assert (
            composite_target_binding.resolve_composite_target_binding(
                "composite_target"
            )
            == binding
        )
        assert calls == ["chembl_target"]
        assert (
            composite_target_binding.resolve_composite_target_binding("composite_assay")
            is None
        )
    finally:
        reset_target_classification_dependency(token)


def test_bootstrap_uses_one_binding_for_manifest_and_stage_and_restores_scope(
    monkeypatch,
):
    binding = {"target_config": {"version": "original"}}
    resources = SimpleNamespace(
        run_id="id",
        logger=None,
        metrics=None,
        tracer=None,
        lock=None,
        infra_context=None,
    )
    monkeypatch.setattr(
        plan_support, "build_bootstrap_runtime_resources", lambda **_: resources
    )
    calls = []
    monkeypatch.setattr(
        plan_support,
        "resolve_composite_target_binding",
        lambda _: calls.append("resolve") or binding,
    )

    def factories(**_):
        assert get_target_classification_dependency() == binding
        return (lambda: None, lambda *_: None, lambda *_: None)

    def services(**_):
        assert get_target_classification_dependency() == binding
        calls.append("manifest-and-stage")
        return object()

    plan = plan_support.build_composite_bootstrap_plan_impl(
        config=SimpleNamespace(name="composite_target"),
        runtime=object(),
        run_id=None,
        bootstrap_runtime_basics_fn=lambda **_: None,
        build_runner_factories_fn=factories,
        build_support_services_fn=services,
    )
    assert calls == ["resolve", "manifest-and-stage"]
    assert plan.target_classification_dependency == binding
    assert get_target_classification_dependency() is None


@pytest.mark.asyncio
async def test_runner_binds_dependency_during_run_and_restores_scope(monkeypatch):
    binding = {"target_config": {"mode": "pinned"}}
    runner = object.__new__(_TargetBoundCompositeRunner)
    runner._target_dependency = binding

    async def run(_self):
        assert get_target_classification_dependency() == binding
        raise RuntimeError("failure")

    monkeypatch.setattr(CompositePipelineRunner, "run", run)
    outer = bind_target_classification_dependency({"outer": True})
    try:
        with pytest.raises(RuntimeError, match="failure"):
            await runner.run()
        assert get_target_classification_dependency() == {"outer": True}
    finally:
        reset_target_classification_dependency(outer)


def test_replay_capture_uses_binding_and_old_bundles_fail_closed(tmp_path):
    config = load_pipeline_config("chembl_target")
    config = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"mode": "off", "table_contract": "3.0.0"}
            )
        }
    )
    binding = {"target_config": config.model_dump(mode="json"), "pin": "historical"}
    objects = {}
    token = bind_target_classification_dependency(binding)
    try:
        _capture_target_classification(tmp_path, objects)
    finally:
        reset_target_classification_dependency(token)
    envelope = {"pipeline": "composite_target", "objects": objects}
    token = bind_target_replay(tmp_path, envelope)
    try:
        restored = get_target_classification_dependency()
        assert restored["pin"] == "historical"
        assert restored["target_config"] == binding["target_config"]
        assert restored["replay_mode"] == "historical"
    finally:
        reset_target_classification_dependency(token)
    dependency_path = tmp_path / "target-dependency.json"
    altered = json.loads(dependency_path.read_bytes())
    altered["target_config"]["pipeline_name"] = "other_target"
    dependency_path.write_text(json.dumps(altered), encoding="utf-8")
    objects["target-dependency.json"] = digest_bytes(dependency_path.read_bytes())
    with pytest.raises(ValueError, match="dependency_mismatch"):
        bind_target_replay(tmp_path, envelope)
    with pytest.raises(ValueError, match="dependency_missing"):
        bind_target_replay(tmp_path, {"pipeline": "composite_target", "objects": {}})


@pytest.mark.parametrize("original", [None, b"malformed source bytes"])
def test_capture_preserves_missing_or_corrupt_sources_from_classification_snapshot(
    tmp_path, original
):
    source_root = tmp_path / "sources"
    source_root.mkdir()
    source = source_root / "P11172.ebi.json"
    if original is not None:
        source.write_bytes(original)
    snapshot = read_reviewed_enzyme_sources(source_root)

    source.write_bytes(b"changed after snapshot")
    proof = load_reviewed_enzyme_evidence(source_root, snapshot=snapshot)
    assert not proof.form_verified
    assert dict(proof.source_hashes) == (
        {} if original is None else {source.name: digest_bytes(original)}
    )

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    objects = {}
    _capture_reviewed_enzyme_sources(bundle, objects, snapshot)
    key = f"reviewed-enzyme-sources/{source.name}"
    if original is None:
        assert key not in objects
        assert not (bundle / key).exists()
    else:
        assert objects[key] == proof.source_hashes[source.name]
        assert (bundle / key).read_bytes() == original


@pytest.mark.parametrize("binding", [None, {"target_config": "malformed"}])
def test_target_capture_rejects_missing_or_invalid_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, binding: dict[str, object] | None
) -> None:
    from bioetl.composition.bootstrap.runtime import assay_replay_capture

    monkeypatch.setattr(
        assay_replay_capture, "get_target_classification_dependency", lambda: binding
    )
    objects: dict[str, str] = {}
    with pytest.raises(ValueError, match="composite_replay_target_dependency_missing"):
        _capture_target_classification(tmp_path, objects)
    assert not objects
    assert not list(tmp_path.iterdir())


def test_target_capture_requires_reviewed_enzyme_input_for_v36(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bioetl.composition.bootstrap.runtime import assay_replay_capture

    binding: dict[str, object] = {"target_config": {}}
    config = SimpleNamespace(
        model_dump=lambda **_kwargs: {"target_classification": {}},
        target_classification=SimpleNamespace(
            to_domain=lambda: SimpleNamespace(enabled=False, contract_version="3.6.0")
        ),
    )
    monkeypatch.setattr(
        assay_replay_capture, "get_target_classification_dependency", lambda: binding
    )
    monkeypatch.setattr(
        assay_replay_capture, "hydrate_target_runtime_config", lambda _: config
    )
    with pytest.raises(
        ValueError, match="composite_replay_reviewed_enzyme_snapshot_missing"
    ):
        _capture_target_classification(tmp_path, {})
    assert not list(tmp_path.iterdir())
