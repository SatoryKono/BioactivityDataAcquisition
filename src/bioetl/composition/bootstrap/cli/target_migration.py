"""Bind the active target deployment and share migration config validation."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, cast

import yaml

from bioetl.composition.runtime_builders.config_access import resolve_configs_root
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Protocol

    from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
    from bioetl.infrastructure.storage.target_classification_migration import (
        TargetMigrationPaths,
    )

    class ProfileLoader(Protocol):
        def __call__(
            self, config: PipelineYamlConfig, *, dependency_root: Path | None = None
        ) -> LoadedIupharProfile | None: ...

    type TablePathResolver = Callable[[Settings, PipelineYamlConfig], tuple[Path, Path]]
    type SettingsLoader = Callable[[], Settings]
    type ActiveResourceProtector = Callable[[dict[str, Path], Path], None]


EntityDocument = dict[str, object]
_CANONICAL_TARGET_ENTITY = "entities/chembl/target.yaml"


def _entity_document(path: Path) -> EntityDocument:
    value = yaml.safe_load(path.read_bytes())
    if not isinstance(value, dict) or not isinstance(value.get("pipeline"), dict):
        raise ValueError("migration configuration must be a complete entity YAML")
    return cast(EntityDocument, value)


def _without_classification(document: EntityDocument) -> EntityDocument:
    value = deepcopy(document)
    pipeline = cast(EntityDocument, value["pipeline"])
    pipeline.pop("target_classification", None)
    return value


def _require_enrich_v31(pipeline: EntityDocument) -> TargetClassificationYamlConfig:
    classification = TargetClassificationYamlConfig.model_validate(
        pipeline.get("target_classification")
    )
    if classification.mode != "enrich":
        raise ValueError("deployment configuration must select enrich")
    if classification.to_domain().contract_version != "3.1.0":
        raise ValueError(
            "target candidate migration writes physical contract 3.1.0 only; "
            "3.2.0 requires a later migration"
        )
    return classification


def _bind_target_deployment(
    paths: TargetMigrationPaths,
    *,
    settings: Settings | None,
    configs_root: Path | None,
    load_profile: ProfileLoader,
    load_settings: SettingsLoader,
    resolve_table_paths: TablePathResolver,
) -> TargetDeploymentBinding:
    """Permit a classification-only change at the canonical entity path."""
    checked = paths.checked()
    root = resolve_configs_root(configs_root).resolve()
    canonical = (root / _CANONICAL_TARGET_ENTITY).resolve()
    if checked["config"] != canonical or paths.workspace.resolve() != root.parent:
        raise ValueError("migration workspace/config must match the active config root")
    original = _entity_document(canonical)
    deployment = _entity_document(checked["candidate_config"])
    if _without_classification(original) != _without_classification(deployment):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast(EntityDocument, deployment["pipeline"])
    classification = _require_enrich_v31(pipeline)
    baseline = load_pipeline_config_uncached("chembl_target", configs_root=root)
    future = baseline.model_copy(update={"target_classification": classification})
    future = resolve_target_classification_profile(future).resolved_yaml_config
    profile = load_profile(future, dependency_root=paths.workspace)
    if profile is None:
        raise ValueError("deployment has no admitted profile")
    active_settings = settings or load_settings()
    silver, gold = resolve_table_paths(active_settings, future)
    if (silver.resolve(), gold.resolve()) != (checked["silver"], checked["gold"]):
        raise ValueError("deployment resolves different physical target destinations")
    assay = load_pipeline_config_uncached("chembl_assay", configs_root=root)
    assay_gold = resolve_table_paths(active_settings, assay)[1].resolve()
    if assay_gold != checked["assay"]:
        raise ValueError("deployment resolves a different physical assay destination")
    settings_digest = sha256_bytes(
        canonical_json_bytes(
            {
                "data_dir": str(active_settings.data_dir.resolve()),
                "configs_root": str(root),
                "silver": str(silver.resolve()),
                "gold": str(gold.resolve()),
                "assay": str(assay_gold),
            }
        )
    )
    return TargetDeploymentBinding(
        str(canonical),
        sha256_file(canonical),
        sha256_file(checked["candidate_config"]),
        str(silver.resolve()),
        str(gold.resolve()),
        profile.profile_sha256,
        settings_digest,
    )
