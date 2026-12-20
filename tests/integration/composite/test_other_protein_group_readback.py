"""Exact-record controls for local groups on both prepared Gold surfaces."""

from __future__ import annotations

import json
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
    ChEMBLTargetGoldSchemaV34,
)
from bioetl.domain.normalization.target_component_roles import (
    ROLE_VOCABULARY_VERSION,
    project_role_assertions,
    restore_role_triples,
)
from bioetl.domain.normalization.target_subclass_decision import valid_subclass_decision
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from tests.integration.composite.test_target_classification_post_join import (
    _Evidence,
    _STARTED,
    _SOURCE_HASH,
    _check_subclass_exports,
    _subclass_snapshot,
)

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
_FIXTURE = Path(__file__).with_name("other_protein_group_controls.json")
_DIGEST = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
_ACCEPTED = {
    "CHEMBL2108": "Cyclins",
    "CHEMBL2165": "Cyclins",
    "CHEMBL2582": "Cyclins",
    "CHEMBL2120": "Growth factors",
    "CHEMBL2139": "Growth factor-binding proteins",
    "CHEMBL2157": "Chemokines",
}
_HOLDS = {
    "CHEMBL1783": "long_precursor_role_unresolved",
    "CHEMBL3610": "parent_class_unconfirmed",
    "CHEMBL2388": "parent_class_unconfirmed",
    "CHEMBL2632": "parent_class_unconfirmed",
    "CHEMBL3460": "parent_class_unconfirmed",
}


def _decision(adapter, row):
    return adapter.classify_record(
        row,
        input_row_id=row["target_id"],
        run_id="other-group-controls",
        run_started_at=_STARTED.isoformat(),
    ).projection


def _check_control(key, raw, fields):
    ev = json.loads(fields["target_subclass_evidence"])
    assert valid_subclass_decision({**raw, **fields})
    if key == "CHEMBL4860":
        assert fields["target_working_subclass"] == "Other protein targets"
        assert (
            fields["iuphar_target_id"] == "2844"
            and "910" in fields["iuphar_family_ids"]
        )
        assert (
            fields["target_subclass_status"] == "official" and ev["source"] == "GtoPdb"
        )
        return
    assert (
        fields["iuphar_target_id"] is None
        and json.loads(fields["iuphar_subclasses"]) == []
    )
    assert ev["taxon"] == "9606" and ev["component_id"] == str(
        int(raw["primary_component_id"])
    )
    assert (
        len(ev["sequence_sha256"])
        == len(ev["uniprot_record_sha256"])
        == len(ev["chembl_component_sha256"])
        == 64
    )
    if key in _HOLDS:
        assert fields["target_working_subclass"] is None and ev["admission"] == "No-Go"
        assert ev["reason"] == _HOLDS[key]
        if key == "CHEMBL2632":
            assert ev["reviewed_group"] == "MHC class I antigen presentation"
        if key == "CHEMBL3460":
            assert ev["reviewed_group"] == "MHC class II antigen presentation"
        if key == "CHEMBL2388":
            assert fields["effective_class"] is None

        return
    assert (
        fields["target_subclass_status"] == "local"
        and fields["target_working_subclass"] == _ACCEPTED[key]
    )
    assert ev["family_status"] == "unassigned" and ev["release"].startswith("ChEMBL_37")


@pytest.mark.asyncio
async def test_reviewed_other_group_gold_and_exports(tmp_path):
    raw_controls = json.loads(_FIXTURE.read_bytes())
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        _DIGEST,
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.4.0")
    schema = ChEMBLTargetGoldSchemaV34.to_schema()
    standalone, joined = [], []
    assert set(raw_controls) == set(_ACCEPTED) | set(_HOLDS) | {"CHEMBL4860"}
    for index, (key, raw) in enumerate(raw_controls.items()):
        fields = _decision(adapter, raw)
        _check_control(key, raw, fields)
        identity = "chembl:" + key
        standalone.append(
            {
                **dict.fromkeys(schema.columns),
                **raw,
                **fields,
                "entity_id": identity,
                "content_hash": _SOURCE_HASH,
                "species_group_flag": False,
                "_dq_warn": False,
                "_dq_error": False,
                "_index": index,
            }
        )
        joined.append(
            {
                **{"chembl.target." + k: v for k, v in raw.items()},
                "uniprot.idmapping.uniprot_accession": json.loads(
                    raw["component_accessions"]
                )[0],
                "entity_id": identity,
                "_source_providers": '["chembl"]',
                "_enrichment_status": "complete",
                "content_hash": _SOURCE_HASH,
            }
        )
    writer = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await writer.write_gold(
        table_name="chembl.target",
        records=standalone,
        schema=schema,
        primary_keys=["target_id"],
        mode="overwrite",
    )
    expected = _subclass_snapshot(standalone)
    _check_subclass_exports(
        DeltaTable(tmp_path / "gold/chembl/target").to_pyarrow_table(),
        expected,
        tmp_path / "standalone",
    )
    session = TargetClassificationRunState(
        classifier=adapter,
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "other-groups",
    )
    stage = CompositeTargetClassification(
        session, table_contract="3.4.0", gold_contract_version="1.4.0"
    )
    classified = stage.apply(
        pl.DataFrame(joined), run_id="other-group-controls", started_at=_STARTED
    )
    sealed = stage.refresh_content_hash(stage.seal_decision(classified))
    cg = resolve_composite_target_gold_schema("1.4.0").to_schema()
    await writer.write_gold_merged(
        "composite/target",
        project_gold_classification_frame(sealed, cg).to_dicts(),
        schema=cg,
    )
    _check_subclass_exports(
        DeltaTable(tmp_path / "gold/composite/target").to_pyarrow_table(),
        expected,
        tmp_path / "composite",
    )
    cyclin = raw_controls["CHEMBL2108"]
    component = json.loads(cyclin["target_components"])
    wrong_form = json.dumps(
        {**component, "component_description": "unspecified isolated fragment"}
    )
    for delta in (
        {"target_id": "CHEMBL99999999"},
        {"taxonomy_id": 9544},
        {"target_type": "PROTEIN COMPLEX"},
        {"primary_component_id": 999},
        {"target_components": wrong_form},
    ):
        assert (
            _decision(adapter, {**cyclin, **delta})["target_subclass_status"] != "local"
        )


