"""Keep local rehearsal resources away from the active deployment."""

from __future__ import annotations

from pathlib import Path

from bioetl.composition.factories.dq.composite_validation import (
    resolve_target_table_paths,
)
from bioetl.composition.factories.storage.factory import (
    get_layer_configs,
    resolve_storage_paths,
)
from bioetl.composition.runtime_builders.config_access import get_settings
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)


def _protect_active_resources(
    checked: dict[str, Path], active_configs_root: Path
) -> None:
    settings = get_settings()
    target = load_pipeline_config_uncached(
        "chembl_target", configs_root=active_configs_root
    )
    assay = load_pipeline_config_uncached(
        "chembl_assay", configs_root=active_configs_root
    )
    composite = load_composite_config("target", configs_root=active_configs_root)
    bronze, silver, gold = get_layer_configs(target)
    _, _, silver_root, gold_root = resolve_storage_paths(settings, bronze, silver, gold)
    workspace = active_configs_root.parent
    protected = tuple(
        path.resolve()
        for path in (
            active_configs_root / "entities/chembl/target.yaml",
            settings.data_dir,
            silver_root,
            gold_root,
            *resolve_target_table_paths(settings, target),
            resolve_target_table_paths(settings, assay)[1],
            workspace / composite.merge.output_silver_path,
            workspace / composite.merge.output_gold_path,
        )
    )
    for path in checked.values():
        if any(
            path == item or path.is_relative_to(item) or item.is_relative_to(path)
            for item in protected
        ):
            raise ValueError(
                "rehearsal resources overlap active canonical data/configuration"
            )
