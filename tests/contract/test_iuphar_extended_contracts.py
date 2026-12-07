"""Contract checks for the inactive extended IUPHAR Gold projections."""

import csv
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pandera.pandas as pa
import pytest

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
    target_classification_fields_for_version,
)
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV33,
    ChEMBLTargetGoldSchemaV34,
)
from bioetl.domain.contracts.gold.composite import CompositeTargetGoldSchemaV120
from bioetl.domain.contracts.gold.composite_target_v140 import (
    CompositeTargetGoldSchemaV140,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.infrastructure.adapters.iuphar import load_isolated_extended_qualification
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    SupplementalCsv,
    SupplementalRecord,
    parse_supplemental_csv,
)
from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS
from iuphar_target_class.hierarchy import FamilyNode, validate_family_graph
from iuphar_target_class.policy import GRAPH_MAX_DEPTH, GRAPH_MAX_VISITED_NODES
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
    resolve_reference_annotations,
    validate_reference_projection,
)
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)
from iuphar_target_class.identifier_normalization import (
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
)
from tests.contract.schemas._schema_row_helpers import minimal_schema_dataframe

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

SCHEMAS = (ChEMBLTargetGoldSchemaV33, CompositeTargetGoldSchemaV120)
STANDALONE = target_classification_fields_for_version("3.3.0")
COMPOSITE = (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_V33_FIELDS)
_LANOSTEROL = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "fixtures/golden/gold/iuphar_self_reviewed_lanosterol_v1.json"
    ).read_bytes()
)


def _frame(schema_cls):
    frame = minimal_schema_dataframe(schema_cls)
    if "species_group_flag" in frame:
        frame["species_group_flag"] = False
    return frame


def test_classification_field_sets() -> None:
    assert len(STANDALONE) == len(set(STANDALONE)) == 24
    assert len(COMPOSITE) == len(set(COMPOSITE)) == 13
    assert len(TARGET_CLASSIFICATION_DETAIL_FIELDS) == 11
    assert set(STANDALONE) == set(COMPOSITE) | set(TARGET_CLASSIFICATION_DETAIL_FIELDS)
    assert set(STANDALONE) <= set(SCHEMAS[0].to_schema().columns)
    assert set(COMPOSITE) <= set(SCHEMAS[1].to_schema().columns)
    assert set(TARGET_CLASSIFICATION_DETAIL_FIELDS).isdisjoint(
        SCHEMAS[1].to_schema().columns
    )


@pytest.mark.parametrize(
    "schema_cls,fields", [(SCHEMAS[0], STANDALONE), (SCHEMAS[1], COMPOSITE)]
)
def test_nullable_string_fields_and_strict_extras(schema_cls, fields) -> None:
    schema = schema_cls.to_schema()
    assert schema.strict is True
    for name in fields:
        assert schema.columns[name].nullable
        assert str(schema.columns[name].dtype) in {"str", "string[pyarrow]"}
    frame = _frame(schema_cls)
    schema_cls.validate(frame)
    for name in fields:
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema_cls.validate(frame.drop(columns=[name]))
    frame["unexpected_field"] = "extra"
    with pytest.raises(
        (pa.errors.SchemaError, pa.errors.SchemaErrors), match="unexpected_field"
    ):
        schema_cls.validate(frame)


@pytest.mark.parametrize("schema_cls", SCHEMAS)
@pytest.mark.parametrize("missing", TARGET_CLASSIFICATION_V33_FIELDS)
def test_atomic_pairs(schema_cls, missing) -> None:
    frame = _frame(schema_cls)
    for name, value in zip(
        TARGET_CLASSIFICATION_V33_FIELDS,
        ("Family", "0104", "Type", "03-02"),
        strict=True,
    ):
        frame[name] = value
    validated = schema_cls.validate(frame)
    assert validated.loc[0, "iuphar_family_id"] == "0104"
    assert validated.loc[0, "iuphar_type_index"] == "03-02"
    frame[missing] = None
    with pytest.raises(pa.errors.SchemaError):
        schema_cls.validate(frame)


@pytest.mark.parametrize("schema_cls", SCHEMAS)
def test_matched_without_target_id_is_rejected(schema_cls) -> None:
    frame = _frame(schema_cls)
    schema_cls.validate(frame)
    frame["iuphar_match_status"] = "matched"
    with pytest.raises(pa.errors.SchemaError):
        schema_cls.validate(frame)


@pytest.mark.parametrize("schema_cls", SCHEMAS)
def test_target_id_and_annotation_require_matched_status(schema_cls) -> None:
    frame = _frame(schema_cls)
    frame["iuphar_target_id"] = "0104"
    with pytest.raises(pa.errors.SchemaError):
        schema_cls.validate(frame)
    frame["iuphar_target_id"] = None
    frame["iuphar_annotation_status"] = "partial"
    with pytest.raises(pa.errors.SchemaError):
        schema_cls.validate(frame)


