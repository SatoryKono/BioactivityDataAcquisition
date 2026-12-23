"""Synthetic V40 operational authorization; no deployment receipt is installed."""

from __future__ import annotations

import hashlib
import json
import shutil
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest
import yaml
from deltalake import CommitProperties, DeltaTable, write_deltalake

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_candidate_policy import CANDIDATE_SHA256
from bioetl.domain.normalization.target_classification_correction_contract import (
    CANDIDATE_RULES_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import LocalTargetClassificationEvidenceStore
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
    validate_target_write_admission,
)
from bioetl.infrastructure.storage import composite_target_pair_recovery as recovery
from bioetl.infrastructure.storage import target_v37_fresh_root as fresh
from bioetl.infrastructure.storage import (
    target_v40_operational_receipt as receipt_codec,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
    assert_target_table_compatibility,
)
from bioetl.infrastructure.storage.target_v40_fresh_root_rehearsal import (
    capture_v40_baseline,
)
from bioetl.infrastructure.storage.target_v40_operational_admission import (
    load_v40_operational_admission,
    validate_v40_activation_tables,
)
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    V40DeploymentScope,
    v40_scope_sha256,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_qualification_destinations,
)

pytestmark = pytest.mark.unit
_CONFIGS = Path(__file__).resolve().parents[4] / "configs"
_PROFILE = Path("reference/iuphar/2026.3.1/profile-gold-family-v3.1.json")
_ADMISSION = Path("reference/iuphar/candidate-v4/admission-v1.json")
_TARGET = Path("entities/chembl/target.yaml")
_COMPOSITE = Path("composites/target.yaml")
_REVISION = "a" * 40
_RELEASE = "synthetic-test-release"
_OWNER = "synthetic-test-owner"
_INDEPENDENT = "synthetic-test-independent"
_TIME = "2025-01-01T00:00:00Z"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def _config(root: Path, *, candidate: bool) -> None:
    shutil.copytree(_CONFIGS / "base", root / "base")
    for relative in (
        _TARGET,
        Path("providers/chembl.yaml"),
        _COMPOSITE,
        Path("composites/field_groups/shared_policy.yaml"),
        Path("quality/entities/composite/target.yaml"),
        _PROFILE,
        _ADMISSION,
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_CONFIGS / relative, path)
    if candidate:
        payload = yaml.safe_load((root / _TARGET).read_bytes())
        payload["pipeline"]["target_classification"]["table_contract"] = "4.0.0"
        (root / _TARGET).write_text(yaml.safe_dump(payload), encoding="utf-8")
        payload = yaml.safe_load((root / _COMPOSITE).read_bytes())
        payload["composite"]["gold_contract_version"] = "2.0.0"
        (root / _COMPOSITE).write_text(yaml.safe_dump(payload), encoding="utf-8")


def _arrow(tag: str, *, candidate: bool = True) -> pa.Table:
    data = {
        field: [f"{field}:{tag}"]
        for field in target_classification_fields_for_version(
            "4.0.0" if candidate else "3.7.0"
        )
    }
    data["target_id"] = [tag]
    data[EFFECTIVE_SUBCLASS_MARKER] = [
        EFFECTIVE_SUBCLASS_V4_VERSION if candidate else EFFECTIVE_SUBCLASS_VERSION
    ]
    if candidate:
        data[EFFECTIVE_SUBCLASS_V4_POLICY_FIELD] = [EFFECTIVE_SUBCLASS_V4_POLICY_SHA256]
    return pa.table(data)


def _write(
    path: Path,
    tag: str,
    meta: MergedTransactionMetadata | None = None,
    *,
    candidate: bool = True,
) -> None:
    props = CommitProperties(custom_metadata=asdict(meta)) if meta is not None else None
    write_deltalake(
        str(path),
        _arrow(tag, candidate=candidate),
        mode="overwrite",
        commit_properties=props,
    )


def _seal(store, run: str, silver: Path, gold: Path):
    targets = MergedTransactionTargets(
        str(silver), str(gold), "composite/target", "composite/target"
    )
    store.begin_attempt(run_id=run, attempt_id="attempt-1")
    digest = store.seal_attempt(
        run_id=run, attempt_id="attempt-1", rows=(), targets=targets
    )
    return tuple(
        MergedTransactionMetadata(run, "attempt-1", digest, layer, "composite/target")
        for layer in ("silver", "gold")
    )


