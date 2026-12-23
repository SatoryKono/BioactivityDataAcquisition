"""CLI wiring for offline candidates and isolated synthetic rehearsals."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioetl.composition.bootstrap.cli import metrics as protection
from bioetl.infrastructure.adapters import iuphar
from bioetl.infrastructure.adapters.iuphar import acceptance_receipt
from bioetl.infrastructure.storage import composite_target_pair_recovery
from bioetl.infrastructure.storage import target_rehearsal_binding
from bioetl.infrastructure.config.settings_api import Settings
from scripts.ops import target_classification_migration as cli
from tests.helpers.ex013_seal import ex013_seal_binding_fields

pytestmark = pytest.mark.unit


@pytest.fixture
def recovery_arguments(tmp_path):
    return [
        "recover-composite-pair",
        "--silver-path",
        str(tmp_path / "silver"),
        "--gold-path",
        str(tmp_path / "gold"),
        "--evidence-root",
        str(tmp_path / "evidence"),
        "--recovery-root",
        str(tmp_path / "recovery"),
        "--profile",
        str(tmp_path / "profile.json"),
        "--profile-sha256",
        "a" * 64,
        "--run-id",
        "test-run",
        "--attempt-id",
        "test-attempt",
    ]


@pytest.mark.parametrize("contract", [None, "1.7.0", "2.0.0"])
def test_pair_recovery_selects_contract_and_binds_v40_scope(
    recovery_arguments, tmp_path, monkeypatch, capsys, contract
):
    profile = SimpleNamespace(
        snapshot=SimpleNamespace(snapshot_manifest_sha256="b" * 64),
        profile_sha256="a" * 64,
        normalization_version="normalization",
        rules_version="rules",
        classification_schema_version="schema",
        matching_policy_version="policy",
    )
    evidence_store = object()

    def load(path, sha256, *, require_acceptance):
        assert path == tmp_path / "profile.json"
        assert sha256 == "a" * 64
        assert require_acceptance is True
        return profile

    def store(root, **kwargs):
        assert root == tmp_path / "evidence"
        assert kwargs == {
            "mode": "enrich",
            "snapshot_manifest_sha256": "b" * 64,
            "profile_sha256": "a" * 64,
            "normalization_version": "normalization",
            "rules_version": "rules",
            "classification_schema_version": "schema",
            "matching_policy_version": "policy",
        }
        return evidence_store

    def recover(**kwargs):
        assert kwargs == {
            "silver_path": tmp_path / "silver",
            "gold_path": tmp_path / "gold",
            "silver_table": "composite/target",
            "gold_table": "composite/target",
            "evidence_store": evidence_store,
            "run_id": "test-run",
            "attempt_id": "test-attempt",
            "recovery_root": tmp_path / "recovery",
            "gold_contract_version": contract or "1.7.0",
            "v40_profile": profile if contract == "2.0.0" else None,
            "v40_evidence_root": (
                tmp_path / "evidence" if contract == "2.0.0" else None
            ),
        }
        return composite_target_pair_recovery.CompositeTargetPairRecoveryResult(
            status="recovered",
            strategy="restore_silver_previous_version",
            run_id="test-run",
            attempt_id="test-attempt",
            seal_digest="c" * 64,
            silver_version_before=2,
            gold_version_before=1,
            silver_version_after=3,
            gold_version_after=1,
            journal_path=tmp_path / "recovery/journal.json",
            backup_silver_path=None,
        )

    monkeypatch.setattr(acceptance_receipt, "load_profile", load)
    monkeypatch.setattr(iuphar, "LocalTargetClassificationEvidenceStore", store)
    monkeypatch.setattr(
        composite_target_pair_recovery, "recover_composite_target_pair", recover
    )
    if contract is not None:
        recovery_arguments += ["--gold-contract-version", contract]
    assert cli.main(recovery_arguments) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "recovered"


def test_pair_recovery_rejects_unsupported_contract(recovery_arguments, monkeypatch):
    monkeypatch.setattr(
        acceptance_receipt,
        "load_profile",
        lambda *args, **kwargs: pytest.fail("loaded profile for invalid contract"),
    )
    with pytest.raises(SystemExit) as error:
        cli.main([*recovery_arguments, "--gold-contract-version", "3.0.0"])
    assert error.value.code == 2


def test_v40_pair_recovery_requires_profile_acceptance(
    recovery_arguments, monkeypatch, capsys
):
    def unaccepted(*args, **kwargs):
        assert kwargs["require_acceptance"] is True
        raise ValueError("profile acceptance missing")

    monkeypatch.setattr(acceptance_receipt, "load_profile", unaccepted)
    monkeypatch.setattr(
        iuphar,
        "LocalTargetClassificationEvidenceStore",
        lambda *args, **kwargs: pytest.fail("opened evidence without acceptance"),
    )
    monkeypatch.setattr(
        composite_target_pair_recovery,
        "recover_composite_target_pair",
        lambda *args, **kwargs: pytest.fail("recovered without acceptance"),
    )
    with pytest.raises(SystemExit) as error:
        cli.main([*recovery_arguments, "--gold-contract-version", "2.0.0"])
    assert error.value.code == 2
    assert "profile acceptance missing" in capsys.readouterr().err


@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "resolve_configs_root", lambda: tmp_path / "configs")
    names = (
        "silver",
        "gold",
        "assay",
        "config",
        "candidate_silver",
        "candidate_gold",
        "candidate_config",
        "backup",
    )
    path = tmp_path / "plan.json"
    path.write_text(
        json.dumps(
            {
                "paths": {
                    "workspace": str(tmp_path),
                    **{n: str(tmp_path / n) for n in names},
                },
                "legacy_include_fields": ["target_id"],
                "source_profile": "V30",
                "destination_profile": "V31",
            }
        )
    )
    return path


@pytest.mark.parametrize("present", [True, False])
def test_prepare_forwards_optional_candidate(plan, monkeypatch, present):
    seen = {}
    monkeypatch.setattr(cli, "bind_target_deployment", lambda _: None)

    def prepare(paths, **kwargs):
        seen.update(kwargs)
        return {"phase": "prepared"}

    monkeypatch.setattr(cli, "prepare_target_migration", prepare)
    arguments = ["prepare", "--plan", str(plan)]
    if present:
        arguments += [
            "--offline-candidate",
            "offline/profile.json",
            "--offline-candidate-sha256",
            "a" * 64,
        ]
    assert cli.main(arguments) == 0
    if present:
        assert seen["offline_candidate"] == (
            plan.parent / "offline/profile.json",
            "a" * 64,
        )
    else:
        assert "offline_candidate" not in seen


@pytest.mark.parametrize(
    "arguments",
    [
        ["--offline-candidate", "candidate.json"],
        ["--offline-candidate-sha256", "a" * 64],
        [
            "--offline-candidate",
            "candidate.json",
            "--offline-candidate-sha256",
            "A" * 64,
        ],
        ["--offline-candidate", "candidate.json", "--offline-candidate-sha256", ""],
    ],
)
def test_prepare_rejects_incomplete_or_invalid_pair(arguments, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["prepare", *arguments])
    assert error.value.code == 2
    assert "--offline-candidate" in capsys.readouterr().err


@pytest.mark.parametrize(
    "action",
    ["freeze-inputs", "build-candidates", "promote", "rollback", "contour-report"],
)
def test_other_actions_reject_candidate_arguments(action, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(
            [action, "--offline-candidate", "x", "--offline-candidate-sha256", "a" * 64]
        )
    assert error.value.code == 2
    assert "only to prepare" in capsys.readouterr().err


@pytest.mark.parametrize("candidate", ["../outside.json", "/outside.json"])
def test_prepare_rejects_candidate_outside_workspace(plan, monkeypatch, candidate):
    monkeypatch.setattr(
        cli, "prepare_target_migration", lambda *a, **kw: pytest.fail("called prepare")
    )
    with pytest.raises(ValueError, match="outside"):
        cli.main(
            [
                "prepare",
                "--plan",
                str(plan),
                "--offline-candidate",
                candidate,
                "--offline-candidate-sha256",
                "a" * 64,
            ]
        )


def _link_directory(link: Path, target: Path) -> None:
    """Exercise a real directory redirect even without Windows symlink privilege."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        assert link.is_junction()
    assert link.resolve(strict=True) == target.resolve(strict=True)