def test_reference_projection_accepts_reference_and_rejects_invented_pair() -> None:
    # All identifiers, names, and provenance below are synthetic test data.
    provenance = Provenance("source", "row", "hash", "accepted")
    catalog = ReferenceCatalog(
        (),
        (Membership("target", "0104", "human", "target", None, provenance),),
        (),
        (
            TypeAssertion(
                "target", "Type", "03-02", "human", "target", None, provenance
            ),
        ),
        (),
        (),
        Limits(100, 10),
    )
    reference = AcceptedReference(
        "v1", catalog, (FamilyDefinition("0104", "Family", provenance),)
    )
    projection = resolve_reference_annotations(
        ("target",), reference, taxon="human", entity="target"
    )
    assert (projection.iuphar_family_name, projection.iuphar_family_id) == (
        "Family",
        "0104",
    )
    assert (projection.iuphar_type_name, projection.iuphar_type_index) == (
        "Type",
        "03-02",
    )
    validate_reference_projection(projection, reference)
    with pytest.raises(ValueError, match="accepted reference"):
        validate_reference_projection(
            replace(projection, iuphar_family_name="Invented"), reference
        )
    for change in (
        {"iuphar_family_id": "9999"},
        {"iuphar_type_name": "Invented"},
        {"iuphar_type_index": "99-99"},
        {"iuphar_type_index": None},
        {"dictionary_version": "other"},
        {"taxon": "mouse"},
        {"entity": "component"},
        {"component": "other"},
        {"candidate_ids": ("other",)},
    ):
        with pytest.raises(ValueError, match="accepted reference"):
            validate_reference_projection(replace(projection, **change), reference)


def test_source_backed_self_reviewed_membership_projection() -> None:
    root = Path(__file__).resolve().parents[2]
    fixture = json.loads(
        (
            root / "tests/fixtures/golden/gold/iuphar_self_reviewed_membership_v1.json"
        ).read_text(encoding="utf-8")
    )
    sources = root / "configs/reference/iuphar/2026.3.1/sources/reviewed"
    target = parse_supplemental_csv(
        (sources / "_IUPHAR_target.csv").read_bytes(), "_IUPHAR_target.csv"
    )
    family = parse_supplemental_csv(
        (sources / "_IUPHAR_family.csv").read_bytes(), "_IUPHAR_family.csv"
    )
    assert target.sha256 == fixture["target_source_sha256"]
    assert family.sha256 == fixture["family_source_sha256"]
    target_row = target.records[fixture["target_record"] - 1]
    family_row = family.records[fixture["family_record"] - 1]
    assert target_row.sha256 == fixture["target_record_sha256"]
    assert family_row.sha256 == fixture["family_record_sha256"]
    for row in (target_row, family_row):
        assert row.fields["family_id"] == fixture["family_id"]
        assert row.fields["family_name"] == fixture["family_name"]
        assert row.fields["Type_name"] == fixture["type_name"]
        assert row.fields["type_index"] == fixture["type_index"]
    assert target_row.fields["target_id"] == fixture["target_id"]
    assert fixture["target_id"] in family_row.tokens["target_id"]
    target_provenance = Provenance(
        "_IUPHAR_target.csv",
        str(target_row.record_number),
        target_row.sha256,
        fixture["decision"],
    )
    family_provenance = Provenance(
        "_IUPHAR_family.csv",
        str(family_row.record_number),
        family_row.sha256,
        fixture["decision"],
    )
    catalog = ReferenceCatalog(
        (),
        (
            Membership(
                fixture["target_id"],
                fixture["family_id"],
                None,
                "target",
                None,
                target_provenance,
            ),
        ),
        (),
        (
            TypeAssertion(
                fixture["target_id"],
                fixture["type_name"],
                fixture["type_index"],
                None,
                "target",
                None,
                target_provenance,
            ),
        ),
        (),
        (),
        Limits(100, 10),
    )
    reference = AcceptedReference(
        "self-reviewed-v1",
        catalog,
        (
            FamilyDefinition(
                fixture["family_id"], fixture["family_name"], family_provenance
            ),
        ),
    )
    projection = resolve_reference_annotations(
        (fixture["target_id"],), reference, taxon=None, entity="target"
    )
    assert (projection.iuphar_family_id, projection.iuphar_family_name) == (
        fixture["family_id"],
        fixture["family_name"],
    )
    assert (projection.iuphar_type_name, projection.iuphar_type_index) == (
        fixture["type_name"],
        fixture["type_index"],
    )
    assert set(projection.provenance) == {target_provenance, family_provenance}
    validate_reference_projection(projection, reference)
    for change in (
        {"iuphar_family_id": "0002"},
        {"iuphar_family_name": "unreviewed family"},
        {"iuphar_type_name": "unreviewed type"},
        {"iuphar_type_index": "99-99"},
    ):
        with pytest.raises(ValueError, match="accepted reference"):
            validate_reference_projection(replace(projection, **change), reference)