def _evidence(
    root: Path, scope: V40DeploymentScope, baseline: dict, journal: dict, binding: dict
) -> dict:
    """Make explicit synthetic receipt fixtures, using real disposable Delta readback."""
    digest = v40_scope_sha256(scope)
    refs = {}

    def raw(name: str, content: object) -> dict:
        path = root / f"{name}.json"
        _json(path, content)
        return {"path": path.name, "sha256": _sha(path)}

    def record(
        kind: str,
        inputs: list,
        *,
        status="PASS",
        authority="synthetic-test-evidence",
        actor="synthetic-test-operator",
        approved=None,
    ) -> None:
        refs[kind] = raw(
            kind,
            {
                "artifact": "bioetl_target_v40_release_evidence_v1",
                "schema_version": 1,
                "kind": kind,
                "release_id": scope.release_id,
                "candidate_revision": scope.candidate_revision,
                "scope_sha256": digest,
                "status": status,
                "observed_at_utc": _TIME,
                "authority": authority,
                "actor": actor,
                "source_reference": f"synthetic-test-{kind}",
                "inputs": inputs,
                "approved_evidence": approved or {},
            },
        )

    record("qualification", [raw("baseline", baseline)])
    record(
        "rollback",
        [raw("rollback-journal", journal), raw("legacy-active-binding", binding)],
    )
    record(
        "preliminary_ci",
        [
            raw(
                "ci",
                {"headSha": _REVISION, "status": "completed", "conclusion": "success"},
            )
        ],
    )
    review = raw(
        "signed-review-fixture",
        {
            "schema": "bioetl_owner_independent_review_v2",
            "authority": "formal-independent-scientific-adjudication",
            "status": "FINAL",
            "profile_sha256": scope.pins.profile_sha256,
            "candidate_sha256": CANDIDATE_SHA256,
            "owner_actor": _OWNER,
            "independent_reviewer": _INDEPENDENT,
        },
    )
    record("independent_review", [review], actor=_INDEPENDENT)
    record(
        "owner_review_release",
        [
            raw(
                "owner-release-fixture",
                {
                    "schema": "bioetl_owner_write_admission_v2",
                    "authority": "owner-approved-qualification-write",
                    "owner_actor": _OWNER,
                    "review_release_sha256": review["sha256"],
                },
            )
        ],
    )
    approved = {kind: ref["sha256"] for kind, ref in refs.items()}
    decision = raw(
        "external-decision-fixture",
        {
            "artifact": "bioetl_target_v40_external_owner_decision_v1",
            "decision": "APPROVED",
            "release_id": scope.release_id,
            "scope_sha256": digest,
            "source_reference": "synthetic-test-owner_decision",
            "owner_actor": _OWNER,
            "approved_evidence": approved,
        },
    )
    record(
        "owner_decision",
        [decision],
        status="APPROVED",
        authority="explicit-external-owner-decision",
        actor=_OWNER,
        approved=approved,
    )
    approved = {**approved, "owner_decision": refs["owner_decision"]["sha256"]}
    pointer = raw(
        "active-deployment-fixture",
        {
            "artifact": "bioetl_target_v40_operational_active_binding_v1",
            "phase": "active",
            "production_cutover": True,
            "release_id": scope.release_id,
            "scope_sha256": digest,
            "config_root": scope.config_root,
            "data_root": scope.data_root,
            "owner_decision_sha256": refs["owner_decision"]["sha256"],
        },
    )
    record(
        "activation",
        [pointer],
        status="ACTIVE",
        authority="deployment-active-binding",
        approved=approved,
    )
    return refs


@pytest.fixture(scope="module")
def loaded_profile():
    return load_profile(
        _CONFIGS / _PROFILE, _sha(_CONFIGS / _PROFILE), require_acceptance=True
    )


