"""V36 and Composite Gold 1.6 enforce the independent EC Enzyme decision."""

import json
from dataclasses import asdict

import pandera.pandas as pa
import pytest

from bioetl.infrastructure.adapters.iuphar.ec_source_replay import valid_bound_chembl_ec
from tests.unit.infrastructure.adapters.iuphar.test_ec_source_replay import _fixture

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV36,
    TargetSchemaV36,
)
from bioetl.domain.contracts.gold.composite_target_v160 import (
    CompositeTargetGoldSchemaV160,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    ENZYME_SUBCLASS_PROJECTION_VERSION,
    ENZYME_SUBCLASS_RULE_VERSION,
    select_effective_enzyme_subclass,
)
from iuphar_target_class.enzyme_subclasses import ENZYME_SUBCLASS_RULE, UMPS_FORM_REVIEW
from iuphar_target_class.normalization import parse_ec_numbers
from iuphar_target_class.policy import EC_SINGULAR
from tests.contract.test_target_ec_axis import EC_SCHEMAS, _synthetic_partial_ec_row

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

SCHEMAS = (TargetSchemaV36, ChEMBLTargetGoldSchemaV36, CompositeTargetGoldSchemaV160)
_SCHEMA_ERROR = (pa.errors.SchemaError, pa.errors.SchemaErrors)


def _subclass_evidence(ec, *, reason, **extra):
    return serialize_json_canonical(
        {
            "source": "BioETL reviewed EC",
            "release": "validated_sources_v1",
            "provider_target_id": None,
            **{
                key: ec[key]
                for key in ("taxon", "entity", "target_id", "component_id", "accession")
            },
            "scope": "component",
            "snapshot_id": "pinned-snapshot",
            "profile_sha256": "a" * 64,
            "rule_version": ENZYME_SUBCLASS_RULE_VERSION,
            "ec_assignment_status": ec["status"],
            "ec_sources": ec["sources"],
            "reason": reason,
            **extra,
        }
    )


def _classified(schema, group=2):
    row, ec = _synthetic_partial_ec_row(schema, group)
    label = EC_ENZYME_SUBCLASS_LABELS[group - 1]
    return row.assign(
        effective_class="Enzyme",
        effective_subclasses=serialize_json_canonical([label]),
        target_working_subclass=label,
        target_subclass_status="local",
        target_subclass_evidence=_subclass_evidence(ec, reason="confirmed_ec_group"),
        enzyme_subclass_projection_version=ENZYME_SUBCLASS_PROJECTION_VERSION,
    ), ec


def test_contract_and_classifier_use_the_same_seven_ec_labels():
    assert tuple(label for _, label in EC_SINGULAR) == EC_ENZYME_SUBCLASS_LABELS
    assert (
        ENZYME_SUBCLASS_RULE
        == ENZYME_SUBCLASS_RULE_VERSION
        == "enzyme-ec-subclasses-1.2.0"
    )
    assert ENZYME_SUBCLASS_PROJECTION_VERSION == "2.2.0"


def test_independent_selector_leaves_a_mixture_unassigned_by_default():
    assert select_effective_enzyme_subclass(
        "multiple_groups", [1, 7], verified_multifunctional=False
    ) == (None, "unassigned", "unverified_multifunctional_form")


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize(("group", "label"), EC_SINGULAR)
def test_only_the_confirmed_ec_label_roundtrips(schema, group, label):
    row, _ = _classified(schema, group)
    assert schema.validate(row).iloc[0]["effective_subclasses"] == f'["{label}"]'


@pytest.mark.parametrize("schema", SCHEMAS)
def test_abstention_differs_from_missing_or_invalid_decision(schema):
    row, ec = _classified(schema)
    computed = row.assign(
        effective_subclasses="[]",
        target_working_subclass=None,
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(
            {**ec, "status": "unassigned", "sources": []}, reason="no_bound_ec"
        ),
        ec_top_level_categories="[]",
        ec_assignment_status="unassigned",
        ec_evidence=serialize_json_canonical(
            {**ec, "status": "unassigned", "reported_groups": [], "sources": []}
        ),
    )
    assert schema.validate(computed).iloc[0]["effective_subclasses"] == "[]"
    for overrides in (
        {"enzyme_subclass_projection_version": None},
        {"enzyme_subclass_projection_version": "1.0.0"},
        {"enzyme_subclass_projection_version": "2.1.0"},
        {"effective_subclasses": None},
        {"effective_subclasses": ""},
        {"effective_subclasses": " [ ]"},
        {"effective_subclasses": '["Enzymes"]'},
        {"effective_subclasses": '["Transferase","Hydrolase"]'},
        {"target_subclass_status": None},
        {"target_subclass_evidence": None},
        {"ec_assignment_status": None},
        {
            "ec_top_level_categories": None,
            "ec_assignment_status": None,
            "ec_evidence": None,
        },
    ):
        with pytest.raises(_SCHEMA_ERROR):
            schema.validate(computed.assign(**overrides))
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(
            row.assign(
                target_subclass_evidence=_subclass_evidence(
                    {**ec, "component_id": "99"}, reason="confirmed_ec_group"
                )
            )
        )
    for wrong in ("[]", '["Hydrolase"]', '["Multifunctional"]'):
        with pytest.raises(_SCHEMA_ERROR):
            schema.validate(row.assign(effective_subclasses=wrong))


