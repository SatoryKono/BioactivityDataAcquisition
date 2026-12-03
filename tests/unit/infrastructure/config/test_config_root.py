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
from __future__ import annotations

from pathlib import Path, PureWindowsPath
from unittest.mock import Mock

import pytest

from bioetl.infrastructure.config import config_root

from bioetl.infrastructure.config._base import get_pipeline_config
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
)
from bioetl.infrastructure.config.config_root import (
    ConfigRootResolver,
    get_default_repo_root,
    resolve_config_subdir,
    resolve_configs_root,
)


pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clear_bioetl_configs_root_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep fallback tests deterministic when BIOETL_CONFIGS_ROOT is exported."""
    monkeypatch.delenv(config_root.BIOETL_CONFIGS_ROOT_ENV, raising=False)


@pytest.mark.parametrize(
    ("explicit_path", "expected"),
    [
        (Path("configs"), False),
        (Path("/tmp/bioetl-configs"), True),
        (PureWindowsPath(r"\configs"), True),
    ],
)
def test_rooted_explicit_path_detection_is_platform_independent(
    explicit_path: Path | PureWindowsPath,
    expected: bool,
) -> None:
    """Classify rooted paths independently of the host platform."""
    assert ConfigRootResolver._is_rooted_explicit_path(explicit_path) is expected


def test_resolve_configs_root_defaults_to_repo_configs_directory() -> None:
    repo_root = get_default_repo_root()

    assert resolve_configs_root() == (repo_root / "configs").resolve()
    assert (repo_root / "pyproject.toml").exists()
    assert (repo_root / "configs").is_dir()


def test_resolve_configs_root_honors_explicit_path() -> None:
    explicit_root = Path("/tmp/bioetl-configs")

    assert resolve_configs_root(explicit_root) == explicit_root


def test_resolve_configs_root_honors_bioetl_configs_root_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bioetl.infrastructure.config.config_root import BIOETL_CONFIGS_ROOT_ENV

    overlay = tmp_path / "overlay-configs"
    (overlay / "entities").mkdir(parents=True)
    monkeypatch.setenv(BIOETL_CONFIGS_ROOT_ENV, str(overlay))

    assert resolve_configs_root() == overlay.resolve()


def test_resolve_configs_root_rejects_non_configs_bioetl_configs_root_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bioetl.infrastructure.config.config_root import BIOETL_CONFIGS_ROOT_ENV

    overlay = tmp_path / "not-a-configs-tree"
    overlay.mkdir()
    monkeypatch.setenv(BIOETL_CONFIGS_ROOT_ENV, str(overlay))

    with pytest.raises(ValueError, match="must point at a configs tree"):
        resolve_configs_root()


def test_resolve_configs_root_resolves_relative_path_from_repo_root() -> None:
    repo_root = get_default_repo_root()

    assert resolve_configs_root(Path("configs")) == (repo_root / "configs").resolve()


def test_resolve_config_subdir_strips_tracked_configs_prefix() -> None:
    repo_root = get_default_repo_root()

    assert (
        resolve_config_subdir(Path("configs/composites"))
        == (repo_root / "configs" / "composites").resolve()
    )


def test_resolve_config_subdir_honors_explicit_configs_root(tmp_path: Path) -> None:
    configs_root = tmp_path / "tracked-configs"

    assert resolve_config_subdir("workflows", configs_root=configs_root) == (
        configs_root / "workflows"
    )


def test_resolve_config_subdir_preserves_absolute_location(tmp_path: Path) -> None:
    explicit = tmp_path / "external-configs" / "workflows"

    assert resolve_config_subdir(explicit) == explicit


def test_resolve_configs_root_ignores_cwd_configs_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = get_default_repo_root()
    (tmp_path / "configs").mkdir()
    monkeypatch.chdir(tmp_path)

    assert resolve_configs_root() == (repo_root / "configs").resolve()


def test_resolve_configs_root_can_opt_into_cwd_configs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cwd_configs = tmp_path / "configs"
    cwd_configs.mkdir()
    monkeypatch.chdir(tmp_path)

    assert resolve_configs_root(prefer_cwd_configs=True) == cwd_configs.resolve()


def test_config_root_resolver_allows_explicit_repo_override(tmp_path: Path) -> None:
    resolver = ConfigRootResolver(repo_root=tmp_path)

    assert resolver.resolve() == (tmp_path / "configs").resolve()


def test_get_default_repo_root_points_to_repository_root() -> None:
    repo_root = get_default_repo_root()

    assert (repo_root / "src").is_dir()
    assert (repo_root / "configs").is_dir()
    assert (repo_root / "pyproject.toml").is_file()
    assert (repo_root / "src" / "bioetl").is_dir()


def test_installed_runtime_resolves_configs_beside_its_own_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_root = tmp_path / "runtime"
    runtime_venv = runtime_root / ".venv"
    source = (
        runtime_venv
        / "lib"
        / "python3.13"
        / "site-packages"
        / "bioetl"
        / "infrastructure"
        / "config"
        / "config_root.py"
    )
    source.parent.mkdir(parents=True)
    (runtime_root / "configs").mkdir()
    (runtime_venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (source.parent / "configs").mkdir()
    unrelated_cwd = tmp_path / "unrelated"
    (unrelated_cwd / "configs").mkdir(parents=True)
    monkeypatch.chdir(unrelated_cwd)
    monkeypatch.setattr(config_root, "__file__", str(source))

    assert get_default_repo_root() == runtime_root
    assert resolve_config_subdir("providers") == runtime_root / "configs" / "providers"


def _use_synthetic_source_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    source = (
        tmp_path
        / "repo"
        / "src"
        / "bioetl"
        / "infrastructure"
        / "config"
        / "config_root.py"
    )
    source.parent.mkdir(parents=True)
    # Limit discovery to this fixture: ancestors outside it must never select
    # the real checkout or an unrelated machine-local configs directory.
    source_path = Mock(spec=Path)
    source_path.resolve.return_value = source_path
    source_path.parents = tuple(source.parents[:5])
    monkeypatch.setattr(config_root, "Path", lambda _: source_path)
    return source.parents[4]


def test_get_default_repo_root_falls_back_without_any_candidate_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = _use_synthetic_source_layout(tmp_path, monkeypatch)

    assert get_default_repo_root() == expected


@pytest.mark.parametrize("marker", ["pyproject.toml", "AGENTS.md"])
def test_get_default_repo_root_skips_configs_without_repository_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    expected = _use_synthetic_source_layout(tmp_path, monkeypatch)
    markerless = expected / "src" / "bioetl" / "infrastructure" / "config"
    (markerless / "configs").mkdir()
    (expected / "configs").mkdir()
    (expected / marker).write_text("fixture repository marker", encoding="utf-8")

    assert get_default_repo_root() == expected


def test_resolve_configs_root_falls_back_when_preferred_cwd_configs_are_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    cwd = tmp_path / "cwd"
    repo.mkdir()
    cwd.mkdir()
    monkeypatch.setattr(config_root, "get_default_repo_root", lambda: repo)
    monkeypatch.chdir(cwd)
    resolver = ConfigRootResolver(repo_root=repo, prefer_cwd_configs=True)

    assert resolver.resolve() == (repo / "configs").resolve()


def test_get_pipeline_config_falls_back_to_repo_root_when_cwd_is_src(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = get_default_repo_root()
    monkeypatch.chdir(repo_root / "src")
    get_pipeline_config.cache_clear()

    try:
        config = get_pipeline_config("chembl_assay")
    finally:
        get_pipeline_config.cache_clear()

    assert config.provider == "chembl"
    assert config.entity_type == "assay"


def test_get_pipeline_config_ignores_cwd_local_configs_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_dir = tmp_path / "configs" / "entities" / "tmp"
    config_dir.mkdir(parents=True)
    (config_dir / "pipeline.yaml").write_text(
        "\n".join(
            [
                "version: '1.0.0'",
                "provider: tmp",
                "entity: pipeline",
                "pipeline:",
                "  pipeline_name: tmp_pipeline",
                "  provider: tmp",
                "  entity_type: pipeline",
                "  business_primary_keys: ['id']",
                "  silver_table: 'tmp.pipeline'",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    get_pipeline_config.cache_clear()

    try:
        with pytest.raises(ValueError, match="Configuration file not found"):
            get_pipeline_config("tmp_pipeline")
    finally:
        get_pipeline_config.cache_clear()


def test_get_pipeline_config_uses_explicit_configs_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_dir = tmp_path / "configs" / "entities" / "tmp"
    config_dir.mkdir(parents=True)
    (tmp_path / "configs" / "base").mkdir(parents=True)
    (tmp_path / "configs" / "base" / "quality.yaml").write_text(
        "\n".join(
            [
                "version: '1.0.0'",
                "thresholds:",
                "  soft_fail: 0.05",
                "  hard_fail: 0.20",
                "strict_validation: false",
                "invalid_record_policy: quarantine",
                "report:",
                "  enabled: true",
                "  format: json",
                "  include_sample_failures: true",
                "  sample_size: 10",
                "  output_path: null",
                "common_field_validations: []",
                "common_cross_field_validations: []",
            ]
        ),
        encoding="utf-8",
    )
    (config_dir / "pipeline.yaml").write_text(
        "\n".join(
            [
                "version: '1.0.0'",
                "provider: tmp",
                "entity: pipeline",
                "pipeline:",
                "  pipeline_name: tmp_pipeline",
                "  provider: tmp",
                "  entity_type: pipeline",
                "  business_primary_keys: ['id']",
                "  silver_table: 'tmp.pipeline'",
                "  sink: {}",
                "schema:",
                "  column_groups:",
                "    - name: system",
                "      fields: [entity_id]",
                "    - name: business",
                "      fields: [value]",
                "  silver:",
                "    include_groups: [system, business]",
                "  gold:",
                "    include_groups: [system, business]",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)

    config = load_pipeline_config_from_root(
        "tmp_pipeline",
        configs_root=tmp_path / "configs",
    )

    assert config.provider == "tmp"
    assert config.entity_type == "pipeline"


@pytest.mark.parametrize("marker", [None, "pyproject.toml", "AGENTS.md"])
def test_repo_root_search_skips_unmarked_configs_and_preserves_layout_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker: str | None,
) -> None:
    """Ignore configs-only ancestors and retain the installed-layout fallback."""
    import bioetl.infrastructure.config.config_root as config_root_module

    layout_root = _use_synthetic_source_layout(tmp_path, monkeypatch)
    source = (
        layout_root / "src" / "bioetl" / "infrastructure" / "config" / "config_root.py"
    )
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("# isolated source location\n", encoding="utf-8")
    # A closer configs directory is insufficient without either root marker.
    (source.parent / "configs").mkdir()
    if marker is not None:
        (layout_root / "configs").mkdir()
        (layout_root / marker).write_text("# root marker\n", encoding="utf-8")
    monkeypatch.setattr(config_root_module, "__file__", str(source))

    assert get_default_repo_root() == layout_root
    assert source.resolve().parents[4] == layout_root


def test_prefer_cwd_without_configs_uses_repository_configs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opting into cwd discovery does not require a configs directory there."""
    repo_root = get_default_repo_root()
    monkeypatch.chdir(tmp_path)

    assert not (tmp_path / "configs").exists()
    assert (
        resolve_configs_root(prefer_cwd_configs=True)
        == (repo_root / "configs").resolve()
    )


def test_resolve_config_subdir_preserves_absolute_directory(tmp_path: Path) -> None:
    """An absolute subdirectory bypasses repository config-root discovery."""
    explicit = tmp_path / "external-configs"

    assert resolve_config_subdir(explicit) == explicit
