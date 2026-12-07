"""Read independent catalytic decisions from prepared standalone and Composite tables."""

from __future__ import annotations

import csv
import json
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
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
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
from tests.integration.composite.test_target_classification_post_join import (
    _Evidence,
    _SOURCE_HASH,
    _STARTED,
)

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
_RUN = "3b7ed7fc-6377-47c3-b266-8e5e13de3f75"
# Compact source-bound controls from ChEMBL target records plus two synthetic rare EC classes.
_CASES = (
    ("CHEMBL402", "P04035", 312, "1.1.1.34", "Enzyme", [1]),
    ("CHEMBL301", "P24941", 36, "2.7.11.22", "Enzyme", [2]),
    ("CHEMBL204", "P00734", 92, "3.4.21.5", "Enzyme", [3]),
    ("CHEMBL205", "P00918", 94, "4.2.1.1|4.2.1.69", "Enzyme", [4]),
    ("CHEMBL1807", "P05023", 101, "7.2.2.13", "Transporter", [7]),
    ("CHEMBL203", "P00533", 147, "2.7.10.1", "Receptor", [2]),
    ("CHEMBL5216", "P11172", 3516, "2.4.2.10|4.1.1.23", None, [2, 4]),
    ("CHEMBL980005", "Q00005", 5, "5.1.-.-", None, [5]),
    ("CHEMBL980006", "Q00006", 6, "6.1.-.-", None, [6]),
    ("CHEMBL980008", "Q00008", 8, None, None, []),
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
    return {
        "target_id": target,
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "pref_name": target,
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
                "ec_top_level_categories",
                "ec_assignment_status",
                "ec_evidence",
            )
        )
    return result


def _verify_exports(table, expected, layer, dest):
    assert _observations(table.to_pylist()) == expected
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
        assert _observations(rows) == expected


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
        joined.append(
            {
                **{"chembl.target." + k: v for k, v in inputs.items()},
                "entity_id": record["entity_id"],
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
        )
    return standalone, joined


@pytest.mark.asyncio
async def test_catalytic_axis_survives_silver_gold_and_exports(tmp_path):
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )
    schema = ChEMBLTargetGoldSchemaV35.to_schema()
    standalone, joined = _prepare_records(
        IupharTargetClassificationAdapter(profile, table_contract="3.5.0"), schema
    )
    standalone_silver = [
        {
            **{k: v for k, v in row.items() if k in CHEMBL_TARGET_SCHEMA_V35.names},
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
        schema=CHEMBL_TARGET_SCHEMA_V35,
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
            profile, table_contract="3.5.0", joined_ec_sources=True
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
        session, table_contract="3.5.0", gold_contract_version="1.5.0"
    )
    sealed = stage.refresh_content_hash(
        stage.seal_decision(
            stage.apply(pl.DataFrame(joined), run_id=_RUN, started_at=_STARTED)
        )
    )
    composite = sealed.to_dicts()
    collision = next(
        row for row in composite if row["chembl.target.target_id"] == "CHEMBL203"
    )
    assert collision["effective_class"] == "Receptor"
    assert collision["ec_assignment_status"] == "conflicting_sources"
    assert json.loads(collision["ec_top_level_categories"]) == []
    assert json.loads(collision["ec_evidence"])["reported_groups"] == [2, 3]
    assert all(valid_ec_decision(row) for row in composite)
    composite_schema = resolve_composite_target_gold_schema("1.5.0").to_schema()
    await silver.write_silver_merged(
        "composite/target", composite, primary_keys=["chembl.target.target_id"]
    )
    await gold.write_gold_merged(
        "composite/target",
        project_gold_classification_frame(sealed, composite_schema).to_dicts(),
        schema=composite_schema,
    )
    for owner, expected in (
        ("chembl", _observations(standalone)),
        ("composite", _observations(composite)),
    ):
        for layer in ("silver", "gold"):
            table = DeltaTable(tmp_path / layer / owner / "target").to_pyarrow_table()
            _verify_exports(
                table, expected, layer, tmp_path / "exports" / owner / layer
            )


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