@pytest.fixture(scope="module")
def lanosterol_review_sources():
    root = Path(__file__).resolve().parents[2]
    base = root / "configs/reference/iuphar"
    reviewed = base / "2026.3.1/sources/reviewed"
    target_name, family_name = "_IUPHAR_target.csv", "_IUPHAR_family.csv"
    target = parse_supplemental_csv((reviewed / target_name).read_bytes(), target_name)
    family = parse_supplemental_csv((reviewed / family_name).read_bytes(), family_name)
    assert target.sha256 == _LANOSTEROL["target_source_sha256"]
    assert family.sha256 == _LANOSTEROL["family_source_sha256"]
    raw_path = base / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
    protein_path = base / "extended-v1/ex012-uniprot-2026-04.tsv"
    assert (
        hashlib.sha256(raw_path.read_bytes()).hexdigest()
        == _LANOSTEROL["raw_source_sha256"]
    )
    assert (
        hashlib.sha256(protein_path.read_bytes()).hexdigest()
        == _LANOSTEROL["uniprot_sha256"]
    )
    with raw_path.open(encoding="utf-8-sig", newline="") as handle:
        next(handle)  # release comment precedes the CSV header
        raw = list(csv.DictReader(handle))
    with protein_path.open(encoding="utf-8", newline="") as handle:
        proteins = {row["Entry"]: row for row in csv.DictReader(handle, delimiter="\t")}
    ledger = json.loads((base / "extended-v1/reviewed-inputs.json").read_bytes())
    entries = {(row["source"], row["source_row"]): row for row in ledger["ledger"]}
    case_records = [
        number
        for case in _LANOSTEROL["cases"]
        for species_records in case["records"]
        for number in species_records
    ]
    selected = {
        row["source_row"]
        for row in ledger["ledger"]
        if row["source"] == target_name
        and "target_family_type_mismatch" in row["rules"]
    }
    assert len(case_records) == len(set(case_records)) == 126
    assert set(case_records) == selected
    assert {
        key for key, value in proteins.items() if value["Reviewed"] != "reviewed"
    } == {"Q5RK24"}
    return target, family, raw, proteins, entries


@pytest.mark.parametrize(
    ("number", "family_id", "rule", "closure_row", "fields", "unsupported_field"),
    [
        pytest.param(
            101,
            "0104",
            "target_family_type_mismatch",
            (104, "enzyme", (690,)),
            {"parent_family_id": "0690-2", "type": "Enzyme.Isomerase"},
            "parent_family_id",
            id="family-101-0104",
        ),
        pytest.param(
            128,
            "0139",
            "3_02_type_example",
            (139, "grouping", (863,)),
            {
                "parent_family_id": "0863",
                "type": "Enzyme.Transferase",
                "type_index": "3-02",
            },
            None,
            id="family-128-0139",
        ),
        pytest.param(
            229,
            "0241",
            "3_02_type_example",
            (241, "grouping", (690,)),
            {
                "parent_family_id": "0690-4",
                "type": "Enzyme.Hydrolase",
                "type_index": "3-02",
            },
            "parent_family_id",
            id="family-229-0241",
        ),
        pytest.param(
            518,
            "0690-1",
            "hyphenated_family_id",
            (690, "grouping", ()),
            {},
            "family_id",
            id="family-518-0690-1",
        ),
        pytest.param(
            519,
            "0690-2",
            "hyphenated_family_id",
            (690, "grouping", ()),
            {},
            "family_id",
            id="family-519-0690-2",
        ),
        pytest.param(
            520,
            "0690-3",
            "hyphenated_family_id",
            (690, "grouping", ()),
            {},
            "family_id",
            id="family-520-0690-3",
        ),
        pytest.param(
            521,
            "0690-4",
            "hyphenated_family_id",
            (690, "grouping", ()),
            {},
            "family_id",
            id="family-521-0690-4",
        ),
        pytest.param(
            522,
            "0690-5",
            "hyphenated_family_id",
            (690, "grouping", ()),
            {},
            "family_id",
            id="family-522-0690-5",
        ),
        pytest.param(
            523,
            "0690-6",
            "hyphenated_family_id",
            (690, "grouping", ()),
            {},
            "family_id",
            id="family-523-0690-6",
        ),
        pytest.param(
            529,
            "0698",
            "kinases_homonym",
            (698, "grouping", (690,)),
            {"family_name": "Kinases", "parent_family_id": "0690-2"},
            "parent_family_id",
            id="family-529-0698",
        ),
        pytest.param(
            645,
            "0864-1",
            "hyphenated_family_id",
            (864, "grouping", ()),
            {},
            "family_id",
            id="family-645-0864-1",
        ),
        pytest.param(
            806,
            "1054",
            "kinases_homonym",
            (1054, "other_protein", (970,)),
            {
                "family_name": "Kinases",
                "type": "Ion Channel.Voltage-gated ion channel",
                "type_index": "2-04",
            },
            None,
            id="family-806-1054",
        ),
    ],
)
def test_selected_family_rows_against_ledger_and_pinned_closure(
    number,
    family_id,
    rule,
    closure_row,
    fields,
    unsupported_field,
    lanosterol_review_sources,
) -> None:
    """Check only the documented row-specific observations, not whole-row admission."""
    _, family, raw, _, ledger = lanosterol_review_sources
    record = family.records[number - 1]
    entry = ledger["_IUPHAR_family.csv", number]
    assert (
        (entry["source"], entry["source_row"])
        == (
            family.source_name,
            record.record_number,
        )
        == ("_IUPHAR_family.csv", number)
    )
    assert entry["source_sha256"] == family.sha256
    assert entry["record_sha256"] == record.sha256
    assert entry["rules"] == [rule]
    assert record.fields["family_id"] == family_id
    for field, expected in fields.items():
        assert record.fields[field] == expected

    # These correspondences are explicitly reviewed for these records only.
    assert [row for row in FAMILY_ROWS if row[0] == closure_row[0]] == [closure_row]
    if number in {101, 806}:
        raw_rows = [row for row in raw if row["Family id"] == str(closure_row[0])]
        raw_targets = {row["Target id"] for row in raw_rows}
        assert raw_targets == set(record.tokens["target_id"])
        if number == 101:
            assert len(raw_targets) == 15
        else:
            assert raw_targets == {"2972", "3013", "3073", "3105"}
            assert {row["Family name"] for row in raw_rows} == {
                "Kinases (<i>Plasmodium</i> spp.)"
            }
            assert {row["Type"] for row in raw_rows} == {"other_protein"}

    # Use the actual pinned graph: missing here is not absence from all releases.
    nodes = tuple(
        FamilyNode(str(source_id), tuple(map(str, parents)), source_type)
        for source_id, source_type, parents in FAMILY_ROWS
    )
    limits = {
        "max_depth": GRAPH_MAX_DEPTH,
        "max_visited_nodes": GRAPH_MAX_VISITED_NODES,
    }
    assert validate_family_graph(nodes, (str(closure_row[0]),), **limits) is None
    if unsupported_field is not None:
        defect = validate_family_graph(
            nodes, (record.fields[unsupported_field],), **limits
        )
        assert defect is not None
        assert (defect.code, defect.message) == ("graph_error", "отсутствующая семья")