@pytest.fixture
def admitted(tmp_path, monkeypatch, loaded_profile):
    occurrence = tmp_path / "reports/local/synthetic-admission"
    config, data = occurrence / "candidate/configs", occurrence / "candidate/data"
    legacy_config, legacy = occurrence / "legacy/configs", occurrence / "legacy/data"
    _config(config, candidate=True)
    _config(legacy_config, candidate=False)
    profile = replace(loaded_profile, profile_uri=(config / _PROFILE).as_uri())
    evidence_root = data / "output/control/target_classification"
    store = LocalTargetClassificationEvidenceStore(
        evidence_root,
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    pairs = {
        owner: tuple(
            data / "output" / layer / owner / "target" for layer in ("silver", "gold")
        )
        for owner in ("chembl", "composite")
    }
    silver_meta, gold_meta = _seal(store, "prior", *pairs["composite"])
    for path in pairs["chembl"]:
        _write(path, "CHEMBL42")
    for path, metadata in zip(
        pairs["composite"], (silver_meta, gold_meta), strict=True
    ):
        _write(path, "CHEMBL42", metadata)
    store.commit_attempt(run_id="prior", attempt_id="attempt-1")
    for owner in ("chembl", "composite"):
        for layer in ("silver", "gold"):
            _write(
                legacy / "output" / layer / owner / "target",
                "CHEMBL42",
                candidate=False,
            )
    baseline = capture_v40_baseline(
        release_id=_RELEASE, config_root=config, data_root=data, candidate=True
    )
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id=_RELEASE,
        legacy_config_root=legacy_config,
        legacy_data_root=legacy,
        candidate_config_root=config,
        candidate_data_root=data,
        qualified_candidate=baseline,
        v40_rehearsal_workspace=tmp_path,
    )
    fresh.mark_writers_stopped(occurrence)
    fresh.switch_configuration(occurrence)
    fresh.switch_tables(occurrence)
    journal = fresh.rollback_cutover(occurrence)
    scope = V40DeploymentScope.model_validate(
        {
            "release_id": _RELEASE,
            "candidate_revision": _REVISION,
            "config_root": str(config),
            "data_root": str(data),
            "legacy_config_root": str(legacy_config),
            "legacy_data_root": str(legacy),
            "profile_manifest": str(config / _PROFILE),
            "standalone_config_sha256": _sha(config / _TARGET),
            "composite_config_sha256": _sha(config / _COMPOSITE),
            "pins": {
                **{
                    k: v
                    for k, v in baseline["release_pins"].items()
                    if k != "gold_family_approvals_sha256"
                },
                "reference_pins": dict(profile.reference_pins),
                "candidate_admission_sha256": CANDIDATE_SHA256,
                "family_catalog_sha256": EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
                "correction_rules": CANDIDATE_RULES_VERSION,
            },
            "tables": [
                {k: v for k, v in row.items() if k not in {"exists", "path_sha256"}}
                for row in baseline["tables"]
            ],
        }
    )
    evidence = occurrence / "external-evidence"
    refs = _evidence(
        evidence, scope, baseline, journal, fresh.read_active_binding(occurrence)
    )
    receipt_path = config / "reference/iuphar/operational-admission.json"
    doc = {
        "artifact": "bioetl_iuphar_v40_operational_admission",
        "schema_version": 2,
        "scope": scope.model_dump(mode="json"),
        "evidence_root": str(evidence),
        "evidence": refs,
    }
    _json(receipt_path, doc)
    monkeypatch.setenv("BIOETL_CONFIGS_ROOT", str(config))
    target = load_pipeline_config_uncached("chembl_target", configs_root=config)
    return {
        "scope": scope,
        "receipt": receipt_path,
        "doc": doc,
        "profile": profile,
        "target": target,
        "pairs": pairs,
        "evidence": evidence,
        "evidence_root": evidence_root,
        "store": store,
        "data": data,
        "workspace": tmp_path,
        "occurrence": occurrence,
        "baseline": baseline,
        "rollback_journal": journal,
        "rollback_binding": fresh.read_active_binding(occurrence),
    }