def _role_component(component_id: int, accession: str, form: str) -> dict[str, object]:
    return {
        "component_id": component_id,
        "accession": accession,
        "tax_id": 9606,
        "component_description": form,
        "component_type": "PROTEIN",
        "relationship": "PROTEIN SUBUNIT",
    }


def _role_review(
    component_id: int,
    accession: str,
    form: str,
    role_id: str,
    reference: str,
) -> dict[str, object]:
    return {
        "subject_type": "component",
        "component_id": str(component_id),
        "accession": accession,
        "taxon": "9606",
        "form": form,
        "role_id": role_id,
        "references": [reference],
    }


@pytest.mark.asyncio
async def test_composite_readback_restores_four_role_assertions(tmp_path):
    raw_controls = json.loads(_FIXTURE.read_bytes())
    raw = raw_controls["CHEMBL4860"]
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        _DIGEST,
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.4.0")
    components = [
        _role_component(11, "P11111", "First subunit"),
        _role_component(22, "P22222", "Second subunit"),
    ]
    reviews = [
        {
            "subject_type": "component",
            "component_id": "11",
            "accession": "P11111",
            "taxon": "9606",
            "form": "First subunit",
            "role_id": "catalytic_subunit",
            "references": ["PMID:C1"],
        },
        {
            "subject_type": "component",
            "component_id": "11",
            "accession": "P11111",
            "taxon": "9606",
            "form": "First subunit",
            "role_id": "ligand_binding_subunit",
            "references": ["PMID:L1"],
        },
        {
            "subject_type": "component",
            "component_id": "22",
            "accession": "P22222",
            "taxon": "9606",
            "form": "Second subunit",
            "role_id": "regulatory_subunit",
            "references": ["PMID:R2"],
        },
        {
            "subject_type": "complex",
            "complex_id": "CHEMBL4860",
            "role_id": "scaffold",
            "references": ["PMID:CX"],
        },
    ]
    joined = {
        **{"chembl.target." + key: value for key, value in raw.items()},
        "chembl.target.target_id": "CHEMBL4860",
        "chembl.target.target_type": "PROTEIN COMPLEX",
        "chembl.target.taxonomy_id": 9606,
        "chembl.target.complex_id": "CHEMBL4860",
        "chembl.target.target_components": json.dumps(components),
        "uniprot.idmapping.uniprot_accession": json.loads(raw["component_accessions"])[
            0
        ],
        "entity_id": "chembl:CHEMBL4860",
        "_source_providers": '["chembl"]',
        "_enrichment_status": "complete",
        "content_hash": _SOURCE_HASH,
    }
    session = TargetClassificationRunState(
        classifier=adapter,
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "role-readback",
    )
    stage = CompositeTargetClassification(
        session, table_contract="3.4.0", gold_contract_version="1.4.0"
    )
    classified = stage.apply(
        pl.DataFrame([joined]), run_id="role-readback", started_at=_STARTED
    )
    classified_row = classified.to_dicts()[0]
    restored = project_role_assertions(
        {
            "target_id": classified_row["chembl.target.target_id"],
            "target_type": classified_row["chembl.target.target_type"],
            "taxonomy_id": classified_row["chembl.target.taxonomy_id"],
            "complex_id": classified_row["chembl.target.complex_id"],
            "target_components": classified_row["chembl.target.target_components"],
        },
        reviews,
        version=ROLE_VOCABULARY_VERSION,
    )
    assert restore_role_triples(restored) == (
        ("CHEMBL4860", "scaffold", ("PMID:CX",)),
        ("11", "catalytic_subunit", ("PMID:C1",)),
        ("11", "ligand_binding_subunit", ("PMID:L1",)),
        ("22", "regulatory_subunit", ("PMID:R2",)),
    )
    sealed = stage.refresh_content_hash(stage.seal_decision(classified))
    schema = resolve_composite_target_gold_schema("1.4.0").to_schema()
    writer = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await writer.write_gold_merged(
        "composite/target",
        project_gold_classification_frame(sealed, schema).to_dicts(),
        schema=schema,
    )
    gold = DeltaTable(tmp_path / "gold/composite/target").to_pyarrow_table()
    assert "target_components" not in gold.column_names
    assert "component_role" not in gold.column_names
    reread = project_role_assertions(
        {
            "target_id": "CHEMBL4860",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "complex_id": "CHEMBL4860",
            "target_components": joined["chembl.target.target_components"],
        },
        reviews,
        version=ROLE_VOCABULARY_VERSION,
    )
    assert restore_role_triples(reread) == restore_role_triples(restored)
    historical = _decision(adapter, raw)
    assert "component_role_assertions" not in historical
    assert historical["target_working_subclass"] == "Other protein targets"