def test_family_101_unsupported_id_rejected_in_reviewed_projection(
    lanosterol_review_sources,
) -> None:
    """Exercise the semantic validator against the source-backed F086 test review."""
    _, family, raw, _, ledger = lanosterol_review_sources
    record = family.records[_LANOSTEROL["family_record"] - 1]
    entry = ledger[family.source_name, record.record_number]
    assert record.record_number == 101
    assert (
        record.sha256 == entry["record_sha256"] == _LANOSTEROL["family_record_sha256"]
    )
    assert family.sha256 == entry["source_sha256"]
    assert record.fields["family_id"] == _LANOSTEROL["family_id"] == "0104"
    target_id = "639"
    assert any(case["target"] == target_id for case in _LANOSTEROL["cases"])
    assert target_id in record.tokens["target_id"]
    raw_matches = [
        row
        for row in raw
        if (row["Target id"], row["Family id"])
        == (target_id, _LANOSTEROL["raw_family_id"])
    ]
    assert len(raw_matches) == 1
    assert (
        raw_matches[0]["Family name"]
        == record.fields["family_name"]
        == _LANOSTEROL["family_name"]
    )
    unsupported_id = record.fields["parent_family_id"]
    assert unsupported_id == "0690-2"
    assert unsupported_id not in {str(row[0]) for row in FAMILY_ROWS}

    # This is the existing self-reviewed fixture's membership, not ledger admission.
    provenance = Provenance(
        family.source_name,
        str(record.record_number),
        record.sha256,
        _LANOSTEROL["decision"],
    )
    reference = AcceptedReference(
        "self-reviewed-lanosterol-v1",
        ReferenceCatalog(
            (),
            (Membership(target_id, "0104", None, "target", None, provenance),),
            (),
            (),
            (),
            (),
            Limits(100, 10),
        ),
        (FamilyDefinition("0104", _LANOSTEROL["family_name"], provenance),),
    )
    projection = resolve_reference_annotations(
        (target_id,), reference, taxon=None, entity="target"
    )
    assert (projection.iuphar_family_id, projection.iuphar_family_name) == (
        "0104",
        _LANOSTEROL["family_name"],
    )
    validate_reference_projection(projection, reference)
    with pytest.raises(ValueError, match="accepted reference"):
        validate_reference_projection(
            replace(projection, iuphar_family_id=unsupported_id), reference
        )


def _species_coherent_record(
    source: SupplementalCsv, numbers: list[int], expected_genes: set[tuple[str, str]]
) -> SupplementalRecord:
    """Select a source record only when both gene anchors agree with the taxon."""
    assert expected_genes and all(all(pair) for pair in expected_genes)
    records = [source.records[number - 1] for number in numbers]
    coherent = [
        record
        for record in records
        if (record.fields["ensembl_gene"], record.fields["entrez_gene"])
        in expected_genes
    ]
    assert len(records) == 3 and len(coherent) == 1
    return coherent[0]