def test_prepare_rejects_symlink_escape(plan, monkeypatch):
    _link_directory(plan.parent / "link", plan.parent.parent)
    monkeypatch.setattr(
        cli, "prepare_target_migration", lambda *a, **kw: pytest.fail("called prepare")
    )
    with pytest.raises(ValueError, match="outside"):
        cli.main(
            [
                "prepare",
                "--plan",
                str(plan),
                "--offline-candidate",
                "link/profile.json",
                "--offline-candidate-sha256",
                "a" * 64,
            ]
        )


@pytest.fixture
def synthetic_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "resolve_configs_root", lambda: tmp_path / "configs")
    monkeypatch.setattr(cli, "_protect_active_resources", lambda *_: None)
    settings = Settings(_env_file=None, data_dir=tmp_path / "active-data")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    root = tmp_path / "reports/local/occurrence"
    root.mkdir(parents=True)
    names = (
        "silver",
        "gold",
        "assay",
        "config",
        "candidate_silver",
        "candidate_gold",
        "candidate_config",
        "backup",
        "composite_silver",
        "composite_gold",
        "candidate_composite_silver",
        "candidate_composite_gold",
    )
    paths = {name: str(root / name) for name in names}
    paths["config"] = str(root / "configs/entities/chembl/target.yaml")
    paths["workspace"] = str(tmp_path)
    document = {
        "paths": paths,
        "legacy_include_fields": ["target_id"],
        "source_profile": "V31",
        "destination_profile": "V33",
        "rehearsal_data_dir": str(root / "data"),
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
        "rehearsal_evidence": {
            "input_manifest": str(root / "input.json"),
            "input_manifest_sha256": "1" * 64,
            "standalone_manifest": str(root / "standalone.json"),
            "standalone_manifest_sha256": "2" * 64,
            "composite_manifest": str(root / "composite.json"),
            "composite_manifest_sha256": "3" * 64,
            "composite_attempt_id": "attempt-1",
            "classification_oracle": {"entity:1": {"effective_class": "Receptor"}},
            "source_anchor_oracle": {"entity:1": "4" * 64},
        },
    }
    trusted = cli.TargetDeploymentBinding(**document["deployment"])

    def resolve(
        paths,
        *,
        rehearsal_root,
        configs_root,
        settings,
        active_configs_root,
        recovery_binding=None,
    ):
        assert rehearsal_root == root
        assert configs_root == root / "configs"
        assert settings.test_mode is True
        assert settings.data_dir == root / "data"
        assert active_configs_root == tmp_path / "configs"
        return trusted

    monkeypatch.setattr(
        cli.target_synthetic_rehearsal_binding,
        "bind_target_synthetic_v33_rehearsal",
        resolve,
    )
    monkeypatch.setattr(
        cli.target_synthetic_rehearsal_binding,
        "bind_target_synthetic_v33_recovery",
        resolve,
        raising=False,
    )
    backup = Path(paths["backup"])
    backup.mkdir()
    (backup / "journal.json").write_text(
        json.dumps({"dependencies": {}, "dependency_backups": {}}), encoding="utf-8"
    )
    path = root / "plan.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path, document