def test_exact_initial_operational_admission_and_normal_monotonic_writes(admitted):
    validate_target_write_admission(
        admitted["target"], admitted["profile"], path=admitted["receipt"]
    )
    validate_target_write_admission(
        admitted["target"],
        admitted["profile"],
        path=admitted["receipt"],
        composite=("composite/target", "composite/target"),
        composite_contract="2.0.0",
    )
    receipt = load_v40_operational_admission(admitted["receipt"])
    validate_v40_activation_tables(receipt.scope)
    silver, gold = admitted["pairs"]["chembl"]
    assert_target_table_compatibility(
        silver_path=silver, gold_path=gold, mode="enrich", table_contract="4.0.0"
    )
    with pytest.raises(ValueError, match="isolated qualification"):
        assert_target_table_compatibility(
            silver_path=silver,
            gold_path=gold,
            mode="enrich",
            table_contract="4.0.0",
            require_isolated=True,
        )
    _write(silver, "CHEMBL43")
    assert DeltaTable(str(silver)).version() == 1
    assert_target_table_compatibility(
        silver_path=silver, gold_path=gold, mode="enrich", table_contract="4.0.0"
    )
    with pytest.raises(ValueError, match="activation version"):
        validate_v40_activation_tables(receipt.scope)
    assert_composite_target_table_compatibility(
        silver_path=admitted["pairs"]["composite"][0],
        gold_path=admitted["pairs"]["composite"][1],
        gold_contract_version="2.0.0",
    )


@pytest.mark.parametrize(
    ("silver_table", "composite", "composite_contract"),
    [
        ("chembl.other", None, None),
        (None, ("composite/other", "composite/target"), "2.0.0"),
        (None, ("composite/target", "composite/target"), "1.7.0"),
    ],
)
def test_operational_admission_refuses_wrong_logical_writer_route(
    admitted, silver_table, composite, composite_contract
):
    config = admitted["target"]
    if silver_table is not None:
        config = config.model_copy(update={"silver_table": silver_table})
    with pytest.raises(ValueError, match="writer contract or table names"):
        validate_target_write_admission(
            config,
            admitted["profile"],
            path=admitted["receipt"],
            composite=composite,
            composite_contract=composite_contract,
        )


@pytest.mark.parametrize(
    "corruption",
    [
        "missing",
        "duplicate",
        "owner_removed",
        "scope_changed",
        "pointer_changed",
        "profile_changed",
        "legacy_overlap",
    ],
)
def test_invalid_operational_receipt_fails_closed(admitted, corruption):
    path = admitted["receipt"]
    doc = admitted["doc"]
    silver, gold = admitted["pairs"]["chembl"]
    if corruption == "missing":
        path.unlink()
    elif corruption == "duplicate":
        path.write_text(
            path.read_text().replace(
                '"schema_version": 2', '"schema_version": 2, "schema_version": 2'
            ),
            encoding="utf-8",
        )
    elif corruption == "owner_removed":
        doc["evidence"].pop("owner_decision")
        _json(path, doc)
    elif corruption == "scope_changed":
        doc["scope"]["candidate_revision"] = "b" * 40
        _json(path, doc)
    elif corruption == "pointer_changed":
        _json(
            admitted["evidence"] / "active-deployment-fixture.json",
            {"phase": "rolled_back"},
        )
    elif corruption == "profile_changed":
        Path(doc["scope"]["profile_manifest"]).write_text("invalid", encoding="utf-8")
    else:
        doc["scope"]["legacy_data_root"] = doc["scope"]["data_root"]
        _json(path, doc)
    with pytest.raises(ValueError):
        assert_target_table_compatibility(
            silver_path=silver, gold_path=gold, mode="enrich", table_contract="4.0.0"
        )