@pytest.mark.parametrize(
    ("case_index", "taxon_index"),
    [
        pytest.param(
            case_index,
            taxon_index,
            id=f"{case['target']}-{case['type']}-{taxon}",
        )
        for case_index, case in enumerate(_LANOSTEROL["cases"])
        for taxon_index, taxon in enumerate(_LANOSTEROL["taxa"])
    ],
)
def test_source_reviewed_enzyme_projection(
    case_index, taxon_index, lanosterol_review_sources
):
    """F086: qualify individual fixture assertions, not the production ledger."""
    target, family, raw, proteins, ledger = lanosterol_review_sources
    case = _LANOSTEROL["cases"][case_index]
    taxon = _LANOSTEROL["taxa"][taxon_index]
    accession = case["accessions"][taxon_index]
    protein = proteins[accession]
    assert protein["Organism (ID)"] == taxon
    ec_classes = {
        part.strip().split(".")[0] for part in protein["EC number"].split(";")
    }
    expected_class = {"Enzyme.Transferase": "2", "Enzyme.Oxidoreductase": "1"}[
        case["type"]
    ]
    assert len(ec_classes) == 1
    assert (ec_classes == {expected_class}) is case["ec_match"]
    family_row = family.records[_LANOSTEROL["family_record"] - 1]
    assert family_row.sha256 == _LANOSTEROL["family_record_sha256"]
    assert family_row.fields["family_id"] == _LANOSTEROL["family_id"]
    assert family_row.fields["family_name"] == _LANOSTEROL["family_name"]
    assert case["target"] in family_row.tokens["target_id"]
    species, symbol = {
        "9606": ("Human", "HGNC symbol"),
        "10090": ("Mouse", "MGI symbol"),
        "10116": ("Rat", "RGD symbol"),
    }[taxon]
    matching = [
        row
        for row in raw
        if row["Target id"] == case["target"]
        and row["Family id"] == _LANOSTEROL["raw_family_id"]
        and accession in row[f"{species} SwissProt"].split("|")
    ]
    assert matching and all(
        row["Family name"] == _LANOSTEROL["family_name"] for row in matching
    )
    assert protein["Gene Names (primary)"] in {row[symbol] for row in matching}
    expected_genes = {
        (row[f"{species} Ensembl Gene"], row[f"{species} Entrez Gene"])
        for row in matching
    }
    for number in case["records"][taxon_index]:
        record = target.records[number - 1]
        entry = ledger["_IUPHAR_target.csv", number]
        assert record.sha256 == entry["record_sha256"]
        assert entry["source_sha256"] == target.sha256
        assert "target_family_type_mismatch" in entry["rules"]
        assert (record.fields["target_id"], record.fields["swissprot"]) == (
            case["target"],
            accession,
        )
        assert (record.fields["family_id"], record.fields["family_name"]) == (
            _LANOSTEROL["family_id"],
            _LANOSTEROL["family_name"],
        )
        assert (record.fields["type"], record.fields["type_index"]) == (
            case["type"],
            case["index"],
        )

    # The accepted type, if any, is specific to this target and taxon. For 639,
    # the other supplemental assertion supplies the reviewed oxidoreductase pair.
    accepted = [
        item
        for item in _LANOSTEROL["cases"]
        if item["target"] == case["target"]
        and item["accessions"][taxon_index] == accession
        and item["ec_match"]
        and protein["Reviewed"] == "reviewed"
    ]
    assert len(accepted) <= 1
    accepted_case = accepted[0] if accepted else None
    membership_row = _species_coherent_record(
        target, case["records"][taxon_index], expected_genes
    )
    decision = _LANOSTEROL["decision"]
    membership_provenance = Provenance(
        "_IUPHAR_target.csv",
        str(membership_row.record_number),
        membership_row.sha256,
        decision,
    )
    family_provenance = Provenance(
        "_IUPHAR_family.csv", str(family_row.record_number), family_row.sha256, decision
    )
    types = ()
    if accepted_case is not None:
        type_row = _species_coherent_record(
            target, accepted_case["records"][taxon_index], expected_genes
        )
        type_entry = ledger["_IUPHAR_target.csv", type_row.record_number]
        assert type_row.sha256 == type_entry["record_sha256"]
        assert (type_row.fields["target_id"], type_row.fields["swissprot"]) == (
            case["target"],
            accession,
        )
        assert (type_row.fields["type"], type_row.fields["type_index"]) == (
            accepted_case["type"],
            accepted_case["index"],
        )
        type_provenance = Provenance(
            "_IUPHAR_target.csv", str(type_row.record_number), type_row.sha256, decision
        )
        types = (
            TypeAssertion(
                case["target"],
                accepted_case["type"],
                accepted_case["index"],
                taxon,
                "target",
                None,
                type_provenance,
            ),
        )
    reference = AcceptedReference(
        "self-reviewed-lanosterol-v1",
        ReferenceCatalog(
            (),
            (
                Membership(
                    case["target"],
                    _LANOSTEROL["family_id"],
                    taxon,
                    "target",
                    None,
                    membership_provenance,
                ),
            ),
            (),
            types,
            (),
            (),
            Limits(100, 10),
        ),
        (
            FamilyDefinition(
                _LANOSTEROL["family_id"], _LANOSTEROL["family_name"], family_provenance
            ),
        ),
    )
    projection = resolve_reference_annotations(
        (case["target"],), reference, taxon=taxon, entity="target"
    )
    assert (projection.iuphar_family_id, projection.iuphar_family_name) == (
        _LANOSTEROL["family_id"],
        _LANOSTEROL["family_name"],
    )
    assert (projection.iuphar_type_name, projection.iuphar_type_index) == (
        (accepted_case["type"], accepted_case["index"])
        if accepted_case is not None
        else (None, None)
    )
    expected_provenance = {membership_provenance, family_provenance}
    if types:
        expected_provenance.add(types[0].provenance)
    assert set(projection.provenance) == expected_provenance
    for provenance in projection.provenance:
        if provenance.origin_group == "_IUPHAR_target.csv":
            source_row = target.records[int(provenance.source_row) - 1]
            assert (
                source_row.fields["ensembl_gene"],
                source_row.fields["entrez_gene"],
            ) in expected_genes
    validate_reference_projection(projection, reference)
    wrong_type = (
        (case["type"], case["index"])
        if not case["ec_match"] or protein["Reviewed"] != "reviewed"
        else (family_row.fields["Type_name"], family_row.fields["type_index"])
    )
    with pytest.raises(ValueError, match="accepted reference"):
        validate_reference_projection(
            replace(
                projection,
                iuphar_type_name=wrong_type[0],
                iuphar_type_index=wrong_type[1],
            ),
            reference,
        )
    other_taxon = "10090" if taxon == "9606" else "9606"
    with pytest.raises(ValueError, match="accepted reference"):
        validate_reference_projection(replace(projection, taxon=other_taxon), reference)