@pytest.mark.asyncio
async def test_composite_compares_duplicate_accession_form_and_fold_links() -> None:
    raw_controls = json.loads(_FIXTURE.read_bytes())
    raw = raw_controls["CHEMBL4860"]
    profile = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        _DIGEST,
        require_acceptance=True,
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.4.0")
    components = [
        _role_component(1, "P99999", "Catalytic chain"),
        _role_component(2, "P99999", "Regulatory chain"),
        _role_component(3, "P3", "Isoform 2"),
        _role_component(4, "P4", "Fragment"),
        _role_component(5, "P5", "Processed chain"),
    ]
    reviews = [
        _role_review(1, "P99999", "Catalytic chain", "catalytic_subunit", "PMID:A"),
        _role_review(2, "P99999", "Regulatory chain", "regulatory_subunit", "PMID:B"),
        _role_review(3, "P3", "Isoform 2", "adapter", "PMID:I"),
        _role_review(4, "P4", "Fragment", "scaffold", "PMID:F"),
        _role_review(5, "P5", "Processed chain", "auxiliary_subunit", "PMID:P"),
    ]
    row = {
        "target_id": "CHEMBL4860",
        "target_type": "PROTEIN COMPLEX",
        "taxonomy_id": 9606,
        "complex_id": "CHEMBL4860",
        "target_components": json.dumps(components),
    }
    before = project_role_assertions(row, reviews, version=ROLE_VOCABULARY_VERSION)
    joined = {
        **{"chembl.target." + key: value for key, value in raw.items()},
        "chembl.target.target_id": "CHEMBL4860",
        "chembl.target.target_type": "PROTEIN COMPLEX",
        "chembl.target.taxonomy_id": 9606,
        "chembl.target.complex_id": "CHEMBL4860",
        "chembl.target.target_components": json.dumps(components),
        "uniprot.idmapping.uniprot_accession": json.loads(raw["component_accessions"])[
            0
        ],
        "entity_id": "chembl:CHEMBL4860",
        "_source_providers": '["chembl"]',
        "_enrichment_status": "complete",
        "content_hash": _SOURCE_HASH,
    }
    session = TargetClassificationRunState(
        classifier=adapter,
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "role-form-readback",
    )
    stage = CompositeTargetClassification(
        session, table_contract="3.4.0", gold_contract_version="1.4.0"
    )
    classified = stage.apply(
        pl.DataFrame([joined]), run_id="role-form-readback", started_at=_STARTED
    )
    classified_row = classified.to_dicts()[0]
    folded = project_role_assertions(
        row, list(reversed(reviews)), version=ROLE_VOCABULARY_VERSION
    )
    after = project_role_assertions(
        {
            "target_id": classified_row["chembl.target.target_id"],
            "target_type": classified_row["chembl.target.target_type"],
            "taxonomy_id": classified_row["chembl.target.taxonomy_id"],
            "complex_id": classified_row["chembl.target.complex_id"],
            "target_components": classified_row["chembl.target.target_components"],
        },
        reviews,
        version=ROLE_VOCABULARY_VERSION,
    )
    assert len(before.assertions) == 2
    assert len(folded.assertions) == 2
    assert len(after.assertions) == 2
    assert [item.assertion_key for item in before.assertions] == [
        item.assertion_key for item in folded.assertions
    ]
    assert [item.assertion_key for item in before.assertions] == [
        item.assertion_key for item in after.assertions
    ]
    assert {item.subject.component_id: item.role_id for item in after.assertions} == {
        "1": "catalytic_subunit",
        "2": "regulatory_subunit",
    }
    assert "form_blocks_automatic_transfer" in after.uncertainty