def test_receipt_codec_preserves_scope_identity_and_rejects_nested_duplicates(
    admitted, monkeypatch
):
    scope = admitted["scope"].model_copy(update={"release_id": "выпуск-β"})
    original_bytes = json.dumps(
        scope.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode()
    assert v40_scope_sha256(scope) == hashlib.sha256(original_bytes).hexdigest()
    with pytest.raises(ValueError, match="duplicate V40 operational admission field"):
        receipt_codec._strict_json(b'{"scope":{"release_id":"a","release_id":"b"}}')

    now = datetime(2025, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(receipt_codec, "current_utc_time", lambda: now)
    assert receipt_codec._record_time("2025-01-01T00:00:00Z") == now
    for value in ("2025-01-01T00:00:01Z", "2024-12-31T23:00:00+01:00"):
        with pytest.raises(ValueError, match="observed UTC instant"):
            receipt_codec._record_time(value)


@pytest.mark.parametrize(
    "corruption", ["partial_table", "replaced_uuid", "wrong_pair", "redirected_path"]
)
def test_operational_physical_mismatch_fails_closed(admitted, corruption, tmp_path):
    silver, gold = admitted["pairs"]["chembl"]
    if corruption == "partial_table":
        shutil.rmtree(admitted["pairs"]["composite"][1])
    elif corruption == "replaced_uuid":
        replaced = admitted["pairs"]["composite"][1]
        shutil.rmtree(replaced)
        _write(replaced, "CHEMBL42")
    elif corruption == "wrong_pair":
        gold = admitted["pairs"]["composite"][1]
    else:
        link = tmp_path / "redirected-target"
        try:
            link.symlink_to(silver, target_is_directory=True)
        except OSError:
            pytest.skip("symlink privileges unavailable")
        silver = link
    with pytest.raises(ValueError):
        assert_target_table_compatibility(
            silver_path=silver, gold_path=gold, mode="enrich", table_contract="4.0.0"
        )


@pytest.mark.parametrize(
    ("case", "match"),
    [
        ("baseline_root", "baseline source or root pins"),
        ("baseline_release", "baseline release pins"),
        ("baseline_partial", "baseline requires four tables"),
        ("baseline_version", "table identity differs"),
        ("rollback_phase", "completed qualification-only journal"),
        ("rollback_legacy_contract", "legacy baseline is missing or invalid"),
        ("rollback_legacy_partial", "legacy baseline is incomplete"),
        ("rollback_legacy_cohort", "legacy table cohorts differ"),
        ("rollback_binding", "active binding does not select"),
    ],
)
def test_native_evidence_cannot_be_authorized_only_by_matching_hashes(
    admitted, case, match
):
    baseline = deepcopy(admitted["baseline"])
    journal = deepcopy(admitted["rollback_journal"])
    binding = deepcopy(admitted["rollback_binding"])
    # Recompute every receipt and approval SHA, proving the native semantic checks
    # reject even an internally consistent but invalid approved evidence bundle.
    if case == "baseline_root":
        baseline["data_root"] = str(admitted["workspace"])
    elif case == "baseline_release":
        baseline["release_pins"]["rules_version"] = "different-rules"
    elif case == "baseline_partial":
        baseline["tables"].pop()
    elif case == "baseline_version":
        baseline["tables"][0]["delta_version"] += 1
    elif case == "rollback_phase":
        journal["phase"] = "active"
    elif case == "rollback_legacy_contract":
        journal["legacy_baseline"]["standalone_contract"] = "4.0.0"
    elif case == "rollback_legacy_partial":
        journal["legacy_baseline"]["tables"].pop()
    elif case == "rollback_legacy_cohort":
        journal["legacy_baseline"]["tables"][0]["row_count"] += 1
    elif case == "rollback_binding":
        binding["data_root"] = str(admitted["data"])
    admitted["doc"]["evidence"] = _evidence(
        admitted["evidence"], admitted["scope"], baseline, journal, binding
    )
    _json(admitted["receipt"], admitted["doc"])
    with pytest.raises(ValueError, match=match):
        load_v40_operational_admission(admitted["receipt"])


def test_padded_owner_identity_cannot_self_certify_independent_review(
    admitted, monkeypatch
):
    monkeypatch.setitem(globals(), "_INDEPENDENT", _OWNER + " ")
    admitted["doc"]["evidence"] = _evidence(
        admitted["evidence"],
        admitted["scope"],
        admitted["baseline"],
        admitted["rollback_journal"],
        admitted["rollback_binding"],
    )
    _json(admitted["receipt"], admitted["doc"])
    with pytest.raises(ValueError, match="authority/status"):
        load_v40_operational_admission(admitted["receipt"])


def test_v40_operational_recovery_restarts_after_restore(admitted, monkeypatch):
    silver, gold = admitted["pairs"]["composite"]
    store = admitted["store"]
    s1, _ = _seal(store, "failed", silver, gold)
    _write(silver, "CHEMBL43", s1)
    store.mark_run_incomplete(
        run_id="failed", stage="publish", reason="gold failed", expected_row_ids=()
    )
    recovery_root = admitted["data"] / "output/control/recovery/failed"
    kwargs = {
        "silver_path": silver,
        "gold_path": gold,
        "silver_table": "composite/target",
        "gold_table": "composite/target",
        "evidence_store": store,
        "run_id": "failed",
        "attempt_id": "attempt-1",
        "recovery_root": recovery_root,
        "gold_contract_version": "2.0.0",
        "v40_profile": admitted["profile"],
        "v40_evidence_root": admitted["evidence_root"],
    }
    for overrides in (
        {"v40_profile": None},
        {"gold_contract_version": "1.7.0"},
        {"gold_path": admitted["pairs"]["chembl"][1]},
        {"run_id": "absent"},
        {"recovery_root": admitted["occurrence"] / "unbound"},
    ):
        with pytest.raises(ValueError):
            recovery.recover_composite_target_pair(**{**kwargs, **overrides})
        assert DeltaTable(str(silver)).version() == 1
        assert not recovery_root.exists()
    forged = {
        "artifact": recovery.PAIR_RECOVERY_ARTIFACT,
        "schema_version": recovery.PAIR_RECOVERY_SCHEMA_VERSION,
        "status": "recovered",
        "strategy": "restore_silver_previous_version",
        "run_id": "failed",
        "attempt_id": "attempt-1",
        "seal_digest": s1.seal_digest,
        "silver_path": str(silver),
        "gold_path": str(gold),
        "silver_table": "composite/target",
        "gold_table": "composite/target",
        "silver_version_before": 1,
        "gold_version_before": 0,
        "silver_version_after": 2,
        "gold_version_after": 0,
        "guard_verified": True,
        "gold_contract_version": "2.0.0",
        "operational_scope_sha256": v40_scope_sha256(admitted["scope"]),
    }
    journal_path = recovery_root / "journal.json"
    for patch in ({"guard_verified": False}, {"silver_version_after": 1}, {}):
        _json(journal_path, {**forged, **patch})
        with pytest.raises(ValueError, match="recovered journal"):
            recovery.recover_composite_target_pair(**kwargs)
        assert DeltaTable(str(silver)).version() == 1
        assert store.inspect_run(run_id="failed").status == "recovery_required"
    journal_path.unlink()
    recovery_root.rmdir()
    assert DeltaTable(str(silver)).version() == 1
    assert not recovery_root.exists()
    original = recovery._verify_and_close

    def interrupted(*args):
        raise RuntimeError("synthetic interruption after restore")

    monkeypatch.setattr(recovery, "_verify_and_close", interrupted)
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        recovery.recover_composite_target_pair(**kwargs)
    assert DeltaTable(str(silver)).version() == 2

    assert DeltaTable(str(gold)).version() == 0
    monkeypatch.setattr(recovery, "_verify_and_close", original)
    result = recovery.recover_composite_target_pair(**kwargs)
    assert result.status == "recovered" and result.silver_version_after == 2
    assert DeltaTable(str(silver)).to_pyarrow_table().column(
        "target_id"
    ).to_pylist() == ["CHEMBL42"]
    journal = json.loads(result.journal_path.read_bytes())
    assert journal["gold_contract_version"] == "2.0.0"
    assert journal["operational_scope_sha256"] == v40_scope_sha256(admitted["scope"])
    assert recovery.recover_composite_target_pair(**kwargs) == result
    _json(result.journal_path, {**journal, "operational_scope_sha256": "0" * 64})
    with pytest.raises(ValueError, match="different occurrence"):
        recovery.recover_composite_target_pair(**kwargs)
    assert DeltaTable(str(silver)).version() == 2


@pytest.mark.parametrize("corrupt", ["marker", "schema"])
def test_v40_invalid_historical_restore_target_does_not_mutate(admitted, corrupt):
    silver, gold = admitted["pairs"]["composite"]
    store = admitted["store"]
    prior_silver, prior_gold = _seal(store, "intermediate", silver, gold)
    invalid = _arrow("CHEMBL43")
    if corrupt == "marker":
        invalid = invalid.set_column(
            invalid.schema.get_field_index(EFFECTIVE_SUBCLASS_MARKER),
            EFFECTIVE_SUBCLASS_MARKER,
            pa.array(["invalid"]),
        )
    else:
        invalid = invalid.append_column("unexpected_schema", pa.array(["x"]))
    write_deltalake(
        str(silver),
        invalid,
        mode="overwrite",
        schema_mode="overwrite",
        commit_properties=CommitProperties(custom_metadata=asdict(prior_silver)),
    )
    _write(gold, "CHEMBL43", prior_gold)
    store.commit_attempt(run_id="intermediate", attempt_id="attempt-1")
    failed, _ = _seal(store, "failed_later", silver, gold)
    write_deltalake(
        str(silver),
        _arrow("CHEMBL44"),
        mode="overwrite",
        schema_mode="overwrite",
        commit_properties=CommitProperties(custom_metadata=asdict(failed)),
    )
    store.mark_run_incomplete(
        run_id="failed_later",
        stage="publish",
        reason="gold failed",
        expected_row_ids=(),
    )
    recovery_root = admitted["data"] / "output/control/recovery/invalid-prior"
    with pytest.raises(
        ValueError,
        match="unknown projection version|historical Silver restore target UUID/schema",
    ):
        recovery.recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table="composite/target",
            gold_table="composite/target",
            evidence_store=store,
            run_id="failed_later",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
            gold_contract_version="2.0.0",
            v40_profile=admitted["profile"],
            v40_evidence_root=admitted["evidence_root"],
        )
    assert DeltaTable(str(silver)).version() == 2
    assert DeltaTable(str(gold)).version() == 1
    assert not recovery_root.exists()
    assert store.inspect_run(run_id="failed_later").status == "recovery_required"


def test_v40_recovery_rejects_redirected_fixed_temporary_leaf(admitted, tmp_path):
    silver, gold = admitted["pairs"]["composite"]
    store = admitted["store"]
    failed, _ = _seal(store, "failed", silver, gold)
    _write(silver, "CHEMBL43", failed)
    store.mark_run_incomplete(
        run_id="failed", stage="publish", reason="gold failed", expected_row_ids=()
    )
    recovery_root = admitted["data"] / "output/control/recovery/redirected"
    recovery_root.mkdir(parents=True)
    sentinel = tmp_path / "outside-journal.txt"
    sentinel.write_bytes(b"preserve-original")
    try:
        (recovery_root / "journal.json.tmp").symlink_to(sentinel)
    except OSError:
        pytest.skip("symlink privileges unavailable")
    with pytest.raises(ValueError, match="journal path is invalid or redirected"):
        recovery.recover_composite_target_pair(
            silver_path=silver,
            gold_path=gold,
            silver_table="composite/target",
            gold_table="composite/target",
            evidence_store=store,
            run_id="failed",
            attempt_id="attempt-1",
            recovery_root=recovery_root,
            gold_contract_version="2.0.0",
            v40_profile=admitted["profile"],
            v40_evidence_root=admitted["evidence_root"],
        )
    assert sentinel.read_bytes() == b"preserve-original"
    assert not (recovery_root / "journal.json").exists()
    assert DeltaTable(str(silver)).version() == 1


def test_v40_partial_pair_recovers_inside_qualification_without_live_admission(
    admitted,
):
    admitted["receipt"].unlink()
    silver, gold = admitted["pairs"]["composite"]
    store = admitted["store"]
    failed, _ = _seal(store, "qualified-failure", silver, gold)
    _write(silver, "CHEMBL43", failed)
    store.mark_run_incomplete(
        run_id="qualified-failure",
        stage="publish",
        reason="gold failed",
        expected_row_ids=(),
    )
    recovery_root = admitted["data"] / "output/control/recovery/qualified-failure"
    kwargs = {
        "silver_path": silver,
        "gold_path": gold,
        "silver_table": "composite/target",
        "gold_table": "composite/target",
        "evidence_store": store,
        "run_id": "qualified-failure",
        "attempt_id": "attempt-1",
        "recovery_root": recovery_root,
        "gold_contract_version": "2.0.0",
        "v40_profile": admitted["profile"],
        "v40_evidence_root": admitted["evidence_root"],
    }
    with isolated_target_qualification_destinations(
        workspace=admitted["workspace"],
        rehearsal_root=admitted["occurrence"],
        standalone=admitted["pairs"]["chembl"],
        composite=(silver, gold),
    ):
        with pytest.raises(ValueError, match="disjoint paths"):
            recovery.recover_composite_target_pair(
                **{**kwargs, "recovery_root": admitted["evidence_root"] / "recovery"}
            )
        assert DeltaTable(str(silver)).version() == 1
        assert (
            store.inspect_run(run_id="qualified-failure").status == "recovery_required"
        )
        result = recovery.recover_composite_target_pair(**kwargs)
        assert result.silver_version_after == 2
        assert result.gold_version_after == 0
        assert recovery.recover_composite_target_pair(**kwargs) == result
    assert not admitted["receipt"].exists()
    assert DeltaTable(str(silver)).version() == 2
    outcome = (
        admitted["evidence_root"] / "qualified-failure/attempts/attempt-1/outcome.json"
    )
    assert json.loads(outcome.read_bytes()) == {"status": "abandoned"}


def test_v40_qualification_remains_separate_from_operational_receipt(admitted):
    admitted["receipt"].unlink()
    silver, gold = admitted["pairs"]["chembl"]
    with isolated_target_qualification_destinations(
        workspace=admitted["workspace"],
        rehearsal_root=admitted["occurrence"],
        standalone=(silver, gold),
        composite=admitted["pairs"]["composite"],
    ):
        validate_target_write_admission(
            admitted["target"], admitted["profile"], path=admitted["receipt"]
        )
        assert_target_table_compatibility(
            silver_path=silver,
            gold_path=gold,
            mode="enrich",
            table_contract="4.0.0",
            require_isolated=True,
        )


def test_actual_preflight_and_workflow_reject_operational_exact_replay(
    admitted, monkeypatch
):
    from bioetl.composition.bootstrap.cli.lock import _validate_pipeline_writers
    from bioetl.composition.bootstrap.cli.noop import _PipelineIntent
    from bioetl.composition.factories.services.preflight import (
        _validate_target_dependencies,
    )

    silver, gold = admitted["pairs"]["chembl"]
    target = admitted["target"]
    # Keep the physical preflight real, using the synthetic receipt and real
    # resolved writer paths. The already-tested logical dependency is injected.
    monkeypatch.setattr(
        "bioetl.composition.factories.services.preflight.validate_target_runtime_dependency",
        lambda *args, **kwargs: None,
    )
    storage = SimpleNamespace(
        silver=SimpleNamespace(_resolve_table_path=lambda name: str(silver)),
        gold=SimpleNamespace(_resolve_table_path=lambda name: str(gold)),
    )
    pipeline = SimpleNamespace(
        services=SimpleNamespace(storage=storage),
        runtime=SimpleNamespace(
            dry_run=False,
            run_type=SimpleNamespace(value="incremental"),
            exact_replay=False,
        ),
        config=SimpleNamespace(
            effective_silver_table="chembl.target", effective_gold_table="chembl.target"
        ),
    )
    _validate_target_dependencies(pipeline, target)
    pipeline.runtime.exact_replay = True
    with pytest.raises(ValueError, match="isolated qualification"):
        _validate_target_dependencies(pipeline, target)
    writer = _PipelineIntent(
        SimpleNamespace(pipeline_name="chembl_target"),
        (silver, gold),
        False,
        False,
        False,
    )
    _validate_pipeline_writers((writer,), (silver, gold), target, "V40")
    with pytest.raises(ValueError, match="isolated qualification"):
        _validate_pipeline_writers(
            (replace(writer, target_exact_replay=True),), (silver, gold), target, "V40"
        )