@pytest.mark.parametrize("schema", SCHEMAS)
def test_bound_ec_mixture_accepts_category_seven_without_form_review(schema):
    row, ec = _classified(schema, 1)
    raw = "1.1.1.34|7.1.1.1"
    source = {
        **ec["sources"][0],
        "raw": raw,
        "parsed": [asdict(token) for token in parse_ec_numbers(raw)],
        "groups": [1, 7],
    }
    ec = {
        **ec,
        "status": "multiple_groups",
        "reported_groups": [1, 7],
        "sources": [source],
    }
    assigned = row.assign(
        target_working_subclass="Multifunctional",
        effective_subclasses='["Multifunctional"]',
        ec_top_level_categories="[1,7]",
        ec_assignment_status="multiple_groups",
        ec_evidence=serialize_json_canonical(ec),
        target_subclass_evidence=_subclass_evidence(
            ec, reason="multiple_confirmed_ec_subclasses"
        ),
    )
    assert (
        schema.validate(assigned).iloc[0]["target_working_subclass"]
        == "Multifunctional"
    )
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(
            assigned.assign(
                target_subclass_evidence=_subclass_evidence(
                    ec, reason="multiple_confirmed_ec_subclasses", form_review={}
                )
            )
        )


def _multifunctional_row(schema):
    row, ec = _classified(schema)
    for name, value in (
        ("target_id", "CHEMBL5216"),
        ("primary_component_id", 3516.0),
        ("component_accessions", '["P11172"]'),
        ("uniprot_accession", "P11172"),
    ):
        for column in (name, f"chembl.target.{name}"):
            if column in row:
                row[column] = value
    codes = ["2.4.2.10", "4.1.1.23"]
    raw = "|".join(codes)
    source = {
        **ec["sources"][0],
        "target_id": "CHEMBL5216",
        "primary_component_id": "3516",
        "accession": "P11172",
        "raw": raw,
        "parsed": [asdict(item) for item in parse_ec_numbers(raw)],
        "groups": [2, 4],
    }
    reviewed_ec = {
        **ec,
        "target_id": "CHEMBL5216",
        "component_id": "3516",
        "accession": "P11172",
        "component_form": "Uridine 5'-monophosphate synthase",
        "component_codes": codes,
        "status": "multiple_groups",
        "reported_groups": [2, 4],
        "sources": [source],
    }
    form_review = {
        **UMPS_FORM_REVIEW,
        "source_hashes": dict.fromkeys(
            (
                "chembl-release.json",
                "chembl-target-5216.json",
                "chembl-component-3516.json",
                "P11172.ebi.json",
                "pmid-8631878.xml",
            ),
            "c" * 64,
        ),
    }
    return row.assign(
        effective_subclasses='["Multifunctional"]',
        target_working_subclass="Multifunctional",
        ec_top_level_categories="[2,4]",
        ec_assignment_status="multiple_groups",
        ec_evidence=serialize_json_canonical(reviewed_ec),
        target_subclass_evidence=_subclass_evidence(
            reviewed_ec, reason="same_protein_reviewed_form", form_review=form_review
        ),
    ), reviewed_ec


@pytest.mark.parametrize("schema", SCHEMAS)
def test_multifunctional_needs_scope_form_and_hashed_artifact_references(schema):
    row, evidence = _multifunctional_row(schema)
    assert schema.validate(row).iloc[0]["effective_subclasses"] == '["Multifunctional"]'
    missing_review = _subclass_evidence(evidence, reason="same_protein_reviewed_form")
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(row.assign(target_subclass_evidence=missing_review))
    wrong_construct = serialize_json_canonical(
        {**evidence, "component_form": "fragment"}
    )
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(row.assign(ec_evidence=wrong_construct))
    blocked = row.assign(
        effective_subclasses="[]",
        target_working_subclass=None,
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(
            evidence, reason="unverified_multifunctional_form"
        ),
    )
    assert schema.validate(blocked).iloc[0]["effective_subclasses"] == "[]"
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(
            row.assign(
                target_subclass_evidence=_subclass_evidence(
                    evidence, reason="multiple_confirmed_ec_subclasses"
                )
            )
        )


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize("raw", ["2.7.11.22|4.2.1.1", "2.4.2.-|4.1.1.23"])
def test_multifunctional_rejects_different_or_partial_reactions_from_one_source(
    schema, raw
):
    row, ec = _multifunctional_row(schema)
    source = dict(
        ec["sources"][0],
        provider="chembl",
        raw=raw,
        parsed=[asdict(item) for item in parse_ec_numbers(raw)],
    )
    ec["sources"].append(source)
    subclass = json.loads(row.iloc[0]["target_subclass_evidence"])
    subclass["ec_sources"] = ec["sources"]
    with pytest.raises(_SCHEMA_ERROR, match="Check effective_enzyme_subclasses"):
        schema.validate(
            row.assign(
                ec_evidence=serialize_json_canonical(ec),
                target_subclass_evidence=serialize_json_canonical(subclass),
            )
        )