def _write_plan(plan, document):
    plan.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize("source", ["V31", "V32"])
@pytest.mark.parametrize(
    ("action", "phase"),
    [("prepare", "prepared"), ("promote", "promoted"), ("rollback", "rolled_back")],
)
def test_synthetic_forwards_all_phase_inputs(
    synthetic_plan, monkeypatch, capsys, source, action, phase
):
    plan, document = synthetic_plan
    document["source_profile"] = source
    if action == "rollback":
        # A recovery-aware trusted resolver returns the original identity,
        # without requiring the moved candidate config or evidence in the plan.
        del document["rehearsal_evidence"]
    _write_plan(plan, document)
    seen = {}

    def run(paths, **kwargs):
        seen["paths"] = paths
        seen.update(kwargs)
        return {
            "phase": phase,
            **{k: kwargs[k] for k in ("source_profile", "destination_profile")},
        }

    monkeypatch.setattr(cli, f"{action}_target_migration", run)
    monkeypatch.setattr(
        cli, "bind_target_deployment", lambda *_: pytest.fail("live binder called")
    )
    assert cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)]) == 0
    assert json.loads(capsys.readouterr().out)["phase"] == phase
    assert seen["deployment"].document() == document["deployment"]
    assert seen["source_profile"] == source
    assert seen["destination_profile"] == "V33"
    for name in cli._COMPOSITE_PATHS:
        assert getattr(seen["paths"], name) == Path(document["paths"][name])
    assert "cutover_authority" not in seen
    if action == "rollback":
        assert "rehearsal_evidence" not in seen
    else:
        evidence = seen["rehearsal_evidence"]
        for name, value in document["rehearsal_evidence"].items():
            if name in {"input_manifest", "standalone_manifest", "composite_manifest"}:
                value = Path(value)
            assert getattr(evidence, name) == value
    if action == "prepare":
        assert seen["legacy_include_fields"] == ("target_id",)


