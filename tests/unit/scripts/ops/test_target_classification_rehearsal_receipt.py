"""Path confinement for the synthetic V33 rehearsal receipt CLI."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from scripts.ops import target_classification_rehearsal_receipt as receipt
from tests.helpers.ex013_seal import ex013_seal_binding_fields

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def active_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(receipt, "_REPO", tmp_path)


def _spec(tmp_path: Path, *, escape: str | None = None) -> Path:
    root = tmp_path / "reports/local/occurrence"
    root.mkdir(parents=True)
    paths = {
        "workspace": str(tmp_path),
        "silver": str(root / "silver"),
        "gold": str(root / "gold"),
        "assay": str(root / "assay"),
        "config": str(root / "configs/entities/chembl/target.yaml"),
        "candidate_silver": str(root / "candidate-silver"),
        "candidate_gold": str(root / "candidate-gold"),
        "candidate_config": str(root / "candidate-config.yaml"),
        "backup": str(root / "backup"),
    }
    if escape is not None:
        paths["silver"] = escape
    document = {
        "paths": paths,
        "deployment": {
            "config_path": paths["config"],
            "original_config_sha256": "a" * 64,
            "deployment_config_sha256": "b" * 64,
            "silver_path": paths["silver"],
            "gold_path": paths["gold"],
            "profile_sha256": "c" * 64,
            "settings_sha256": "d" * 64,
            "role": "rehearsal",
            "qualification": "synthetic",
            "rehearsal_root": str(root),
            "approved_workspace": str(tmp_path),
            **ex013_seal_binding_fields(),
        },
    }
    spec = root / "receipt-spec.json"
    spec.write_text(json.dumps(document), encoding="utf-8")
    return spec


def test_load_spec_rejects_relative_spec(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="explicit absolute path"):
        receipt._load_spec(Path("relative-spec.json"))


def test_main_rejects_relative_spec_before_load(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="explicit absolute path"):
        receipt.main(
            [
                "write",
                "--spec",
                "relative-spec.json",
                "--receipt",
                str(tmp_path / "receipt.json"),
            ]
        )


def test_load_spec_rejects_parent_traversal(tmp_path: Path) -> None:
    escape = str(tmp_path / "reports/local/occurrence/../escaped-silver")
    spec = _spec(tmp_path, escape=escape)
    with pytest.raises(ValueError, match="explicit absolute path"):
        receipt._load_spec(spec)


def test_load_spec_rejects_path_outside_workspace(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-silver"
    spec = _spec(tmp_path, escape=str(outside))
    with pytest.raises(ValueError, match="escapes the approved workspace"):
        receipt._load_spec(spec)


def test_load_spec_rejects_external_spec_before_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_read(*_args: object, **_kwargs: object) -> bytes:
        pytest.fail("an external specification must not reach the read helper")

    monkeypatch.setattr(receipt, "read_bytes_confined", unexpected_read)
    with pytest.raises(ValueError, match="escapes the approved workspace"):
        receipt._load_spec(tmp_path.parent / "external-spec.json")


def test_load_spec_rejects_workspace_from_spec(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    document = json.loads(spec.read_text(encoding="utf-8"))
    document["paths"]["workspace"] = str(tmp_path.parent)
    spec.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError, match="workspace differs from the active checkout"):
        receipt._load_spec(spec)


def test_load_spec_accepts_bound_workspace(tmp_path: Path) -> None:
    spec = _spec(tmp_path)

    paths, binding = receipt._load_spec(spec)

    assert paths.workspace == tmp_path
    assert Path(binding.approved_workspace) == tmp_path


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_receipt_path_protects_active_composite_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layer: str
) -> None:
    from bioetl.composition.bootstrap.cli import metrics
    from bioetl.infrastructure.storage import target_rehearsal_binding as policy

    paths, binding = receipt._load_spec(_spec(tmp_path))
    occurrence = Path(binding.rehearsal_root)
    paths = replace(
        paths,
        composite_silver=occurrence / "composite-silver",
        composite_gold=occurrence / "composite-gold",
        candidate_composite_silver=occurrence / "candidate-composite-silver",
        candidate_composite_gold=occurrence / "candidate-composite-gold",
    )
    active = tmp_path / "active"
    composite = (occurrence / "live-silver", occurrence / "live-gold")
    monkeypatch.setattr(receipt, "resolve_configs_root", lambda: active)
    monkeypatch.setattr(metrics, "get_settings", lambda: None)
    monkeypatch.setattr(policy, "load_pipeline_config_uncached", lambda *a, **k: None)
    monkeypatch.setattr(
        metrics, "resolve_target_table_paths", lambda *_: (active, active)
    )
    monkeypatch.setattr(policy, "_composite_target_paths", lambda *_: composite)

    with pytest.raises(ValueError, match="overlap active canonical"):
        receipt._receipt_path(
            occurrence / f"live-{layer}" / "receipt.json", paths, binding
        )


def test_code_digest_pins_shared_receipt_path_helpers(tmp_path: Path) -> None:
    shared = tmp_path / "scripts/engineering/common/repo_paths.py"
    shared.parent.mkdir(parents=True)
    paths = (
        "scripts/__init__.py",
        "scripts/engineering/__init__.py",
        "scripts/engineering/common/__init__.py",
        "pyproject.toml",
        "uv.lock",
    )
    for path in paths:
        (tmp_path / path).write_bytes(b"")
    shared.write_bytes(b"# original")
    original = receipt.code_digest(tmp_path)

    shared.write_bytes(b"# changed")
    assert receipt.code_digest(tmp_path) != original