@pytest.mark.parametrize(("old", "new"), tuple(zip(EC_SCHEMAS, SCHEMAS, strict=True)))
def test_legacy_schemas_stay_readable_and_non_enzyme_projection_stays_unchanged(
    old, new
):
    current, _ = _classified(new)
    current = current.assign(
        effective_class="Receptor",
        effective_subclasses='["G protein-coupled receptors"]',
        target_working_subclass=None,
        target_subclass_status=None,
        target_subclass_evidence=None,
    )
    assert new.validate(current).iloc[0]["effective_subclasses"] == (
        '["G protein-coupled receptors"]'
    )
    legacy = current.loc[:, list(old.to_schema().columns)]
    assert "enzyme_subclass_projection_version" not in old.validate(legacy)


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize(
    ("raw", "form_bound", "label"),
    [
        ("3.2.1.52", True, "Hydrolase"),
        ("3.1.1.1", True, "Hydrolase"),
        ("3.2.1.52", False, None),
    ],
)
def test_same_ec_top_level_keeps_reaction_and_form_separate(
    schema, raw, form_bound, label
):
    row, ec = _classified(schema, 3)
    source = dict(ec["sources"][0], raw=raw, component_bound=form_bound)
    source["parsed"] = [asdict(item) for item in parse_ec_numbers(raw)]
    ec = {**ec, "sources": [source]}
    selected = select_effective_enzyme_subclass(
        "single_group", [3], verified_multifunctional=False
    )
    assert selected[0] == "Hydrolase"
    if form_bound:
        checked = schema.validate(
            row.assign(
                ec_evidence=serialize_json_canonical(ec),
                target_subclass_evidence=_subclass_evidence(
                    ec, reason="confirmed_ec_group"
                ),
            )
        ).iloc[0]
        assert checked["effective_subclasses"] == f'["{label}"]'
        assert checked["target_working_subclass"] == label
    else:
        with pytest.raises(_SCHEMA_ERROR):
            schema.validate(
                row.assign(
                    ec_evidence=serialize_json_canonical(ec),
                    target_subclass_evidence=_subclass_evidence(
                        ec, reason="confirmed_ec_group"
                    ),
                )
            )


@pytest.mark.parametrize("schema", (*EC_SCHEMAS, *SCHEMAS))
def test_document_bound_pair_survives_serialization_and_rejects_omissions(schema):
    """An invalid token and a second valid token both remain independently visible."""
    case = ("CHEMBL204", 9606, 23, "P00742", "Synthetic EC control", "2.7.1.154", ())
    data, projection, document, ref = _fixture(
        case, codes=["2.7.1.154", "2.7.1.137", "not_an_ec_number"]
    )
    frame, _ = (
        _classified(schema)
        if schema in SCHEMAS
        else _synthetic_partial_ec_row(schema, 2)
    )
    if "component_descriptions" in frame:
        frame["component_descriptions"] = serialize_json_canonical(
            data["component_descriptions"]
        )
    ec = json.loads(projection["ec_evidence"])
    original = ec["sources"][0]
    assert [item["valid"] for item in original["parsed"]] == [True, True, False]
    for change in (
        {},
        {"source_hash": None},
        {"source_hash": "a" * 64},
        {"parsed": original["parsed"][:1] + original["parsed"][2:]},
        {"parsed": original["parsed"][:2]},
        {"raw": original["raw"][:2]},
        {"raw": original["raw"][:1] + original["raw"][2:]},
        {"preliminary_allowed": False},
    ):
        changed = {**ec, "sources": [{**original, **change}, ec["sources"][1]]}
        trial = frame.copy(deep=True).assign(
            ec_evidence=serialize_json_canonical(changed)
        )
        if schema in SCHEMAS:
            trial = trial.assign(
                target_subclass_evidence=_subclass_evidence(
                    changed, reason="confirmed_ec_group"
                )
            )
        if not change:
            schema.validate(trial)
        row = trial.to_dict("records")[0]
        assert valid_bound_chembl_ec(row, document=document, reference=ref) is (
            not change
        )