@pytest.mark.parametrize("action", ["prepare", "promote", "rollback"])
def test_v33_requires_explicit_synthetic_mode(synthetic_plan, action, capsys):
    plan, document = synthetic_plan
    document["cutover_authority"] = "RF-013"
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main([action, "--plan", str(plan)])
    assert error.value.code == 2
    assert "unsupported target migration transition" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["prepare", "promote", "rollback"])
@pytest.mark.parametrize(
    ("field", "value"),
    [("role", "deployment"), ("qualification", ""), ("qualification", "live")],
)
def test_synthetic_rejects_non_synthetic_binding(synthetic_plan, action, field, value):
    plan, document = synthetic_plan
    document["deployment"][field] = value
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


@pytest.mark.parametrize("action", ["prepare", "promote", "rollback"])
def test_synthetic_rejects_live_resources(synthetic_plan, action):
    plan, document = synthetic_plan
    workspace = Path(document["paths"]["workspace"])
    document["paths"]["silver"] = str(workspace / "data/silver/chembl/target")
    _write_plan(plan, document)
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])


@pytest.mark.parametrize("action", ["prepare", "promote", "rollback"])
@pytest.mark.parametrize("data_dir", ["root", "parent", "child"])
def test_synthetic_rejects_active_data_directory_overlap(
    synthetic_plan, monkeypatch, action, data_dir
):
    plan, _ = synthetic_plan
    root = plan.parent
    active = {"root": root, "parent": root.parent, "child": root / "active-data"}
    monkeypatch.setattr(
        cli, "get_settings", lambda: SimpleNamespace(data_dir=active[data_dir])
    )
    with pytest.raises(ValueError, match="overlaps the active data directory"):
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])