@pytest.mark.parametrize(
    ("number", "target_id", "accession", "gene", "raw_family", "ec_class", "agrees"),
    [
        pytest.param(1, "1238", "Q8TCD5", "NT5C", "248", "3", True, id="1238-NT5C"),
        pytest.param(
            85, "3128", "Q9NR19", "ACSS2", "1036", "2", False, id="3128-ACSS2"
        ),
    ],
)
def test_other_enzyme_records_against_pinned_sources(
    number,
    target_id,
    accession,
    gene,
    raw_family,
    ec_class,
    agrees,
    lanosterol_review_sources,
) -> None:
    """Compare the broad enzyme class, without accepting other record fields."""
    target, _, raw, _, ledger = lanosterol_review_sources
    root = Path(__file__).resolve().parents[2]
    path = (
        root
        / "configs/reference/iuphar/extended-v1/ex012-uniprot-additional-2026-04.tsv"
    )
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == "8ac62c9cdc83ca33d9d2c9183bedf63558c8770607b02c3a0ac1db5da608b74d"
    )
    with path.open(encoding="utf-8", newline="") as handle:
        proteins = {row["Entry"]: row for row in csv.DictReader(handle, delimiter="\t")}
    assert set(proteins) == {"Q8TCD5", "Q9NR19"}
    protein = proteins[accession]
    assert (
        protein["Reviewed"],
        protein["Organism (ID)"],
        protein["Gene Names (primary)"],
    ) == (
        "reviewed",
        "9606",
        gene,
    )

    record = target.records[number - 1]
    entry = ledger["_IUPHAR_target.csv", number]
    assert entry["decision"] == "unresolved"
    assert entry["source_sha256"] == target.sha256
    assert entry["record_sha256"] == record.sha256
    assert (
        record.fields["target_id"],
        record.fields["swissprot"],
        record.fields["gene_name"],
    ) == (
        target_id,
        accession,
        gene,
    )
    matches = [
        row
        for row in raw
        if row["Target id"] == target_id and row["Family id"] == raw_family
    ]
    assert len(matches) == 1
    assert (matches[0]["Human SwissProt"], matches[0]["HGNC symbol"]) == (
        accession,
        gene,
    )
    assert (
        record.fields["type"]
        == {
            "3": "Enzyme.Hydrolase",
            "2": "Enzyme.Transferase",
        }[ec_class]
    )
    classes = {part.strip().split(".")[0] for part in protein["EC number"].split(";")}
    assert (classes == {ec_class}) is agrees


