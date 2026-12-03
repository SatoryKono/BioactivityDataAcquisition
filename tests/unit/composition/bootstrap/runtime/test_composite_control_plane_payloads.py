# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for composite control-plane payload builders."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from bioetl.domain.control_plane import RunInputSnapshotRef

from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.runtime._composite_control_plane_payloads import (
    build_composite_launch_context_snapshot,
    build_composite_planned_artifacts,
    build_composite_resolved_config_snapshot,
    build_composite_runtime_config_snapshot,
    build_composite_source_refs,
)


def _build_config() -> SimpleNamespace:
    return SimpleNamespace(
        name="publications",
        seed=SimpleNamespace(pipeline="pubmed_publications"),
        dependencies=[SimpleNamespace(pipeline="crossref_publications")],
        enrichers=[SimpleNamespace(pipeline="openalex_publications")],
        merge=SimpleNamespace(
            output_silver_path="silver/publications",
            output_gold_path="gold/publications",
        ),
    )


def _build_runtime() -> SimpleNamespace:
    return SimpleNamespace(
        resume=True,
        dry_run=False,
        required_only=True,
        force_enricher="openalex_publications",
        seed_limit=50,
        enrich_only=("openalex_publications",),
        use_cached_bronze=True,
        cached_bronze_path="bronze/cache",
        cached_bronze_date="2026-04-01",
        cached_bronze_enrichers=("openalex_publications",),
        cached_bronze_dependencies=("crossref_publications",),
    )


@pytest.mark.unit
def test_build_composite_launch_context_snapshot_returns_runtime_sensitive_fields() -> (
    None
):
    config = _build_config()
    runtime = _build_runtime()

    result = build_composite_launch_context_snapshot(
        config,
        runtime,
        required_persistence_profile="degraded_observable",
    )

    assert result["pipeline_name"] == "publications"
    assert result["execution_context"] == "composite"
    assert result["exact_replay"] is False
    assert result["strict_exact_replay_supported"] is False
    assert result["exact_replay_support_boundary"] == "snapshot_backed_source_runs_only"
    assert result["composite_replay_semantics"] == "rebuild_resume_only"
    assert result["replay_mode"] == "resume"
    assert (
        result["replay_boundary_reason"]
        == "composite_execution_outside_strict_exact_replay_boundary"
    )
    assert result["required_persistence_profile"] == "degraded_observable"
    assert result["run_ledger_enabled"] is True
    assert result["required_only"] is True
    assert result["seed_limit"] == 50
    assert result["enrich_only"] == ["openalex_publications"]
    assert result["cached_bronze_dependencies"] == ("crossref_publications",)


@pytest.mark.unit
def test_target_launch_context_captures_scoped_dependency_by_value() -> None:
    config = _build_config()
    config.name = "composite_target"
    dependency = {"target_config": {"mode": "shadow"}, "profile_sha256": "identity"}
    token = bind_target_classification_dependency(dependency)
    try:
        result = build_composite_launch_context_snapshot(
            config, _build_runtime(), required_persistence_profile="degraded_observable"
        )
        dependency["target_config"]["mode"] = "enrich"
        assert result["target_classification_dependency"] == {
            "target_config": {"mode": "shadow"},
            "profile_sha256": "identity",
        }
        config.name = "composite_publication"
        assert (
            "target_classification_dependency"
            not in build_composite_launch_context_snapshot(
                config,
                _build_runtime(),
                required_persistence_profile="degraded_observable",
            )
        )
    finally:
        reset_target_classification_dependency(token)


@pytest.mark.unit
def test_build_composite_source_refs_preserves_seed_dependency_and_enricher_order() -> (
    None
):
    config = _build_config()

    result = build_composite_source_refs(config)

    assert [ref.pipeline_name for ref in result] == [
        "pubmed_publications",
        "crossref_publications",
        "openalex_publications",
    ]
    assert [(ref.provider, ref.entity) for ref in result] == [
        ("pubmed", "publications"),
        ("crossref", "publications"),
        ("openalex", "publications"),
    ]


@pytest.mark.unit
def test_build_composite_source_refs_accepts_manifest_backed_snapshot_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _build_config()
    runtime = _build_runtime()
    runtime.use_cached_bronze = False
    runtime.replay_of_manifest_id = "manifest-parent-1"
    manifest_snapshot = RunInputSnapshotRef(
        snapshot_id="sha256:manifest-snapshot",
        content_hash="manifest-snapshot",
        immutable_uri="bronze://pubmed/publications/manifest.jsonl.zst",
    )
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.runtime._composite_control_plane_payloads.resolve_manifest_input_snapshot_refs",
        lambda **_: (manifest_snapshot,),
    )

    result = build_composite_source_refs(
        config,
        runtime=runtime,
        settings=SimpleNamespace(),
    )

    assert all(ref.input_snapshots == (manifest_snapshot,) for ref in result)


@pytest.mark.unit
def test_build_composite_planned_artifacts_returns_silver_then_gold_targets() -> None:
    config = _build_config()

    result = build_composite_planned_artifacts(config)

    assert [(artifact.layer, artifact.path) for artifact in result] == [
        ("silver", "silver/publications"),
        ("gold", "gold/publications"),
    ]


@pytest.mark.unit
def test_build_composite_runtime_config_snapshot_normalizes_sequences() -> None:
    runtime = _build_runtime()

    result = build_composite_runtime_config_snapshot(runtime)

    assert result["resume"] is True
    assert result["enrich_only"] == ["openalex_publications"]
    assert result["cached_bronze_enrichers"] == ["openalex_publications"]
    assert result["cached_bronze_dependencies"] == ["crossref_publications"]


@pytest.mark.unit
def test_build_composite_resolved_config_snapshot_normalizes_nested_payloads() -> None:
    config = _build_config()

    result = build_composite_resolved_config_snapshot(config)

    assert result["name"] == "publications"
    assert result["seed"] == {"pipeline": "pubmed_publications"}
    assert result["dependencies"] == [{"pipeline": "crossref_publications"}]
    assert result["enrichers"] == [{"pipeline": "openalex_publications"}]
