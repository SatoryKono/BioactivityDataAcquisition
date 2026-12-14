"""Check isolated Silver replay without changing historical identity inputs."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest
import yaml
from deltalake import write_deltalake

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
    render_canonical_target_rows,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V1,
    CANONICAL_FORMAT_V2,
    KERNEL_EXTENDED_V1,
    KERNEL_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.storage.target_candidate_qualification import (
    verify_qualification_silver_binding,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_input,
    verify_source_classifications,
)
from iuphar_target_class.csv_io import read_csv_records
from iuphar_target_class.identity_channels import (
    CANDIDATE_REPLAY_V1,
    candidate_business_fields,
)
from iuphar_target_class.stage0.io import sha256_bytes
from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
    _profile,
)

pytestmark = pytest.mark.unit

_EXPORT = CohortExportRequest(
    source_path=Path("synthetic.arrow"),
    source_sha256="a" * 64,
    source_format=ARROW_SOURCE_FORMAT,
    source_schema_version=NORMALIZED_TARGET_SCHEMA,
    approval_reference="synthetic",
    environment="test",
    input_contract_version=KERNEL_EXTENDED_V1,
    canonical_format_version=CANONICAL_FORMAT_V2,
)
_BUSINESS = {
    "target_id": "CHEMBL1",
    "target_type": "SINGLE PROTEIN",
    "taxonomy_id": 9606,
    "pref_name": "Synthetic protein",
    "organism": "Homo sapiens",
    "component_accessions": '["P12345"]',
    "target_ec_numbers": '["3.1.3.1"]',
}
_CONTRACTS = ("3.1.0", "3.2.0", "3.3.0", "3.4.0", "3.5.0", "3.6.0", "3.7.0", "4.0.0")


def _contaminated() -> dict[str, object]:
    derived = {
        alias: "42"
        for contract in _CONTRACTS
        for key in target_classification_fields_for_version(contract)
        for alias in (key, f"chembl.target.{key}", f"{key}__seed", f"seed__{key}")
    }
    return {
        **_BUSINESS,
        **derived,
        "unknown_field": "new output",
        "content_hash": "previous",
        "description": "legacy alias",
        "source_business_data": "{}",
        "protein_classifications": "joined",
        "gene_name": "previous",
        "independent_family_assertion": "42",
        "uniprot_accession": "Q12345",
        "target_ec_sources_v1": {"chembl": {"bound": True}},
        "chembl.target.target_id": "CHEMBL2",
    }


def test_replay_fields_match_standalone_business_and_hash_contracts(pytestconfig):
    path = pytestconfig.rootpath / "configs/entities/chembl/target.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    groups = config["schema"]["column_groups"]
    fields = next(group["fields"] for group in groups if group["name"] == "business")
    assert fields == config["hash_policy"]["hash_policy"]["include_fields"]
    projected = candidate_business_fields(dict.fromkeys([*reversed(fields), "new"]))
    assert list(projected) == fields
    assert candidate_business_fields(_contaminated()) == _BUSINESS


@pytest.mark.parametrize("kernel", [KERNEL_V1, KERNEL_EXTENDED_V1])
@pytest.mark.parametrize("format_version", [CANONICAL_FORMAT_V1, CANONICAL_FORMAT_V2])
def test_replay_isolates_all_output_contracts_and_rejects_direct_id(
    kernel, format_version
):
    request = replace(
        _EXPORT, input_contract_version=kernel, canonical_format_version=format_version
    )
    expected = render_canonical_target_rows([_BUSINESS], request=request)
    replayed = render_canonical_target_rows(
        [_contaminated()], request=request, replay_version=CANDIDATE_REPLAY_V1
    )
    assert replayed == expected
    _, rows = read_csv_records(replayed[0])
    assert rows[0]["target_id"] == ""
    assert json.loads(rows[0]["source_business_data"]) == _BUSINESS
    for column in ("chembl.target.target_working_subclass", "pref_name", "provider_id"):
        with pytest.raises(ValueError, match="cannot declare a direct IUPHAR identity"):
            render_canonical_target_rows(
                [_contaminated()],
                request=replace(request, direct_iuphar_id_column=column),
                replay_version=CANDIDATE_REPLAY_V1,
            )


@pytest.mark.parametrize("contract", _CONTRACTS)
def test_classification_input_keeps_legacy_aliases_only_for_historical_calls(contract):
    fields = target_classification_fields_for_version(contract)
    row = _contaminated()
    assert (
        classification_input(row, fields, replay_version=CANDIDATE_REPLAY_V1)
        == _BUSINESS
    )
    legacy = classification_input(row, fields)
    assert legacy["target_description"] == "legacy alias"
    assert legacy["uniprot_accession"] == "Q12345"
    assert set(legacy).isdisjoint(fields)


def test_silver_reclassification_cannot_consume_joined_accession(tmp_path):
    profile = _profile(tmp_path)
    business = {**_BUSINESS, "component_accessions": None, "target_ec_numbers": None}
    result = IupharTargetClassificationAdapter(profile).classify_record(
        business,
        input_row_id="candidate:CHEMBL1",
        run_id="migration-validation",
        run_started_at="1970-01-01T00:00:00+00:00",
    )
    assert result.projection["iuphar_target_id"] is None
    row = {**business, **result.projection, "uniprot_accession": "P12345"}
    layers = {"silver": [row], "gold": [row]}
    verify_source_classifications(layers, profile, replay_version=CANDIDATE_REPLAY_V1)
    with pytest.raises(ValueError, match="candidate classification differs"):
        verify_source_classifications(layers, profile)


def test_unknown_replay_version_cannot_select_legacy_input():
    with pytest.raises(ValueError, match="unsupported candidate Silver replay"):
        classification_input(_BUSINESS, (), replay_version="unknown")
    with pytest.raises(ValueError, match="unsupported candidate Silver replay"):
        render_canonical_target_rows([_BUSINESS], request=_EXPORT, replay_version="")


def test_physical_silver_replay_checks_business_values_and_excludes_previous_decisions(
    tmp_path,
):
    silver = tmp_path / "silver"
    row = {**_BUSINESS, "target_working_subclass": "old", "ec_evidence": "{}"}
    write_deltalake(str(silver), pa.Table.from_pylist([row]))
    canonical, _, _ = render_canonical_target_rows([_BUSINESS], request=_EXPORT)
    cohort = tmp_path / "cohort.csv"
    cohort.write_bytes(canonical)
    request = SimpleNamespace(
        cohort=cohort, cohort_sha256=sha256_bytes(canonical), target_kind="protein"
    )
    verify_qualification_silver_binding(
        tmp_path, silver, request, replay_version=CANDIDATE_REPLAY_V1
    )
    row["pref_name"] = "changed"
    write_deltalake(str(silver), pa.Table.from_pylist([row]), mode="overwrite")
    with pytest.raises(ValueError, match="differs from physical Silver"):
        verify_qualification_silver_binding(
            tmp_path, silver, request, replay_version=CANDIDATE_REPLAY_V1
        )