@pytest.mark.parametrize(
    ("target_id", "family_id", "type_name", "type_index"),
    [
        ("1797", "0320", "Receptor.Catalytic Receptor", "1-02"),
        ("2435", "0104", "Enzyme.Transferase", "3-02"),
    ],
)
def test_self_reviewed_target_type_remains_target_specific(
    target_id: str, family_id: str, type_name: str, type_index: str
) -> None:
    """Source-backed self-review is not a species or production admission."""
    sources = (
        Path(__file__).resolve().parents[2]
        / "configs/reference/iuphar/2026.3.1/sources/reviewed"
    )
    target = parse_supplemental_csv(
        (sources / "_IUPHAR_target.csv").read_bytes(), "_IUPHAR_target.csv"
    )
    family = parse_supplemental_csv(
        (sources / "_IUPHAR_family.csv").read_bytes(), "_IUPHAR_family.csv"
    )
    assert (
        target.sha256
        == "4756ff664c195aa5b54031d4403fe8eed8a144abfe9a6c3882978d1ec445b440"
    )
    assert (
        family.sha256
        == "3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3"
    )
    target_row = next(
        row for row in target.records if row.fields["target_id"] == target_id
    )
    family_row = next(
        row for row in family.records if row.fields["family_id"] == family_id
    )
    assert target_row.fields["family_id"] == family_id
    assert target_row.fields["Type_name"] == type_name
    assert target_row.fields["type_index"] == type_index
    target_origin = Provenance(
        "_IUPHAR_target.csv",
        str(target_row.record_number),
        target.sha256,
        "self-review",
    )
    family_origin = Provenance(
        "_IUPHAR_family.csv",
        str(family_row.record_number),
        family.sha256,
        "self-review",
    )
    catalog = ReferenceCatalog(
        (),
        (Membership(target_id, family_id, None, "target", None, target_origin),),
        (),
        (
            TypeAssertion(
                target_id, type_name, type_index, None, "target", None, target_origin
            ),
        ),
        (),
        (),
        Limits(100, 10),
    )
    reference = AcceptedReference(
        "self-reviewed-v1",
        catalog,
        (FamilyDefinition(family_id, family_row.fields["family_name"], family_origin),),
    )
    projection = resolve_reference_annotations(
        (target_id,), reference, taxon=None, entity="target"
    )
    assert (
        projection.iuphar_family_id,
        projection.iuphar_type_name,
        projection.iuphar_type_index,
    ) == (
        family_id,
        type_name,
        type_index,
    )
    validate_reference_projection(projection, reference)
    if target_id == "2435":
        assert family_row.fields["Type_name"] == "Enzyme.Isomerase"
        with pytest.raises(ValueError, match="accepted reference"):
            validate_reference_projection(
                replace(projection, iuphar_type_name="Enzyme.Isomerase"), reference
            )


def test_source_scoped_candidate_preserves_target_specific_types() -> None:
    """The stored candidate joins only agreeing source rows, never admitting them."""
    root = Path(__file__).resolve().parents[2] / "configs/reference/iuphar"
    profile = root / "extended-v3/candidate-profile.json"
    raw = root / "raw-species-v2/candidate-profile.json"

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    qualification = load_isolated_extended_qualification(
        profile,
        digest(profile),
        raw_profile=raw,
        raw_profile_sha256=digest(raw),
        usage="isolated_qualification",
        limits=Limits(1_000_000, 10_000),
    )
    reference = qualification.reference
    for target, family, name, index in (
        ("1797", "0320", "Receptor.Catalytic Receptor", "1-02"),
        ("2435", "0104", "Enzyme.Transferase", "3-02"),
    ):
        result = resolve_reference_annotations(
            (target,), reference, taxon="9606", entity="target"
        )
        assert (
            result.iuphar_family_id,
            result.iuphar_type_name,
            result.iuphar_type_index,
        ) == (
            family,
            name,
            index,
        )
        assert any("#Family id" in item.origin_group for item in result.provenance)
        assert any("#Human " in item.origin_group for item in result.provenance)
        assert any(
            item.origin_group.endswith("/_IUPHAR_target.csv")
            for item in result.provenance
        )
        validate_reference_projection(result, reference)
    conflict = resolve_reference_annotations(
        ("2754",), reference, taxon="9606", entity="target"
    )
    assert conflict.iuphar_type_name is None
    assert conflict.iuphar_type_index is None
    outside_species = resolve_reference_annotations(
        ("1797",), reference, taxon="999999", entity="target"
    )
    assert outside_species.iuphar_family_id is None
    assert outside_species.iuphar_type_name is None
    assert qualification.snapshot.complete is False
    assert qualification.snapshot.admission_complete is False


def test_reference_projection_rejects_other_targets_valid_pairs() -> None:
    # Synthetic relations exercise scope binding, not biological admission.
    provenance = Provenance("synthetic", "row", "hash", "test-decision")
    catalog = ReferenceCatalog(
        (),
        (
            Membership("target-a", "0104", "human", "target", None, provenance),
            Membership("target-b", "0205", "human", "target", None, provenance),
        ),
        (),
        (
            TypeAssertion(
                "target-a", "Type A", "03-02", "human", "target", None, provenance
            ),
            TypeAssertion(
                "target-b", "Type B", "04-01", "human", "target", None, provenance
            ),
        ),
        (),
        (),
        Limits(100, 10),
    )
    reference = AcceptedReference(
        "synthetic-v1",
        catalog,
        (
            FamilyDefinition("0104", "Family A", provenance),
            FamilyDefinition("0205", "Family B", provenance),
        ),
    )
    first = resolve_reference_annotations(
        ("target-a",), reference, taxon="human", entity="target"
    )
    second = resolve_reference_annotations(
        ("target-b",), reference, taxon="human", entity="target"
    )
    validate_reference_projection(first, reference)
    validate_reference_projection(second, reference)
    for cross_target in (
        replace(
            first,
            iuphar_family_name=second.iuphar_family_name,
            iuphar_family_id=second.iuphar_family_id,
        ),
        replace(
            first,
            iuphar_type_name=second.iuphar_type_name,
            iuphar_type_index=second.iuphar_type_index,
        ),
    ):
        with pytest.raises(ValueError, match="accepted reference"):
            validate_reference_projection(cross_target, reference)


