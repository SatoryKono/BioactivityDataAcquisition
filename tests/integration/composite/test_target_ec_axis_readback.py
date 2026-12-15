"""Read independent catalytic decisions from prepared standalone and Composite tables."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import replace
from pathlib import Path

import polars as pl
import pytest
from deltalake import DeltaTable
from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV35,
    ChEMBLTargetGoldSchemaV36,
    ChEMBLTargetGoldSchemaV37,
    ChEMBLTargetGoldSchemaV40,
)
from bioetl.domain.exceptions.gold_write import GoldWriteValidationFailure
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
    valid_effective_enzyme_subclasses,
)
from bioetl.domain.normalization.target_subclass_decision import valid_subclass_decision
from bioetl.domain.types.gold_contracts_rejects import GoldContractValidationError
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.export.export_writer_adapter import (
    ExportWriterAdapter,
    restore_xlsx_table,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
    CHEMBL_TARGET_SCHEMA_V35,
    CHEMBL_TARGET_SCHEMA_V36,
)
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.silver_writer import SilverWriter
from bioetl.infrastructure.storage.delta.resilience import (
    build_default_silver_merge_policy,
)
from bioetl.infrastructure.storage.silver.runtime_helpers import (
    SilverWriterRuntimeServicesRequest,
)
from bioetl.infrastructure.time import SystemClock
from iuphar_target_class.reviewed_enzyme_evidence import (
    REVIEWED_ENZYME_SOURCE_FILES,
    ReviewedEnzymeEvidence,
)
from tests.integration.composite.test_target_classification_post_join import (
    _Evidence,
    _SOURCE_HASH,
    _STARTED,
)

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
_RUN = "3b7ed7fc-6377-47c3-b266-8e5e13de3f75"
# Target and selected component names in the named controls agree in standalone Gold v11.
_CHEMBL_NAMES = {
    "CHEMBL402": "3-hydroxy-3-methylglutaryl-coenzyme A reductase",
    "CHEMBL301": "Cyclin-dependent kinase 2",
    "CHEMBL204": "Prothrombin",
    "CHEMBL205": "Carbonic anhydrase 2",
    "CHEMBL1807": "Sodium/potassium-transporting ATPase subunit alpha-1",
    "CHEMBL203": "Epidermal growth factor receptor",
    "CHEMBL5216": "Uridine 5'-monophosphate synthase",
    "CHEMBL4411": "Prostaglandin E synthase 2",
    "CHEMBL4829": "Acetyl-CoA carboxylase 2",
}
# Named controls carry ChEMBL fields. CHEMBL98 identifiers are synthetic controls.
_CASES = (
    ("CHEMBL402", "P04035", 312, "1.1.1.34", "Enzyme", [1]),
    ("CHEMBL301", "P24941", 36, "2.7.11.22", "Enzyme", [2]),
    ("CHEMBL204", "P00734", 92, "3.4.21.5", "Enzyme", [3]),
    ("CHEMBL205", "P00918", 94, "4.2.1.1|4.2.1.69", "Enzyme", [4]),
    ("CHEMBL1807", "P05023", 101, "7.2.2.13", "Transporter", [7]),
    ("CHEMBL203", "P00533", 147, "2.7.10.1", "Receptor", [2]),
    ("CHEMBL5216", "P11172", 3516, "2.4.2.10|4.1.1.23", "Enzyme", [2, 4]),
    ("CHEMBL4411", "Q9H7Z7", 2727, "5.3.99.3", "Enzyme", [5]),
    ("CHEMBL4829", "O00763", 3146, "6.4.1.2", "Enzyme", [6]),
    # Deliberately synthetic EC7 on an independently matched enzyme anchor.
    ("CHEMBL980007", "P04035", 7007, "7.1.1.1", "Enzyme", [7]),
    ("CHEMBL980016", "Q00006", 9016, "1.1.1.34|7.1.1.1", "Enzyme", [1, 7]),
    ("CHEMBL980005", "Q00005", 5, "5.1.-.-", None, [5]),
    ("CHEMBL980006", "Q00006", 6, "6.1.-.-", None, [6]),
    ("CHEMBL980008", "Q00008", 8, None, None, []),
    # Mutated CDK2 input retains its EC annotation despite the declared inactivity.
    ("CHEMBL980009", "P24941", 7009, "2.7.11.22", "Enzyme", []),
)


def _business(case):
    target, accession, component, raw, _, _ = case
    codes = (raw or "").split("|") if raw else []
    obj = {
        "accession": accession,
        "component_id": component,
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "target_component_synonyms": [
            {"syn_type": "EC_NUMBER", "component_synonym": token} for token in codes
        ],
    }
    name = _CHEMBL_NAMES.get(target, target)
    if target == "CHEMBL980009":
        name = "Catalytically inactive cyclin-dependent kinase 2"
    if name != target:
        obj["component_description"] = name
    return {
        "target_id": target,
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "pref_name": name,
        "taxonomy_id": 9606,
        "primary_component_id": component,
        "component_accessions": json.dumps([accession]),
        "target_components": json.dumps(obj),
        "target_ec_numbers": raw,
    }


def _observations(records):
    result = {}
    for row in records:
        target = row.get("target_id") or row["chembl.target.target_id"]
        result[target] = tuple(
            row.get(key) or None
            for key in (
                "effective_class",
                "iuphar_class",
                "iuphar_subclasses",
                "ec_top_level_categories",
                "ec_assignment_status",
                "ec_evidence",
                "target_working_subclass",
                "target_subclass_status",
                "target_subclass_evidence",
            )
        )
    return result


def _effective_observations(records):
    result = {}
    for row in records:
        target = row.get("target_id") or row["chembl.target.target_id"]
        assert target not in result
        result[target] = (
            row["enzyme_subclass_projection_version"],
            row["effective_subclasses"],
        )
    return result


def _verify_exports(table, expected, layer, dest, effective=None):
    assert _observations(table.to_pylist()) == expected
    if effective is not None:
        assert _effective_observations(table.to_pylist()) == effective
    writer = ExportWriterAdapter()
    for fmt, delimiter in (("csv", ","), ("tsv", "\t"), ("xlsx", None)):
        path = writer.write_export(
            table=table, table_name="target", layer=layer, fmt=fmt, output_dir=str(dest)
        )
        if delimiter is None:
            rows = restore_xlsx_table(path).to_pylist()
        else:
            with Path(path).open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream, delimiter=delimiter))
            if effective is not None:
                for row in rows:
                    if row["effective_subclasses"] == "":
                        row["effective_subclasses"] = None
        assert _observations(rows) == expected
        if effective is not None:
            assert _effective_observations(rows) == effective


def _joined_target(inputs, target, accession, raw):
    return {
        **{"chembl.target." + key: value for key, value in inputs.items()},
        "entity_id": "chembl:" + target,
        "uniprot.idmapping.uniprot_accession": accession,
        "uniprot.protein.accession": accession,
        "uniprot.protein.taxonomy_id": 9606,
        "uniprot.protein.protein_ec_numbers": "3.4.21.5"
        if target == "CHEMBL203"
        else raw,
        "_source_providers": '["chembl","uniprot"]',
        "_enrichment_status": "complete",
        "content_hash": _SOURCE_HASH,
    }


def _prepare_records(adapter, schema):
    standalone, joined = [], []
    for index, case in enumerate(_CASES):
        target, accession, _, raw, pharma, groups = case
        inputs = _business(case)
        result = adapter.classify_record(
            inputs,
            input_row_id=target,
            run_id=_RUN,
            run_started_at=_STARTED.isoformat(),
        ).projection
        assert json.loads(result["ec_top_level_categories"]) == groups
        if pharma:
            assert result["effective_class"] == pharma
        assert valid_ec_decision({**inputs, **result})
        record = {
            **dict.fromkeys(schema.columns),
            **inputs,
            **result,
            "entity_id": "chembl:" + target,
            "content_hash": _SOURCE_HASH,
            "species_group_flag": False,
            "_dq_warn": False,
            "_dq_error": False,
            "_index": index,
        }
        standalone.append(record)
        joined.append(_joined_target(inputs, target, accession, raw))
    _assert_enzyme_subclasses(standalone)
    return standalone, joined


def _assert_enzyme_subclasses(records):
    expected = {
        "CHEMBL402": "Oxidoreductase",
        "CHEMBL301": "Transferase",
        "CHEMBL204": "Hydrolase",
        "CHEMBL205": "Lyase",
        "CHEMBL4411": "Isomerase",
        "CHEMBL4829": "Ligase",
        "CHEMBL980007": "Translocase",
        "CHEMBL980016": "Multifunctional",
        "CHEMBL5216": "Multifunctional",
    }
    for record in records:
        target = record.get("target_id") or record["chembl.target.target_id"]
        assert valid_subclass_decision(record)
        if target in expected:
            assert record["target_working_subclass"] == expected[target], target
            assert record["target_subclass_status"] == "local"
        if target == "CHEMBL5216":
            assert record["iuphar_class"] is None
            witness = json.loads(record["target_subclass_evidence"])["form_review"]
            assert (
                witness["component_id"] == "3516"
                and witness["uniprot_entry_version"] == 249
            )
        if target == "CHEMBL980016":
            assert record["effective_class"] == "Enzyme"
            evidence = json.loads(record["target_subclass_evidence"])
            assert evidence["reason"] == "multiple_confirmed_ec_subclasses"
            assert "form_review" not in evidence
            assert "form_review_reason" not in evidence
        if target == "CHEMBL205":
            evidence = json.loads(record["ec_evidence"])
            assert evidence["component_codes"] == ["4.2.1.1", "4.2.1.69"]
            assert evidence["reported_groups"] == [4]
        if target == "CHEMBL980009":
            assert record["effective_class"] == "Enzyme"
            assert record["ec_assignment_status"] == "conflicting_activity_name"
            assert record["ec_top_level_categories"] == "[]"
            assert record["target_working_subclass"] is None
            assert record["target_subclass_status"] == "conflicting"
            evidence = json.loads(record["ec_evidence"])
            assert evidence["reason"] == "declared_inactivity"
            assert evidence["reported_groups"] == [2]
            assert evidence["sources"][0]["raw"] == ["2.7.11.22"]
        if target == "CHEMBL1807":
            assert record["effective_class"] == "Transporter"
            assert record["ec_top_level_categories"] == "[7]"
            assert json.loads(record["iuphar_subclasses"]) == ["Transporters"]
            assert record["target_subclass_status"] == "local"
            assert record["target_working_subclass"] == "P-type ATPases"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target_contract", "gold_contract"),
    [("3.5.0", "1.5.0"), ("3.6.0", "1.6.0")],
)
async def test_catalytic_axis_survives_silver_gold_and_exports(
    tmp_path, target_contract, gold_contract
):
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    candidate = target_contract == "3.6.0"
    # This fixture tests persisted transport of a verified proof. Raw external
    # source verification is tested separately, including the retained UMPS run.
    proof = (
        ReviewedEnzymeEvidence(
            True,
            True,
            "synthetic_class",
            "synthetic_form",
            dict.fromkeys(REVIEWED_ENZYME_SOURCE_FILES, "a" * 64),
        )
        if candidate
        else None
    )
    schema = (
        ChEMBLTargetGoldSchemaV36 if candidate else ChEMBLTargetGoldSchemaV35
    ).to_schema()
    arrow_schema = CHEMBL_TARGET_SCHEMA_V36 if candidate else CHEMBL_TARGET_SCHEMA_V35
    standalone, joined = _prepare_records(
        IupharTargetClassificationAdapter(
            profile, table_contract=target_contract, reviewed_enzyme_evidence=proof
        ),
        schema,
    )
    standalone_silver = [
        {
            **{k: v for k, v in row.items() if k in arrow_schema.names},
            "_run_id": _RUN,
            "_run_type": "incremental",
            "_ingestion_ts": _STARTED.isoformat(),
            "_source": "chembl",
            "_source_batch_id": _RUN,
        }
        for row in standalone
    ]
    silver = SilverWriter(
        base_path=tmp_path / "silver",
        logger=NoOpLogger(),
        runtime_request=SilverWriterRuntimeServicesRequest(
            clock=SystemClock(),
            merge_resilience_policy=replace(
                build_default_silver_merge_policy(), plain_write_process_isolation=False
            ),
        ),
    )
    gold = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await silver.write_silver(
        table_name="chembl.target",
        records=standalone_silver,
        primary_keys=["target_id"],
        schema=arrow_schema,
    )
    await gold.write_gold(
        table_name="chembl.target",
        records=standalone,
        schema=schema,
        primary_keys=["target_id"],
        mode="overwrite",
    )
    session = TargetClassificationRunState(
        classifier=IupharTargetClassificationAdapter(
            profile,
            table_contract=target_contract,
            joined_ec_sources=True,
            reviewed_enzyme_evidence=proof,
        ),
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "ec-readback",
    )
    stage = CompositeTargetClassification(
        session, table_contract=target_contract, gold_contract_version=gold_contract
    )
    classified = stage.apply(pl.DataFrame(joined), run_id=_RUN, started_at=_STARTED)
    if candidate:
        # Simulate a seed coalesce replacing the approved classification column.
        classified = classified.with_columns(
            pl.lit('["Enzymes"]').alias("effective_subclasses")
        )
    sealed = stage.refresh_content_hash(stage.seal_decision(classified))
    composite = sealed.to_dicts()
    _assert_enzyme_subclasses(composite)
    collision = next(
        row for row in composite if row["chembl.target.target_id"] == "CHEMBL203"
    )
    assert collision["effective_class"] == "Receptor"
    assert collision["ec_assignment_status"] == "conflicting_sources"
    assert json.loads(collision["ec_top_level_categories"]) == []
    assert json.loads(collision["ec_evidence"])["reported_groups"] == [2, 3]
    assert all(valid_ec_decision(row) for row in composite)
    composite_schema = resolve_composite_target_gold_schema(gold_contract).to_schema()
    await silver.write_silver_merged(
        "composite/target", composite, primary_keys=["chembl.target.target_id"]
    )
    await gold.write_gold_merged(
        "composite/target",
        project_gold_classification_frame(sealed, composite_schema).to_dicts(),
        schema=composite_schema,
    )
    for owner, records in (("chembl", standalone), ("composite", composite)):
        expected = _observations(records)
        effective = _effective_observations(records) if candidate else None
        if effective is not None:
            assert all(valid_effective_enzyme_subclasses(row) for row in records)
            assert effective["CHEMBL402"] == (
                ENZYME_SUBCLASS_PROJECTION_VERSION,
                '["Oxidoreductase"]',
            )
            assert effective["CHEMBL5216"] == (
                ENZYME_SUBCLASS_PROJECTION_VERSION,
                '["Multifunctional"]',
            )
            assert effective["CHEMBL980016"] == (
                ENZYME_SUBCLASS_PROJECTION_VERSION,
                '["Multifunctional"]',
            )
            assert effective["CHEMBL980009"] == (
                ENZYME_SUBCLASS_PROJECTION_VERSION,
                "[]",
            )
        for layer in ("silver", "gold"):
            table = DeltaTable(tmp_path / layer / owner / "target").to_pyarrow_table()
            if not candidate and owner == "composite" and layer == "gold":
                assert "effective_subclasses" not in table.column_names
            _verify_exports(
                table, expected, layer, tmp_path / "exports" / owner / layer, effective
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["chembl", "composite"])
@pytest.mark.parametrize(
    ("contract", "composite_contract", "version", "standalone_schema"),
    [
        ("3.7.0", "1.7.0", "1.1.0", ChEMBLTargetGoldSchemaV37),
        ("4.0.0", "2.0.0", "1.2.0", ChEMBLTargetGoldSchemaV40),
    ],
)
async def test_v37_gold_rejects_wrong_marker_and_preserves_umps(
    tmp_path, owner, contract, composite_contract, version, standalone_schema
):
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    target, accession, _, raw, _, _ = case = next(
        case for case in _CASES if case[0] == "CHEMBL5216"
    )
    inputs = _business(case)
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    if owner == "chembl":
        schema = standalone_schema.to_schema()
        decision = (
            IupharTargetClassificationAdapter(profile, table_contract=contract)
            .classify_record(
                inputs,
                input_row_id=target,
                run_id=_RUN,
                run_started_at=_STARTED.isoformat(),
            )
            .projection
        )
        row = {
            **dict.fromkeys(schema.columns),
            **inputs,
            **decision,
            "entity_id": "chembl:" + target,
            "content_hash": _SOURCE_HASH,
            "species_group_flag": False,
            "_dq_warn": False,
            "_dq_error": False,
            "_index": 0,
        }

        async def write(record):
            await writer.write_gold(
                table_name="chembl.target",
                records=[record],
                schema=schema,
                primary_keys=["target_id"],
                mode="overwrite",
            )

    else:
        schema = resolve_composite_target_gold_schema(composite_contract).to_schema()
        session = TargetClassificationRunState(
            classifier=IupharTargetClassificationAdapter(
                profile, table_contract=contract, joined_ec_sources=True
            ),
            evidence=_Evidence(),
            mode="enrich",
            normalization_version=profile.normalization_version,
            rules_version=profile.rules_version,
            classification_schema_version=profile.classification_schema_version,
            matching_policy_version=profile.matching_policy_version,
            occurrence_id_factory=lambda: "v37-readback",
        )
        stage = CompositeTargetClassification(
            session, table_contract=contract, gold_contract_version=composite_contract
        )
        frame = stage.apply(
            pl.DataFrame([_joined_target(inputs, target, accession, raw)]),
            run_id=_RUN,
            started_at=_STARTED,
        )
        sealed = stage.refresh_content_hash(stage.seal_decision(frame))
        row = project_gold_classification_frame(sealed, schema).to_dicts()[0]

        async def write(record):
            await writer.write_gold_merged("composite/target", [record], schema=schema)

    error_type = (
        GoldWriteValidationFailure if owner == "chembl" else GoldContractValidationError
    )
    marker = "effective_subclass_projection_version"
    missing = {key: value for key, value in row.items() if key != marker}
    for invalid in (missing, {**row, marker: None}, {**row, marker: "1.0.0"}):
        with pytest.raises(error_type, match="effective_subclass"):
            await write(invalid)
        assert not (tmp_path / owner / "target" / "_delta_log").exists()

    await write(row)
    stored = DeltaTable(tmp_path / owner / "target").to_pyarrow_table().to_pylist()[0]
    evidence = json.loads(stored["ec_evidence"])
    assert stored[marker] == version
    if version == "1.2.0":
        readback = DeltaTable(tmp_path / owner / "target").to_pyarrow_table()
        path = ExportWriterAdapter().write_export(
            table=readback,
            table_name="target",
            layer="gold",
            fmt="xlsx",
            output_dir=str(tmp_path / "export"),
        )
        assert (
            restore_xlsx_table(path).to_pylist()[0]["effective_subclasses"]
            == '["Multifunctional"]'
        )
    assert stored["target_id"] == target
    assert stored["effective_subclasses"] == '["Multifunctional"]'
    assert (evidence["accession"], evidence["component_id"]) == ("P11172", "3516")


@pytest.mark.parametrize(
    ("target_taxon", "protein_taxon", "multiple_components", "groups"),
    [
        (9606, "9606.0", False, [1]),
        ("9606.0", 9606, False, [1]),
        ("0009606.000", 9606, False, [1]),
        (float("nan"), "9606.0", False, [1]),
        (10116, "10116.0", False, [1]),
        (9606, 10116, False, []),
        (9606, None, False, []),
        (9606, 9606, True, []),
    ],
)
def test_joined_ec_scope_preserves_equivalent_taxa(
    target_taxon: int | float | str,
    protein_taxon: int | str | None,
    multiple_components: bool,
    groups: list[int],
) -> None:
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    session = TargetClassificationRunState(
        classifier=IupharTargetClassificationAdapter(
            profile, table_contract="3.7.0", joined_ec_sources=True
        ),
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "ec-taxonomy-scope",
    )
    case = ("CHEMBL980008", "Q00008", 8, None, None, [])
    row = _joined_target(_business(case), case[0], case[1], "1.1.1.1")
    row["chembl.target.taxonomy_id"] = target_taxon
    if isinstance(target_taxon, float) and math.isnan(target_taxon):
        row["taxonomy_id"] = 9606
    if target_taxon == 10116:
        row["chembl.target.organism"] = "Rattus norvegicus"
    if multiple_components:
        first = json.loads(row["chembl.target.target_components"])
        second = {**first, "accession": "Q00009", "component_id": 9}
        row["chembl.target.target_components"] = json.dumps([first, second])
        row["chembl.target.component_accessions"] = json.dumps([case[1], "Q00009"])
    row["uniprot.protein.taxonomy_id"] = protein_taxon
    stage = CompositeTargetClassification(
        session, table_contract="3.7.0", gold_contract_version="1.7.0"
    )
    frame = stage.apply(pl.DataFrame([row]), run_id=_RUN, started_at=_STARTED)
    result = stage.seal_decision(frame).row(0, named=True)
    assert json.loads(result["ec_top_level_categories"]) == groups
    assert json.loads(result["effective_subclasses"]) == (
        ["Oxidoreductase"] if groups else []
    )
    assert valid_ec_decision(result)


def test_v34_subclass_evidence_accepts_legacy_taxonomy_representation() -> None:
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.4.0")
    business = _business(("CHEMBL980008", "Q00008", 8, None, None, []))
    business.update(taxonomy_id="9606.0", target_type="PROTEIN FAMILY")
    decision = adapter.classify_record(
        business,
        input_row_id="CHEMBL980008",
        run_id=_RUN,
        run_started_at=_STARTED.isoformat(),
    ).projection
    assert decision["target_subclass_status"] == "out_of_scope"
    assert json.loads(decision["target_subclass_evidence"])["taxon"] == "9606.0"
    full_row = {**business, **decision}
    assert valid_subclass_decision(full_row)
    assert not valid_subclass_decision({**full_row, "taxonomy_id": "10116.0"})


@pytest.mark.parametrize(("raw", "expected"), [("2.7.11.n1", [2]), ("2.7.n1", [])])
def test_ec_axis_matches_ranked_policy_and_ignores_unbound_enrichment(raw, expected):
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(
        profile, table_contract="3.5.0", joined_ec_sources=True
    )
    business = _business(("CHEMBL980008", "Q00008", 8, raw, None, []))
    inputs = {
        **business,
        "uniprot.protein.accession": "Q00001",
        "target_ec_sources_v1": {
            "uniprot": {
                "raw": "1.1.1.34",
                "accession": "Q00001",
                "bound": True,
                "target_id": business["target_id"],
                "primary_component_id": 8,
                "taxonomy_id": 9606,
            }
        },
    }
    result = adapter.classify_record(
        inputs,
        input_row_id=business["target_id"],
        run_id=_RUN,
        run_started_at=_STARTED.isoformat(),
    ).projection
    assert json.loads(result["ec_top_level_categories"]) == expected
    assert valid_ec_decision({**inputs, **result})
    if expected:
        assert result["effective_class"] == "Enzyme.Transferase"
        assert not valid_ec_decision(
            {**inputs, **result, "component_accessions": '["Q00001"]'}
        )
        evidence = json.loads(result["ec_evidence"])
        assert evidence["sources"][0]["parsed"][0]["confirmed_levels"] == [
            "2",
            "2.7",
            "2.7.11",
        ]
        assert evidence["sources"][1]["groups"] == []
        assert evidence["reported_groups"] == [2]
        evidence["reported_groups"] = [1]
        assert not valid_ec_decision(
            {**inputs, **result, "ec_evidence": serialize_json_canonical(evidence)}
        )


@pytest.mark.parametrize("form_field", ["pref_name", "ec_component_form"])
def test_inactive_form_blocks_bound_ec_from_effective_class(form_field):
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.5.0")
    business = _business(("CHEMBL980108", "Q00008", 8, "2.7.1.1", None, []))
    qualifier = "Catalytically inactive protein kinase"
    business["pref_name"] = "Uncharacterized protein"
    if form_field == "pref_name":
        business["pref_name"] = qualifier
    else:
        component = json.loads(business["target_components"])
        component["component_description"] = qualifier
        business["target_components"] = json.dumps(component)
    result = adapter.classify_record(
        business,
        input_row_id=business["target_id"],
        run_id=_RUN,
        run_started_at=_STARTED.isoformat(),
    ).projection
    assert result["effective_class"] is None
    assert result["ec_assignment_status"] == "conflicting_activity_name"
    assert json.loads(result["ec_top_level_categories"]) == []
    evidence = json.loads(result["ec_evidence"])
    assert evidence["qualified_name_field"] == form_field
    assert evidence["reported_groups"] == [2]
