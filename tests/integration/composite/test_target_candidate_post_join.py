"""Candidate decisions are restored by key, then verified before any row hash."""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pyarrow.dataset as ds
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers import target_classification_stage as stages
from bioetl.application.composite.helpers.target_classification_features import (
    SOURCE_HASH_FIELD,
    project_gold_classification_frame,
    row_hash,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.composition.bootstrap.assembly.storage import target_v33_silver_materializer
from bioetl.composition.factories.storage.bundle import StorageBundle
from bioetl.domain.contracts.gold.composite_target_v200 import (
    CompositeTargetGoldSchemaV200,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.delta.arrow_converter import ArrowDataConverter
from bioetl.infrastructure.storage.delta.resilience import (
    build_default_silver_merge_policy,
)
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.silver.runtime_helpers import (
    SilverWriterRuntimeServicesRequest,
)
from bioetl.infrastructure.storage.silver.merged_operations import (
    _MergedSilverWriteRequest,
    _prepare_merged_silver_write,
)
from bioetl.infrastructure.storage.silver_writer import SilverWriter
from bioetl.infrastructure.storage.target_v37_fresh_root_pins import key_set_digest
from bioetl.infrastructure.time import SystemClock
from bioetl.infrastructure.validation.pandera_validator import PanderaSilverValidator
from tests.contract._rf103_delta import _read_new
from tests.contract.target_candidate_mutations import MUTATIONS, mutate
from tests.integration.composite.test_target_classification_post_join import (
    _Evidence,
    _SOURCE_HASH,
    _STARTED,
    _transporter_fallback_profile,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
_FIXTURE = Path("tests/fixtures/iuphar/target-classification-rf002/business.jsonl")
_TARGET = "chembl.target.target_id"
_WORKING = "target_working_subclass"
_QUALIFIED = f"chembl.target.{_WORKING}"


def _joined(row):
    return {
        **{f"chembl.target.{name}": value for name, value in row.items()},
        "uniprot.idmapping.uniprot_accession": json.loads(row["component_accessions"])[
            0
        ],
        "entity_id": "chembl:" + row["target_id"],
        "content_hash": _SOURCE_HASH,
    }


def _candidate(profile, rows, *, reference=None, table_contract="3.7.0"):
    adapter = IupharTargetClassificationAdapter(
        profile, table_contract=table_contract, joined_ec_sources=True
    )
    session = TargetClassificationRunState(
        classifier=adapter,
        candidate_reference=(reference or adapter).verify_candidate_decision,
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "candidate-check",
    )
    v40 = table_contract == "4.0.0"
    stage = stages.CompositeTargetClassification(
        session,
        table_contract=table_contract,
        gold_contract_version="2.0.0" if v40 else "1.7.0",
        materialize_silver=target_v33_silver_materializer(
            "composite/target", contract=table_contract, mode="enrich"
        )
        if v40
        else None,
    )
    frame = pl.DataFrame([_joined(row) for row in rows])
    return stage, stage.apply(frame, run_id="candidate-check", started_at=_STARTED)


@pytest.fixture(scope="module")
def controls():
    return {
        row["target_id"]: row
        for row in map(json.loads, _FIXTURE.read_text(encoding="utf-8").splitlines())
    }


@pytest.mark.parametrize("plain_id", ["absent", "null", "equal"])
def test_v40_candidate_materializes_key_before_seal_hash_and_delta(
    tmp_path, controls, plain_id
):
    rows = [controls[key] for key in ("CHEMBL1785", "CHEMBL1786")]
    stage, frame = _candidate(load_review_profile(), rows, table_contract="4.0.0")
    frame = frame.with_columns(
        pl.lit(False).alias("_dq_warn"),
        pl.lit(False).alias("_dq_error"),
        pl.lit(0).alias("_index"),
        pl.lit('["chembl"]').alias("_source_providers"),
        pl.lit("{}").alias("_enrichment_status"),
    )
    if plain_id == "null":
        frame = frame.with_columns(pl.lit(None, dtype=pl.String).alias("target_id"))
    elif plain_id == "equal":
        frame = frame.with_columns(pl.col(_TARGET).alias("target_id"))
    sealed = stage.seal_decision(frame)
    assert sealed["target_id"].equals(sealed[_TARGET])
    hashed = stage.refresh_content_hash(sealed)
    assert hashed["target_id"].equals(hashed[_TARGET])
    path = tmp_path / "composite-silver"
    prepared = _prepare_merged_silver_write(
        SimpleNamespace(
            _arrow_converter=ArrowDataConverter(),
            _resolve_table_path=lambda _table: str(path),
        ),
        _MergedSilverWriteRequest(
            table_name="composite/target",
            records=hashed.to_dicts(),
            schema=StorageBundle._COMPOSITE_GOLD_SCHEMAS["composite/target"],
            preserve_column_order=True,
        ),
    )
    write_deltalake(str(path), prepared.arrow_table)
    delta = DeltaTable(str(path))
    keys = sorted(row["target_id"] for row in rows)
    assert key_set_digest(delta) == sha256("\n".join(keys).encode()).hexdigest()
    persisted = delta.to_pyarrow_table().to_pylist()
    for actual in persisted:
        assert actual["target_id"] == actual[_TARGET]
        assert actual["content_hash"] == row_hash(actual)
    for name in (
        _WORKING,
        "effective_class",
        "effective_source",
        "effective_subclasses",
        "decision_status",
        "target_subclass_evidence",
    ):
        assert hashed[name].equals(sealed[name])
    gold = project_gold_classification_frame(hashed, CompositeTargetGoldSchemaV200)
    assert sorted(gold["target_id"].to_list()) == keys
    assert gold["content_hash"].equals(hashed["content_hash"])


def test_v40_candidate_seal_refuses_invalid_alias_before_hash(controls):
    stage, frame = _candidate(
        load_review_profile(),
        [controls["CHEMBL1785"], controls["CHEMBL1786"]],
        table_contract="4.0.0",
    )
    invalid = (
        frame.with_columns(pl.lit("CHEMBL1").alias("target_id")),
        frame.with_columns(pl.lit(None, dtype=pl.String).alias(_TARGET)),
        frame.with_columns(pl.lit("CHEMBL1785").alias(_TARGET)),
    )
    for changed in invalid:
        with pytest.raises(ValueError, match="candidate target identity"):
            stage.seal_decision(changed)


@pytest.mark.parametrize(("target_id", "mutation"), MUTATIONS)
def test_candidate_restores_frame_but_refuses_changed_cache(
    controls, target_id, mutation
):
    stage, frame = _candidate(load_review_profile(), [controls[target_id]])
    original = frame.row(0, named=True)
    changed = mutate(original, mutation)
    patch = {name: value for name, value in changed.items() if original[name] != value}
    stale = frame.with_columns(
        pl.lit(value).alias(prefix + key)
        for prefix in ("", "chembl.target.")
        for key, value in patch.items()
    )
    sealed = stage.seal_decision(stale)
    for key in patch:
        assert sealed[key][0] == sealed[f"chembl.target.{key}"][0] == original[key]
    assert stage.refresh_content_hash(sealed)["content_hash"][0] != _SOURCE_HASH

    stage._decisions[target_id].update(patch)
    with pytest.raises(ValueError, match="decisions changed"):
        stage.seal_decision(stale)
    with pytest.raises(ValueError, match="decisions changed"):
        stage.refresh_content_hash(sealed)


def test_candidate_reorders_and_restores_explicit_nulls(controls):
    stage, frame = _candidate(load_review_profile(), controls.values())
    stale = (
        frame.reverse()
        .drop(_WORKING)
        .with_columns(
            pl.lit("Cyclins").alias(_QUALIFIED),
            pl.lit(None, dtype=pl.String).alias("target_id"),
        )
    )
    sealed = stage.seal_decision(stale)
    hashed = stage.refresh_content_hash(sealed)
    assert hashed[_WORKING].equals(hashed[_QUALIFIED])
    assert dict(hashed.select(_TARGET, _WORKING).iter_rows()) == {
        "CHEMBL1785": "G protein-coupled receptors",
        "CHEMBL1786": "Hydrolase",
        "CHEMBL1807": "P-type ATPases",
        "CHEMBL3610": None,
        "CHEMBL5216": "Multifunctional",
    }
    assert hashed["content_hash"].n_unique() == len(controls)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("target_id", "CHEMBL1786"),
        (_TARGET, None),
        (_TARGET, "CHEMBL0"),
        ("primary_component_id", 999),
        ("chembl.target.primary_component_id", None),
        ("taxonomy_id", 10116),
        ("chembl.target.component_accessions", '["P11172"]'),
        ("uniprot.idmapping.uniprot_accession", "P11172"),
        ("target_type", "PROTEIN COMPLEX"),
        (SOURCE_HASH_FIELD, "changed"),
        ("component_role_ref", "not-reviewed"),
        ("chembl.target.component_role_ref", "not-reviewed"),
        ("gating_mechanism", None),
        ("chembl.target.gating_mechanism", ""),
    ],
)
def test_candidate_refuses_rebound_scope(controls, column, value):
    stage, frame = _candidate(load_review_profile(), [controls["CHEMBL1785"]])
    changed = frame.with_columns(pl.lit(value).alias(column))
    with pytest.raises(ValueError, match="candidate"):
        stage.seal_decision(changed)
    with pytest.raises(ValueError, match="candidate"):
        stage.refresh_content_hash(changed)


def test_candidate_requires_complete_batch_before_first_hash(controls, monkeypatch):
    stage, frame = _candidate(load_review_profile(), controls.values())
    sealed = stage.seal_decision(frame)
    hash_row = Mock(side_effect=AssertionError("hashed before validation"))
    monkeypatch.setattr(stages, "row_hash", hash_row)
    for bad in (
        sealed.drop("target_classification_owner"),
        sealed.drop("target_subgroup"),
        sealed.drop(_TARGET),
        sealed.head(0),
        pl.concat([sealed.head(-1), sealed.head(1)]),
        sealed.with_columns(pl.lit("bad").alias(_QUALIFIED)),
        sealed.with_columns(pl.lit("[]").alias("ec_evidence")),
        sealed.with_columns(
            pl.when(pl.col(_TARGET) == sealed[_TARGET][-1])
            .then(pl.lit("invented"))
            .otherwise(pl.col(_WORKING))
            .alias(_WORKING)
        ),
    ):
        with pytest.raises(ValueError, match="candidate"):
            stage.refresh_content_hash(bad)
    stage._decisions.clear()
    with pytest.raises(ValueError, match="decisions changed"):
        stage.seal_decision(sealed)
    with pytest.raises(ValueError, match="decisions changed"):
        stage.refresh_content_hash(sealed)
    hash_row.assert_not_called()


def test_candidate_verifier_cannot_be_changed_or_bypassed(controls):
    stage, frame = _candidate(load_review_profile(), [controls["CHEMBL1786"]])
    session = stage._session
    with pytest.raises(ValueError, match="requires V37"):
        stages.CompositeTargetClassification(session, table_contract="3.3.0")
    session.candidate_reference = None
    with pytest.raises(ValueError, match="verifier changed"):
        stage.apply(frame, run_id="rebound", started_at=_STARTED)
    with pytest.raises(ValueError, match="not been classified"):
        stage.refresh_content_hash(frame)
    with pytest.raises(ValueError, match="not been classified"):
        stage.seal_decision(frame)


def test_candidate_accepts_supported_transporter_fallbacks():
    profile, cases = _transporter_fallback_profile()
    rows = []
    for provider, accession, _, _ in cases:
        component = {
            "component_id": int(provider),
            "accession": accession,
            "component_type": "PROTEIN",
            "relationship": "SINGLE PROTEIN",
        }
        rows.append(
            {
                "target_id": "CHEMBL" + provider,
                "target_type": "SINGLE PROTEIN",
                "taxonomy_id": 9606,
                "component_accessions": json.dumps([accession]),
                "primary_component_id": int(provider),
                "target_components": json.dumps(component),
            }
        )
    stage, frame = _candidate(profile, rows)
    result = stage.refresh_content_hash(stage.seal_decision(frame))
    assert result[_WORKING].to_list() == ["Other Transporter"] * len(cases)
    assert result["target_subclass_status"].to_list() == ["fallback"] * len(cases)
    reasons = [json.loads(raw)["reason"] for raw in result["target_subclass_evidence"]]
    assert reasons == [case[-1] for case in cases]


_EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence"
_ARCHIVE = ("RF217_SILVER", "RF217_GOLD", "RF217_PROFILES")
_RECEIPT = _EVIDENCE / "14664/connection.json"


def _digest(data):
    return sha256(
        json.dumps(
            data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _verify_prewrite(stage, sealed):
    committed = stage.refresh_content_hash(sealed)
    field = "target_subclass_evidence"
    evidence = json.loads(sealed[field][-1])
    evidence["reason"] = "changed"
    labels = json.loads(sealed["effective_subclasses"][-1] or "[]")
    probes = {
        "component_role_ref": "foreign",
        "chembl.target.component_role_ref": "foreign",
        "effective_subclasses": json.dumps([*labels, "extra"]),
        field: json.dumps(evidence),
        "gating_mechanism": "",
        "chembl.target.gating_mechanism": None,
        "target_class_profile_sha256": "0" * 64,
    }
    with pytest.MonkeyPatch.context() as patch:
        hasher = Mock(side_effect=AssertionError("hashed unverified row"))
        patch.setattr(stages, "row_hash", hasher)
        for name, value in probes.items():
            values = (
                sealed[name].to_list() if name in sealed else [None] * sealed.height
            )
            values[-1] = value
            changed = sealed.with_columns(pl.Series(name, values, dtype=pl.String))
            with pytest.raises(ValueError, match="candidate"):
                stage.refresh_content_hash(changed)
        hasher.assert_not_called()
    assert stage.refresh_content_hash(sealed).equals(committed)
    return committed


async def _physical_pair(root, frame):
    silver = SilverWriter(
        base_path=root / "silver",
        logger=NoOpLogger(),
        runtime_request=SilverWriterRuntimeServicesRequest(
            silver_validator=PanderaSilverValidator(),
            clock=SystemClock(),
            merge_resilience_policy=replace(
                build_default_silver_merge_policy(), plain_write_process_isolation=False
            ),
        ),
    )
    rows = frame.with_columns(
        pl.lit('["chembl"]').alias("_source_providers"),
        pl.lit("partial").alias("_enrichment_status"),
    )
    table = "composite/target"
    await silver.write_silver_merged(table, rows.to_dicts(), primary_keys=[_TARGET])
    schema = CompositeTargetGoldSchemaV170.to_schema()
    public = project_gold_classification_frame(rows, schema)
    gold = GoldWriter(base_path=root / "gold", logger=NoOpLogger())
    await gold.write_gold_merged(table, public.to_dicts(), schema=schema)
    observed = {}
    for layer, key, values in (
        ("silver", _TARGET, rows),
        ("gold", "target_id", public),
    ):
        expected = {
            r[key]: {
                k: v for k, v in r.items() if layer == "silver" or k in schema.columns
            }
            for r in values.to_dicts()
        }
        assert len(expected) == values.height
        result = _read_new(root / layer / table, expected, field=key)
        required = (
            "target_class_profile_sha256",
            "effective_subclasses",
            "target_subclass_evidence",
            "target_subgroup",
        )
        fields = (*required, "content_hash") if layer == "silver" else required
        observed[layer] = _digest(
            {k: [v[f] for f in fields] for k, v in result.items()}
        )
    return observed


async def _exercise_pair(profile, verified, rows, root):
    reference = IupharTargetClassificationAdapter(
        verified, table_contract="3.7.0", joined_ec_sources=True
    )
    stage, frame = _candidate(profile, rows, reference=reference)
    sealed = stage.seal_decision(frame)
    ready = _verify_prewrite(stage, sealed)
    reverse, other = _candidate(profile, list(reversed(rows)), reference=reference)
    replay = reverse.refresh_content_hash(reverse.seal_decision(other))
    assert ready.sort(_TARGET).equals(replay.sort(_TARGET))
    return await _physical_pair(root, ready)


def _check_records(profile, reference, rows, cases, tag):
    classifier = IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    verifier = IupharTargetClassificationAdapter(reference, table_contract="3.7.0")
    args = {"run_id": "rf217-regression", "run_started_at": "2026-12-20T21:03:00+00:00"}
    inputs = tuple(
        TargetClassificationInput("chembl.target:" + r["target_id"], r) for r in rows
    )
    for ordered in (inputs, inputs[::-1]):
        batch = classifier.classify_batch(ordered, **args)
        by_key = {o.input_row_id: o for o in batch.results}
        assert len(batch.results) == len(by_key) == len(inputs) == 6
        for item in ordered:
            sample = classifier.classify_record(
                item.business_data, input_row_id=item.input_row_id, **args
            )
            result = by_key[item.input_row_id]
            assert sample.projection == result.projection
            verifier.verify_candidate_decision(item, result, **args)
            key = item.business_data["target_id"]
            assert _digest(dict(result.projection)) == cases[key]["projections"][tag]


def _read_json(name):
    return json.loads((_EVIDENCE / name).read_bytes())


def _binding():
    regression = _read_json("14861/regression.json")
    for name, fingerprint in regression["source_sha256"].items():
        data = (_EVIDENCE / name).read_bytes().replace(b"\r\n", b"\n")
        assert sha256(data).hexdigest() == fingerprint
    profile = _read_json("14859/profile-binding.json")
    assert profile["research_sha256"] == regression["research_sha256"]
    assert profile["binding"]["gating"] == {"enabled": False}
    assert profile["release_sha256"] is None and not profile["release_authorized"]
    cases = regression["cases"]
    assert len(cases) == 6 and all(c["l2d"] == "DENIED" for c in cases.values())
    assert Counter(c["reason"] for c in cases.values()) == {
        "RF102_PARENT_HOLD": 4,
        "NO_L2D_REAUTHORIZATION": 2,
    }
    return regression


async def _archive_pair(root):
    from iuphar_target_class.taxonomy_profile import replay_gold

    folder = Path(os.environ["RF217_PROFILES"])
    reg = _binding()
    assert (
        sha256((folder / "snapshot.json").read_bytes()).hexdigest()
        == reg["snapshot_sha256"]
    )
    assert replay_gold(
        _EVIDENCE.parents[1], Path(os.environ["RF217_GOLD"])
    ) == _read_json("14860/receipt.json")
    pin = _read_json("14830/manifest.json")["inputs"]["silver"]
    path = Path(os.environ["RF217_SILVER"])
    table = DeltaTable(path, version=pin["version"])
    assert table.metadata().id == pin["delta_id"] and table.version() == 24
    (source,) = map(Path, table.file_uris())
    assert source.resolve().is_relative_to(path.resolve())
    assert (
        sha256(source.read_bytes()).hexdigest()
        == pin["file_sha256"]
        == reg["silver_sha256"]
    )
    fields = _read_json("target-gold-v13/rf004c-regression.json")["input_fields"]
    cases = reg["cases"]
    rows = (
        table.to_pyarrow_dataset()
        .to_table(columns=fields, filter=ds.field("target_id").isin(list(cases)))
        .to_pylist()
    )
    assert len(rows) == len(cases) and {r["target_id"] for r in rows} == cases.keys()
    results = {}
    for tag, fingerprint in reg["profiles"].items():
        file = folder / ("profile-offline.json" if tag == "base" else tag + ".json")
        profile = load_profile(file, fingerprint, require_acceptance=False)
        reference = load_profile(file, fingerprint, require_acceptance=False)
        _check_records(profile, reference, rows, cases, tag)
        results[tag] = await _exercise_pair(profile, reference, rows, root / tag)
    return results


def _connection(hashes):
    reg = _binding()
    return {
        "issue": 14664,
        "base": "e753346b3b777741f2bfc20e5d12f900a95f387f",
        "profile": "V37 historical only",
        "profiles": reg["profiles"],
        "snapshot_sha256": reg["snapshot_sha256"],
        "classification_sha256": _digest(reg["cases"]),
        "research_sha256": reg["research_sha256"],
        "release_sha256": None,
        "l2d": {k: v["reason"] for k, v in reg["cases"].items()},
        "gating_enabled": False,
        "production_admitted": False,
        "catalog_keys": 626,
        "fixture": "ChEMBL only, partial",
        "composite_readback_sha256": hashes,
        "qualification": "NOT_RUN",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode", ["fixture"] + (["archive"] if any(os.getenv(k) for k in _ARCHIVE) else [])
)
async def test_historical_candidate_connection(tmp_path, controls, mode):
    raw = _RECEIPT.read_bytes().replace(b"\r\n", b"\n")
    assert (
        sha256(raw).hexdigest()
        == "8814c6bce7bc8a1d52e575b22a43e6f55df2eff8117cb05c6fa7637a4452800b"
    )
    receipt = json.loads(raw)
    hashes = receipt["composite_readback_sha256"]
    assert hashes.keys() == {"base", "l2a", "l2b", "l2c"}
    assert all(
        len(bytes.fromhex(pair[k])) == 32
        for pair in hashes.values()
        for k in ("silver", "gold")
    )
    assert receipt == _connection(hashes)
    if mode == "archive":
        assert await _archive_pair(tmp_path) == hashes
    else:
        pair = await _exercise_pair(
            load_review_profile(),
            load_review_profile(),
            list(controls.values()),
            tmp_path,
        )
        assert pair.keys() == {"silver", "gold"}