@pytest.mark.parametrize("schema_cls", SCHEMAS)
def test_partial_annotation_requires_a_matched_target(schema_cls) -> None:
    frame = _frame(schema_cls)
    frame["iuphar_match_status"] = "matched"
    frame["iuphar_annotation_status"] = "partial"
    with pytest.raises(pa.errors.SchemaError):
        schema_cls.validate(frame)
    frame["iuphar_target_id"] = "synthetic-0104"
    validated = schema_cls.validate(frame)
    assert validated.loc[0, "iuphar_annotation_status"] == "partial"
    assert validated.loc[0, "iuphar_target_id"] == "synthetic-0104"


@pytest.mark.parametrize("name", TARGET_CLASSIFICATION_DETAIL_FIELDS)
def test_composite_rejects_standalone_detail_fields(name: str) -> None:
    frame = _frame(CompositeTargetGoldSchemaV120)
    frame[name] = None
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors), match=name):
        CompositeTargetGoldSchemaV120.validate(frame)


@pytest.mark.parametrize(
    "version,expected",
    [
        ("3.0.0", ()),
        ("3.1.0", TARGET_CLASSIFICATION_FIELDS),
        (
            "3.2.0",
            (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS),
        ),
        ("3.3.0", STANDALONE),
        ("3.4.0", (*STANDALONE, *TARGET_CLASSIFICATION_V34_FIELDS)),
        (
            "3.5.0",
            (
                *STANDALONE,
                *TARGET_CLASSIFICATION_V34_FIELDS,
                *TARGET_CLASSIFICATION_V35_FIELDS,
            ),
        ),
    ],
)
def test_exact_physical_version_fields(version, expected) -> None:
    assert target_classification_fields_for_version(version) == expected


@pytest.mark.parametrize("version", ["3.3", "3.3.1", "1.2.0", "", "latest"])
def test_unknown_physical_versions_are_rejected(version) -> None:
    with pytest.raises(ValueError, match="unknown target table contract"):
        target_classification_fields_for_version(version)


def test_identifier_namespace_and_version_are_not_conflated() -> None:
    # Synthetic syntactically valid identifier; no real external record is implied.
    parsed = parse_ensembl_gene("ENSG00000000001.7")
    assert (parsed.namespace, parsed.value, parsed.version) == (
        "ensembl_gene_id",
        "ENSG00000000001",
        "7",
    )
    assert not parse_approved_symbol(parsed.raw_token).valid
    assert not parse_entrez_gene(parsed.raw_token).valid
    assert not parse_ensembl_gene("ENSG00000000001.0").valid


@pytest.mark.parametrize(
    "schema", [ChEMBLTargetGoldSchemaV34, CompositeTargetGoldSchemaV140]
)
def test_versioned_subclass_dq_preserves_ownership_and_checks_record_binding(
    schema,
) -> None:
    frame = _frame(schema)
    frame["target_id"] = "CHEMBL204"
    if "target_type" in frame:
        frame["target_type"] = "SINGLE PROTEIN"
    if "taxonomy_id" in frame:
        frame["taxonomy_id"] = 9606
    frame["iuphar_family_ids"] = "[]"
    frame["iuphar_family_paths"] = "[]"
    frame["iuphar_subclasses"] = '["G protein-coupled receptors"]'
    frame["iuphar_target_id"] = "0042"
    frame["iuphar_match_status"] = "matched"
    frame["iuphar_annotation_status"] = "available"
    frame["iuphar_class"] = "Receptor"
    frame["target_working_subclass"] = "G protein-coupled receptors"
    frame["target_subclass_status"] = "official"
    frame["target_class_profile_sha256"] = "a" * 64
    evidence = {
        "source": "GtoPdb",
        "release": "test-release",
        "provider_target_id": "0042",
        "target_id": "CHEMBL204",
        "taxon": "9606",
        "entity": "SINGLE PROTEIN",
        "scope": "target",
        "component_id": None,
        "accession": None,
        "snapshot_id": "test-snapshot",
        "profile_sha256": "a" * 64,
        "rule_version": "test-v1",
        "reason": "direct_provider_subclass",
    }
    frame["target_subclass_evidence"] = serialize_json_canonical(evidence)
    validated = schema.validate(frame)
    assert validated.loc[0, "iuphar_target_id"] == "0042"
    rejects = (
        {"iuphar_subclasses": '["Local GPCR set"]'},
        {
            "target_subclass_evidence": serialize_json_canonical(
                {**evidence, "target_id": "CHEMBL111"}
            )
        },
        {"target_subclass_status": "unassigned"},
        {"target_subclass_evidence": json.dumps(evidence, indent=2)},
    )
    for changed in rejects:
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(frame.assign(**changed))