@pytest.mark.parametrize("action", ["prepare", "promote", "rollback"])
@pytest.mark.parametrize(
    "resource", ["silver", "gold", "assay", "composite_silver", "composite_gold"]
)
def test_synthetic_uses_active_canonical_resource_guard(
    synthetic_plan, monkeypatch, action, resource
):
    plan, document = synthetic_plan
    workspace = Path(document["paths"]["workspace"])
    overlap = Path(document["paths"][resource])
    monkeypatch.setattr(
        cli, "_protect_active_resources", protection._protect_active_resources
    )
    monkeypatch.setattr(
        protection, "get_settings", lambda: SimpleNamespace(data_dir=workspace / "data")
    )
    monkeypatch.setattr(
        target_rehearsal_binding,
        "load_pipeline_config_uncached",
        lambda name, **_: name,
    )
    monkeypatch.setattr(
        target_rehearsal_binding,
        "_composite_target_paths",
        lambda *_: (
            overlap
            if resource == "composite_silver"
            else workspace / "live-composite-silver",
            overlap
            if resource == "composite_gold"
            else workspace / "live-composite-gold",
        ),
    )

    def target_paths(_, name):
        if name == "chembl_target":
            return (
                overlap if resource == "silver" else workspace / "live-silver",
                overlap if resource == "gold" else workspace / "live-gold",
            )
        return workspace / "live-assay-silver", (
            overlap if resource == "assay" else workspace / "live-assay-gold"
        )

    monkeypatch.setattr(protection, "resolve_target_table_paths", target_paths)
    with pytest.raises(ValueError, match="overlap active canonical"):
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])


@pytest.mark.parametrize("action", ["prepare", "promote"])
def test_synthetic_binding_must_match_actual_config_and_paths(synthetic_plan, action):
    plan, document = synthetic_plan
    for name in ("config", "candidate_config"):
        path = Path(document["paths"][name])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    document["deployment"]["config_path"] = str(
        Path(document["paths"]["workspace"]) / "configs/entities/chembl/target.yaml"
    )
    _write_plan(plan, document)
    with pytest.raises(ValueError, match="binding differs"):
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])


@pytest.mark.parametrize("action", ["prepare", "promote", "rollback"])
def test_synthetic_rejects_self_proclaimed_binding_before_any_write(
    synthetic_plan, monkeypatch, action
):
    plan, document = synthetic_plan
    active = (
        Path(document["paths"]["workspace"]) / "configs/entities/chembl/target.yaml"
    )
    active.parent.mkdir(parents=True)
    active.write_bytes(b"active configuration must not change")
    journal = Path(document["paths"]["backup"]) / "journal.json"
    before = journal.read_bytes()
    document["deployment"]["settings_sha256"] = "f" * 64
    _write_plan(plan, document)
    monkeypatch.setattr(
        cli,
        f"{action}_target_migration",
        lambda *a, **kw: pytest.fail("migration must not be called"),
    )
    with pytest.raises(ValueError, match="differs from trusted resolution"):
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])
    assert active.read_bytes() == b"active configuration must not change"
    assert journal.read_bytes() == before


@pytest.mark.parametrize("action", ["promote", "rollback"])
def test_synthetic_fails_closed_without_recovery_resolver(
    synthetic_plan, monkeypatch, action
):
    plan, document = synthetic_plan
    if action == "rollback":
        del document["rehearsal_evidence"]
    _write_plan(plan, document)
    # metrics re-exports recovery via __getattr__; clear the local attribute so
    # getattr(..., None) observes a missing recovery-aware binder.
    monkeypatch.setattr(
        cli.target_synthetic_rehearsal_binding,
        "bind_target_synthetic_v33_recovery",
        None,
    )
    monkeypatch.setattr(
        cli,
        f"{action}_target_migration",
        lambda *a, **kw: pytest.fail("called migration without recovery resolver"),
    )
    with pytest.raises(ValueError, match="recovery-aware trusted binder"):
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])


@pytest.mark.parametrize("action", ["prepare", "promote"])
@pytest.mark.parametrize(
    "missing",
    [
        "input_manifest",
        "input_manifest_sha256",
        "standalone_manifest",
        "standalone_manifest_sha256",
        "composite_manifest",
        "composite_manifest_sha256",
        "composite_attempt_id",
        "classification_oracle",
        "source_anchor_oracle",
    ],
)
def test_synthetic_rejects_any_missing_evidence_pin(synthetic_plan, action, missing):
    plan, document = synthetic_plan
    del document["rehearsal_evidence"][missing]
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main([action, "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("input_manifest", ""),
        ("standalone_manifest_sha256", "a" * 63),
        ("composite_manifest_sha256", "A" * 64),
        ("composite_attempt_id", "../outside"),
        ("classification_oracle", {}),
        ("classification_oracle", {"entity:1": {"field": 1}}),
        ("source_anchor_oracle", {}),
        ("source_anchor_oracle", {"entity:1": "invalid"}),
    ],
)
def test_synthetic_rejects_malformed_evidence(synthetic_plan, field, value):
    plan, document = synthetic_plan
    document["rehearsal_evidence"][field] = value
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


@pytest.mark.parametrize("field", list(cli._COMPOSITE_PATHS))
@pytest.mark.parametrize("value", [None, "", "missing"])
def test_synthetic_requires_all_composite_paths(synthetic_plan, field, value):
    plan, document = synthetic_plan
    if value == "missing":
        del document["paths"][field]
    else:
        document["paths"][field] = value
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


@pytest.mark.parametrize("data_dir", [None, "", "missing"])
def test_synthetic_requires_an_isolated_settings_data_dir(synthetic_plan, data_dir):
    plan, document = synthetic_plan
    if data_dir == "missing":
        del document["rehearsal_data_dir"]
    else:
        document["rehearsal_data_dir"] = data_dir
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


def test_synthetic_settings_data_dir_cannot_leave_occurrence(synthetic_plan):
    plan, document = synthetic_plan
    document["rehearsal_data_dir"] = str(plan.parent.parent / "other-data")
    _write_plan(plan, document)
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])


@pytest.mark.parametrize(
    "action", ["freeze-inputs", "build-candidates", "contour-report"]
)
def test_synthetic_does_not_enable_other_actions(action):
    with pytest.raises(SystemExit) as error:
        cli.main([action, "--synthetic-rehearsal"])
    assert error.value.code == 2


@pytest.mark.parametrize(
    ("source", "destination"), [("V30", "V33"), ("V31", "V31"), ("V31", "V32")]
)
def test_synthetic_rejects_other_transitions(synthetic_plan, source, destination):
    plan, document = synthetic_plan
    document.update(source_profile=source, destination_profile=destination)
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


def test_synthetic_rejects_cutover_authority(synthetic_plan):
    plan, document = synthetic_plan
    document["cutover_authority"] = "RF-013"
    _write_plan(plan, document)
    with pytest.raises(SystemExit) as error:
        cli.main(["promote", "--synthetic-rehearsal", "--plan", str(plan)])
    assert error.value.code == 2


@pytest.mark.parametrize(
    "field", ["input_manifest", "standalone_manifest", "composite_manifest"]
)
def test_synthetic_evidence_cannot_leave_occurrence(synthetic_plan, field):
    plan, document = synthetic_plan
    document["rehearsal_evidence"][field] = str(
        plan.parent.parent / "other" / "evidence.json"
    )
    _write_plan(plan, document)
    with pytest.raises(ValueError, match="dependency escapes"):
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])


def test_synthetic_refuses_symlinked_evidence(synthetic_plan):
    plan, document = synthetic_plan
    link = plan.parent / "link"
    _link_directory(link, plan.parent.parent)
    document["rehearsal_evidence"]["input_manifest"] = str(link / "input.json")
    _write_plan(plan, document)
    with pytest.raises(ValueError, match="symlink"):
        cli.main(["prepare", "--synthetic-rehearsal", "--plan", str(plan)])


def test_synthetic_plan_must_stay_inside_occurrence(synthetic_plan):
    plan, document = synthetic_plan
    outside = plan.parent.parent / "outside-plan.json"
    _write_plan(outside, document)
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        cli.main(["rollback", "--synthetic-rehearsal", "--plan", str(outside)])
