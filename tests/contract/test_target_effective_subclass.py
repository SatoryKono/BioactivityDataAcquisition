"""Effective subclass contract for the standalone and joined target outputs."""

import csv
import json
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
import pytest
import yaml
from jsonschema import Draft202012Validator

from bioetl.application.composite.helpers.target_ec_sources import bound_ec_sources
from bioetl.application.pipelines.uniprot.extractors.extractor_helpers import (
    ExtractorHelper,
)
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV37,
    TargetSchemaV37,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_classification_values import (
    project_effective_class,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
    project_effective_subclass,
)
from bioetl.domain.normalization.target_subclass_decision import (
    NUCLEAR_RECEPTOR_MEMBERSHIP,
    normalize_subclass_value,
    valid_subclass_decision,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    ENZYME_REVIEWS,
    ION_CHANNEL_REVIEWS,
    TRANSPORTER_REVIEWS,
    TRANSPORTER_ROLE_REVIEWS,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.storage.target_classification_guard import (
    classification_profile_name,
)
from tests.contract.test_target_ec_axis import _synthetic_partial_ec_row
from tests.contract.test_target_effective_enzyme_subclass import _subclass_evidence

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

SCHEMAS = (TargetSchemaV37, ChEMBLTargetGoldSchemaV37, CompositeTargetGoldSchemaV170)


def test_reviewed_reaction_levels_keep_complete_and_partial_ec_codes():
    assert ENZYME_REVIEWS["CHEMBL2392"].codes == (
        "2.7.7.7",
        "4.2.99.-",
        "4.2.99.18",
    )


def test_production_configs_select_the_complete_pair():
    configs = Path(__file__).resolve().parents[2] / "configs"
    standalone = yaml.safe_load(
        (configs / "entities/chembl/target.yaml").read_text(encoding="utf-8")
    )
    assert standalone["pipeline"]["target_classification"]["table_contract"] == "3.7.0"
    assert (
        load_composite_config("target", configs_root=configs).gold_contract_version
        == "1.7.0"
    )


def test_effective_subclass_marker_identifies_the_complete_storage_profile():
    prior = frozenset(target_classification_fields_for_version("3.6.0"))
    complete = frozenset(target_classification_fields_for_version("3.7.0"))
    assert classification_profile_name(prior) == "V36"
    assert classification_profile_name(complete) == "V37"
    with pytest.raises(ValueError, match="incomplete"):
        classification_profile_name(prior | complete)


def test_protein_name_ec_keeps_alternative_annotations():
    names = {
        "recommendedName": {"ecNumbers": [{"value": "3.2.1.45"}]},
        "alternativeNames": [
            {"ecNumbers": [{"value": "2.4.1.-"}, {"value": "3.2.1.45"}]}
        ],
    }
    assert (
        ExtractorHelper.extract_protein_description_ec_numbers(names)
        == '["2.4.1.-","3.2.1.45"]'
    )


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize(
    ("parent", "working", "reason", "label"),
    [
        ("Enzyme", "Transferase", "confirmed_ec_group", "Transferase"),
        ("Transporter", "SLC", "reviewed_transporter_branch", "SLC"),
        ("Transporter", None, "source_unavailable", "Unresolved transporter subclass"),
    ],
)
def test_effective_subclass_is_one_versioned_label(
    schema, parent, working, reason, label
):
    row, ec = _synthetic_partial_ec_row(schema, 2)
    legacy = row.assign(
        effective_class=parent,
        target_working_subclass=working,
        target_subclass_status="local" if working else "unassigned",
        target_subclass_evidence=_subclass_evidence(ec, reason=reason),
    )
    complete = legacy.assign(**project_effective_subclass(legacy.iloc[0].to_dict()))
    assert json.loads(schema.validate(complete).iloc[0]["effective_subclasses"]) == [
        label
    ]
    for malformed in (None, "[]", '["Enzymes"]', '["Transporters"]'):
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(complete.assign(effective_subclasses=malformed))


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize(
    ("group", "label"),
    [
        (1, "Oxidoreductase"),
        (2, "Transferase"),
        (3, "Hydrolase"),
        (4, "Lyase"),
        (5, "Isomerase"),
        (6, "Ligase"),
        (7, "Translocase"),
    ],
)
def test_legacy_enzyme_labels_use_the_canonical_parent_and_bound_ec(
    schema, group, label
):
    row, ec = _synthetic_partial_ec_row(schema, group)
    legacy = row.assign(
        effective_class=f"Enzyme.{label}",
        effective_source="ec_rule",
        effective_subclasses="[]",
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(ec, reason="source_unavailable"),
        effective_subclass_projection_version=EFFECTIVE_SUBCLASS_VERSION,
    )
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(legacy)
    canonical = legacy.assign(**project_effective_class(legacy.iloc[0].to_dict()))
    canonical = canonical.assign(
        **project_effective_subclass(canonical.iloc[0].to_dict())
    )
    projection = schema.validate(canonical).iloc[0]
    assert projection["effective_class"] == "Enzyme"
    assert json.loads(projection["effective_subclasses"]) == [label]
    assert projection["effective_source"] == "ec_rule"


def test_legacy_label_without_bound_ec_stays_unresolved():
    row = {
        "effective_class": "Enzyme.Isomerase",
        "ec_assignment_status": "unassigned",
        "ec_top_level_categories": "[]",
        "ec_evidence": "{}",
        "target_subclass_evidence": "{}",
    }
    row.update(project_effective_class(row))
    projection = project_effective_subclass(row)
    assert row["effective_class"] == "Enzyme"
    assert projection["effective_subclasses"] == '["Unresolved enzyme subclass"]'


@pytest.mark.parametrize("schema", SCHEMAS)
def test_nuclear_receptor_requires_official_membership(schema):
    frame, ec = _synthetic_partial_ec_row(schema, 2)
    legacy = frame.assign(
        effective_class="Receptor.Nuclear receptor",
        effective_source="keyword_rule",
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(ec, reason="source_unavailable"),
        effective_subclasses="[]",
        effective_subclass_projection_version=EFFECTIVE_SUBCLASS_VERSION,
    )
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(legacy)
    unconfirmed = legacy.assign(**project_effective_class(legacy.iloc[0].to_dict()))
    observed = schema.validate(unconfirmed).iloc[0]
    assert pd.isna(observed["effective_class"])
    assert observed["effective_source"] == "none"
    assert observed["decision_status"] == "requires_review"
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(unconfirmed.assign(effective_subclasses='["Nuclear receptor"]'))
    confirmed = legacy.assign(
        **NUCLEAR_RECEPTOR_MEMBERSHIP,
        iuphar_target_id="27",
        effective_source="iuphar_normalized",
        iuphar_subclasses='["Nuclear hormone receptors"]',
        target_subclass_evidence=_subclass_evidence(
            ec,
            reason="direct_provider_family_type",
            source="GtoPdb",
            release="2026.3.1",
            scope="target",
            provider_target_id="27",
        ),
    )
    confirmed = confirmed.assign(**project_effective_class(confirmed.iloc[0].to_dict()))
    confirmed = confirmed.assign(
        **project_effective_subclass(confirmed.iloc[0].to_dict())
    )
    observed = schema.validate(confirmed).iloc[0]
    assert observed["effective_class"] == "Receptor"
    assert observed["effective_subclasses"] == '["Nuclear receptor"]'


@pytest.mark.parametrize(
    "contract", ["chembl_target_v3.7.json", "composite_target_v1.7.json"]
)
def test_exported_contract_rejects_unconfirmed_nuclear_receptor_in_any_position(
    contract,
):
    root = Path(__file__).resolve().parents[2]
    published = json.loads(
        (root / "docs/04-reference/contracts/gold" / contract).read_text(
            encoding="utf-8"
        )
    )
    marker = "effective_subclass_projection_version"
    assert marker in published["required"]
    marker_validator = Draft202012Validator(
        {"properties": {marker: published["properties"][marker]}, "required": [marker]}
    )
    assert marker_validator.is_valid({marker: "1.1.0"})
    for row in ({}, {marker: None}, {marker: "1.0.0"}):
        assert not marker_validator.is_valid(row)

    validator = Draft202012Validator({"allOf": published["allOf"]})
    confirmed = {
        "effective_class": "Receptor",
        "target_subclass_evidence": "{}",
        **NUCLEAR_RECEPTOR_MEMBERSHIP,
    }
    unconfirmed = {**confirmed, "iuphar_match_status": "not_found"}
    assert validator.is_valid(
        {**confirmed, "effective_subclasses": '["Nuclear receptor"]'}
    )
    for value in (
        '["Nuclear receptor"]',
        '["Nuclear receptor","Other"]',
        '[ "Other", "Nuclear receptor" ]',
    ):
        assert not validator.is_valid({**unconfirmed, "effective_subclasses": value})
    for value in (None, "[]", '["Other Nuclear receptor"]'):
        assert validator.is_valid({**unconfirmed, "effective_subclasses": value})


@pytest.mark.parametrize(
    ("group", "family_ids", "expected"),
    [
        ("ABC", ["152", "unmapped"], "ABCB"),
        ("SLC", ["181", "153"], "SLC9"),
        ("SLC", ["176", "177"], "SLC6"),
        ("ABC", ["152", "153"], None),
        ("SLC", ["unmapped"], None),
        ("SLC", None, None),
    ],
)
def test_transporter_subgroups_only_consider_mapped_families_of_the_confirmed_group(
    group: str, family_ids: list[str] | None, expected: str | None
) -> None:
    row = {
        "effective_class": "Transporter",
        "target_working_subclass": group,
        "target_subclass_status": "local",
        "target_subclass_evidence": serialize_json_canonical(
            {"reason": "reviewed_transporter_branch"}
        ),
        "iuphar_family_paths": (
            float("nan")
            if family_ids is None
            else serialize_json_canonical(
                [{"family_id": family_id} for family_id in family_ids]
            )
        ),
    }
    actual = project_effective_subclass(row)
    subclasses = actual["effective_subclasses"]
    assert subclasses and json.loads(subclasses) == [group]
    assert actual["target_subgroup"] == expected


@pytest.mark.parametrize("prefix", ["", "chembl.target."])
def test_reviewed_role_requires_exact_component_and_absence_of_ec(prefix):
    reviewed = {
        "target_id": "CHEMBL4928",
        "taxon": "9606",
        "component_id": "3241",
        "accession": "P10644",
        "entity": "SINGLE PROTEIN",
        "status": "unassigned",
        "sources": [],
    }
    row = {
        "effective_class": "Enzyme",
        f"{prefix}component_accessions": '["P10644"]',
        f"{prefix}primary_component_id": 3241.0,
        "ec_evidence": "{}",
        "ec_top_level_categories": "[]",
        "ec_assignment_status": "unassigned",
    }
    for component_id, expected in (
        ("3241", "Regulatory enzyme subunit"),
        ("999", "Unresolved enzyme subclass"),
    ):
        evidence = _subclass_evidence(
            {**reviewed, "component_id": component_id}, reason="no_bound_ec"
        )
        projected = project_effective_subclass(
            {**row, "target_subclass_evidence": evidence}
        )
        assert projected["effective_subclasses"] == serialize_json_canonical([expected])


@pytest.mark.parametrize(
    ("status", "sources", "expected"),
    (
        ("multiple_groups", [{"groups": [2, 4]}], "Multifunctional"),
        ("conflicting_sources", [{"groups": [2, 4]}], "Multifunctional"),
        ("multiple_groups", [{"groups": [7]}], "Unresolved enzyme subclass"),
        ("multiple_groups", {"groups": [2, 4]}, "Unresolved enzyme subclass"),
    ),
)
def test_reviewed_reactions_require_consistent_reported_groups(
    status, sources, expected
):
    review = ENZYME_REVIEWS["CHEMBL2392"]
    ec = {
        "target_id": "CHEMBL2392",
        "taxon": review.taxon,
        "component_id": review.component_id,
        "accession": review.accession,
        "entity": "SINGLE PROTEIN",
        "component_form": review.form,
        "component_codes": list(review.codes),
        "status": status,
        "sources": sources,
    }
    row = {
        "effective_class": "Enzyme",
        "component_accessions": serialize_json_canonical([review.accession]),
        "primary_component_id": int(review.component_id),
        "ec_evidence": serialize_json_canonical(ec),
        "ec_top_level_categories": "[2,4]",
        "ec_assignment_status": status,
        "target_subclass_evidence": _subclass_evidence(ec, reason="source_unavailable"),
    }
    projected = project_effective_subclass(row)
    assert json.loads(projected["effective_subclasses"]) == [expected]


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("target_working_subclass", 42),
        ("target_working_subclass", " padded label "),
        ("target_subclass_evidence", "{}"),
        ("target_subclass_evidence", "[]"),
    ),
)
def test_subclass_value_rejects_noncanonical_storage(field, value):
    with pytest.raises(ValueError):
        normalize_subclass_value(field, value)


def test_nullable_subclass_value_stays_null():
    assert normalize_subclass_value("target_working_subclass", None) is None
    assert normalize_subclass_value("target_subgroup", float("nan")) is None


@pytest.mark.parametrize("reason", ["not_found", "source_unavailable"])
def test_reviewed_transporter_fallback_uses_actual_provider_status(reason):
    row = {
        "effective_class": "Transporter",
        "component_accessions": '["Q27963"]',
        "primary_component_id": 2590,
        "target_subclass_evidence": _subclass_evidence(
            {
                "target_id": "CHEMBL4271",
                "taxon": "9913",
                "component_id": "2590",
                "accession": "Q27963",
                "entity": "SINGLE PROTEIN",
                "status": "unassigned",
                "sources": [],
            },
            reason=reason,
        ),
    }
    assert project_effective_subclass(row)["effective_subclasses"] == '["SLC"]'


def test_gold_rejects_reviewed_role_when_stored_component_disagrees():
    schema = ChEMBLTargetGoldSchemaV37
    frame, ec = _synthetic_partial_ec_row(schema, 2)
    ec.update(
        target_id="CHEMBL4928",
        component_id="3241",
        accession="P10644",
        status="unassigned",
        sources=[],
        reported_groups=[],
    )
    row = frame.assign(
        target_id="CHEMBL4928",
        effective_class="Enzyme",
        primary_component_id=3241.0,
        component_accessions='["P10644"]',
        target_working_subclass=None,
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(ec, reason="no_bound_ec"),
        ec_assignment_status="unassigned",
        ec_top_level_categories="[]",
        ec_evidence=serialize_json_canonical(ec),
    )
    sealed = row.assign(**project_effective_subclass(row.iloc[0].to_dict()))
    assert schema.validate(sealed).iloc[0]["effective_subclasses"] == (
        '["Regulatory enzyme subunit"]'
    )
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(sealed.assign(component_accessions='["P00742"]'))
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(
            sealed.assign(
                primary_component_id=999.0,
                ec_evidence=serialize_json_canonical({**ec, "component_id": "999"}),
            )
        )

    projected = sealed.drop(columns=["primary_component_id", "component_accessions"])
    record = projected.iloc[0].to_dict()
    observation = {
        "provider": "chembl",
        "groups": [],
        "component_bound": True,
        "target_id": "CHEMBL4928",
        "taxonomy_id": "9606",
        "primary_component_id": "3241",
        "accession": "P10644",
    }
    bound = {**ec, "sources": [observation]}
    valid = {**record, "ec_evidence": serialize_json_canonical(bound)}
    assert valid_projected_effective_subclasses(valid)
    assert not valid_projected_effective_subclasses(record)
    assert not valid_projected_effective_subclasses({**valid, "ec_evidence": None})
    assert not valid_projected_effective_subclasses(
        {**valid, "uniprot_accession": "P00742"}
    )

    wrong_component = {**observation, "primary_component_id": "999"}
    for source in (
        {**observation, "component_bound": False},
        wrong_component,
    ):
        invalid = {**bound, "sources": [source]}
        assert not valid_projected_effective_subclasses(
            {**record, "ec_evidence": serialize_json_canonical(invalid)}
        )


@pytest.mark.parametrize("ec_taxon", ["9606", "10116"])
def test_composite_gold_closes_review_scope_when_taxonomy_is_missing(ec_taxon):
    schema = CompositeTargetGoldSchemaV170
    frame, ec = _synthetic_partial_ec_row(schema, 2)
    observation = {
        "provider": "chembl",
        "groups": [],
        "component_bound": True,
        "target_id": "CHEMBL4928",
        "taxonomy_id": ec_taxon,
        "primary_component_id": "3241",
        "accession": "P10644",
    }
    ec.update(
        target_id="CHEMBL4928",
        component_id="3241",
        accession="P10644",
        taxon=ec_taxon,
        status="unassigned",
        sources=[observation],
        reported_groups=[],
    )
    row = frame.assign(
        taxonomy_id=float("nan"),
        target_id="CHEMBL4928",
        uniprot_accession="P10644",
        effective_class="Enzyme",
        target_working_subclass=None,
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(
            {**ec, "taxon": "9606"}, reason="no_bound_ec"
        ),
        ec_assignment_status="unassigned",
        ec_top_level_categories="[]",
        ec_evidence=serialize_json_canonical(ec),
    )
    projection = project_effective_subclass(
        {
            **row.iloc[0].to_dict(),
            "primary_component_id": 3241.0,
            "component_accessions": ["P10644"],
        }
    )
    candidate = row.assign(**projection)
    scoped = {
        **candidate.iloc[0].to_dict(),
        "taxonomy_id": "nan",
        "chembl.target.taxonomy_id": ec_taxon,
    }
    assert valid_subclass_decision(scoped) is (ec_taxon == "9606")
    if ec_taxon == "9606":
        assert schema.validate(candidate).iloc[0]["effective_subclasses"] == (
            '["Regulatory enzyme subunit"]'
        )
    else:
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(candidate)


def test_joined_ec_from_names_and_reactions_keep_provider_scope():
    row = {
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "primary_component_id": 135,
        "uniprot.protein.accession": "P24557",
        "uniprot.idmapping.uniprot_accession": "P24557",
        "uniprot.protein.taxonomy_id": 9606,
        "uniprot.protein.protein_ec_numbers": '["5.3.99.5"]',
        "uniprot.protein.reaction_ec_numbers": '["5.3.99.5","4.2.1.152"]',
    }
    source = bound_ec_sources(row, {}, "CHEMBL1835", "P24557", include_reactions=True)[
        "uniprot"
    ]
    assert source["bound"] is True
    assert source["raw"] == '["4.2.1.152","5.3.99.5"]'
    assert (
        source["column"]
        == "uniprot.protein.protein_ec_numbers|uniprot.protein.reaction_ec_numbers"
    )
    assert (
        bound_ec_sources(row, {}, "CHEMBL1835", "P24557")["uniprot"]["raw"]
        == '["5.3.99.5"]'
    )


def test_v37_review_provenance_covers_exact_review_scopes():
    path = (
        Path(__file__).resolve().parents[2]
        / "configs/reference/iuphar/v37-subclass-review-provenance.json"
    )
    provenance = json.loads(path.read_bytes())
    assert provenance["target_table_contract"] == "3.7.0"
    assert (
        provenance["effective_subclass_projection_version"]
        == EFFECTIVE_SUBCLASS_VERSION
    )

    expected = {
        target_id: (kind, review)
        for kind, catalog in (
            ("enzyme", ENZYME_REVIEWS),
            ("transporter_family", TRANSPORTER_REVIEWS),
            ("transporter_role", TRANSPORTER_ROLE_REVIEWS),
            ("ion_channel_family", ION_CHANNEL_REVIEWS),
        )
        for target_id, review in catalog.items()
    }
    rows = provenance["reviews"]
    assert len(rows) == len(expected) == 47
    assert {row["target_id"] for row in rows} == expected.keys()
    for row in rows:
        kind, review = expected[row["target_id"]]
        assert row["review_kind"] == kind
        assert (row["accession"], row["component_id"], row["taxon"]) == (
            review.accession,
            review.component_id,
            review.taxon,
        )
        assert (row["subclass"], row["subgroup"], row["form"]) == (
            review.label,
            review.subgroup,
            review.form,
        )
        assert tuple(row["ec_codes"]) == review.codes
        sources = row["sources"]
        assert tuple(source["reference"] for source in sources) == review.references
        assert all(source["url"].startswith("https://") for source in sources)
        assert all(source["status"] in {"VERIFIED", "UNVERIFIED"} for source in sources)
        assert row["observed_support"].strip()
        if any(source["status"] == "UNVERIFIED" for source in sources):
            assert row["status"] == "UNVERIFIED"
        if row["status"] == "UNVERIFIED":
            assert isinstance(row["acceptance_limitation"], str)
            assert row["acceptance_limitation"].strip()
        else:
            assert row["status"] == "VERIFIED"
            assert row["acceptance_limitation"] is None

    assert provenance["acceptance_policy"]["owner_decision_issue"] == 14010
    assert "UNVERIFIED" in provenance["acceptance_policy"]["unverified_handling"]


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize(
    ("marker_value", "should_pass"),
    [
        (EFFECTIVE_SUBCLASS_VERSION, True),  # 1.1.0 — current V37 marker
        (None, False),
        ("1.0.0", False),  # legacy marker rejected
        ("", False),
        ("2.0.0", False),
    ],
)
def test_effective_subclass_marker_const_enforced(schema, marker_value, should_pass):
    """14013: null/missing/wrong marker must fail before write, 1.1.0 must pass."""
    row, ec = _synthetic_partial_ec_row(schema, 2)
    base = row.assign(
        effective_class="Enzyme",
        target_working_subclass="Transferase",
        target_subclass_status="local",
        target_subclass_evidence=_subclass_evidence(ec, reason="confirmed_ec_group"),
    )
    projected = base.assign(**project_effective_subclass(base.iloc[0].to_dict()))
    # valid row with correct marker
    schema.validate(projected)
    # mutate marker
    if marker_value is None:
        mutated = projected.drop(columns=["effective_subclass_projection_version"])
        # pandera requires the column, missing should raise
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors, KeyError)):
            schema.validate(mutated)
    else:
        mutated = projected.assign(effective_subclass_projection_version=marker_value)
        if should_pass:
            schema.validate(mutated)
        else:
            with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
                schema.validate(mutated)


def test_effective_subclass_marker_rejects_null_before_write():
    """14013: direct null marker on writer path must be rejected."""
    for schema in SCHEMAS:
        row, ec = _synthetic_partial_ec_row(schema, 1)
        base = row.assign(
            effective_class="Transporter",
            target_working_subclass="SLC",
            target_subclass_status="local",
            target_subclass_evidence=_subclass_evidence(
                ec, reason="reviewed_transporter_branch"
            ),
        )
        projected = base.assign(**project_effective_subclass(base.iloc[0].to_dict()))
        null_marker = projected.assign(effective_subclass_projection_version=None)
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(null_marker)


def test_published_v31_hash_matches_runtime_resolver():
    """14013: published V31 7375... matches resolver (CHEMBL_TARGET_PROFILE); V31 extended profile differs (ADR-036)."""
    import json as _json

    from bioetl.domain.normalization.profiles.chembl_target_classification import (
        target_v31_normalization_profile,
    )

    v31_hash = target_v31_normalization_profile().identity.profile_hash
    published = _json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "docs/04-reference/contracts/gold/chembl_target_v3.1.json"
        ).read_text(encoding="utf-8")
    )
    published_hash = published["normalization_profile"]["hash"]
    # Published V31 JSON is generated via resolve_normalization_profile_identity("chembl","target")
    # which currently selects CHEMBL_TARGET_PROFILE (7375...), not the extended V31 profile.
    # The extended V31 profile hash ab49877e... is intentionally different — ADR-036 requires
    # explicit owner decision before changing published artifact or resolver selection.
    assert (
        published_hash
        == "7375d30c12f21a666d18023ef52d071e0971ae60b9cc66efc0197fa40ba273f6"
    )
    assert (
        v31_hash == "ab49877e4cfe998594b3dd11859baa88fa5daae379aa278000b2628f5f08294b"
    )
    assert published_hash != v31_hash
    from bioetl.domain.normalization.profiles.registry import (
        resolve_normalization_profile_identity,
    )

    resolved = resolve_normalization_profile_identity("chembl", "target")
    assert resolved is not None
    assert resolved.profile_hash == published_hash


@pytest.mark.parametrize(
    "contract", ["chembl_target_v3.7.json", "composite_target_v1.7.json"]
)
def test_published_json_const_matches_generator(contract):
    """14013: published JSON const 1.1.0 must match generator's EFFECTIVE_SUBCLASS_VERSION."""
    import json as _json

    published = _json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "docs/04-reference/contracts/gold"
            / contract
        ).read_text(encoding="utf-8")
    )
    assert (
        published["properties"]["effective_subclass_projection_version"]["const"]
        == EFFECTIVE_SUBCLASS_VERSION
    )
    assert (
        published["properties"]["effective_subclass_projection_version"]["const"]
        == "1.1.0"
    )
    assert "effective_subclass_projection_version" in published["required"]
    # schema hash must be distinct from legacy 1.0.0 — x-bioetl-schema-sha256 covers const change
    assert published["x-bioetl-schema-sha256"] not in (None, "")


def _rf107_evidence(target_id: str, accession: str, component_id: str, taxon: str):
    return _subclass_evidence(
        {
            "target_id": target_id,
            "taxon": taxon,
            "component_id": component_id,
            "accession": accession,
            "entity": "SINGLE PROTEIN",
            "status": "unassigned",
            "sources": [],
        },
        reason="source_unavailable",
    )


@pytest.mark.parametrize(
    ("target_id", "accession", "component_id", "taxon", "label"),
    [
        ("CHEMBL6184", "Q63380", "4763", "10116", "SLC"),
        ("CHEMBL6197", "Q7JHP9", "4776", "9544", "SLC"),
        ("CHEMBL2683", "Q9I8D0", "1019", "9031", "V-type ATPases"),
        (
            "CHEMBL4169",
            "P07293",
            "5025",
            "9986",
            "Voltage-gated ion channels",
        ),
        (
            "CHEMBL2366456",
            "O35505",
            "8011",
            "10141",
            "Voltage-gated ion channels",
        ),
    ],
)
def test_rf107_reviewed_family_accepts_exact_component_without_subgroup(
    target_id, accession, component_id, taxon, label
):
    parent = "Ion Channel" if label == "Voltage-gated ion channels" else "Transporter"
    row = {
        "target_id": target_id,
        "effective_class": parent,
        "component_accessions": serialize_json_canonical([accession]),
        "primary_component_id": int(component_id),
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _rf107_evidence(
            target_id, accession, component_id, taxon
        ),
    }
    projected = project_effective_subclass(row)
    assert projected["effective_subclasses"] == serialize_json_canonical([label])
    assert "target_subgroup" not in projected
    evidence = json.loads(projected["target_subclass_evidence"])["effective_subclass"]
    assert evidence["subgroup"] is None
    assert evidence["reason"] == "reviewed_component_family"
    if parent == "Ion Channel":
        assert evidence["component_role"] == "pore-forming alpha subunit"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("taxon", "9606"),
        ("accession", "P12345"),
        ("component_id", "9999"),
    ],
)
def test_rf107_transporter_name_only_does_not_transfer_slc(field, value):
    """CHEMBL6184 preferred name is Transporter; identity must still match."""
    base = {
        "target_id": "CHEMBL6184",
        "taxon": "10116",
        "component_id": "4763",
        "accession": "Q63380",
        "entity": "SINGLE PROTEIN",
        "status": "unassigned",
        "sources": [],
    }
    mutated = {**base, field: value}
    row = {
        "target_id": "CHEMBL6184",
        "effective_class": "Transporter",
        "component_accessions": serialize_json_canonical([mutated["accession"]]),
        "primary_component_id": int(mutated["component_id"]),
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _subclass_evidence(
            mutated, reason="source_unavailable"
        ),
    }
    projected = project_effective_subclass(row)
    assert projected["effective_subclasses"] == ('["Unresolved transporter subclass"]')


@pytest.mark.parametrize(
    ("accession", "component_id"),
    [
        ("P60468", "24032"),  # SEC61B auxiliary control
        ("P60059", "24101"),  # SEC61G auxiliary control
    ],
)
def test_rf107_auxiliary_transporter_subunit_does_not_inherit_slc(
    accession, component_id
):
    row = {
        "target_id": "CHEMBL6184",
        "effective_class": "Transporter",
        "component_accessions": serialize_json_canonical([accession]),
        "primary_component_id": int(component_id),
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _rf107_evidence(
            "CHEMBL6184", accession, component_id, "10116"
        ),
    }
    projected = project_effective_subclass(row)
    assert projected["effective_subclasses"] == ('["Unresolved transporter subclass"]')


def test_rf107_auxiliary_channel_subunit_does_not_inherit_voltage_gated():
    # KCNE1 auxiliary subunit must not receive the pore-forming VGIC label.
    row = {
        "target_id": "CHEMBL4169",
        "effective_class": "Ion Channel",
        "component_accessions": '["Q28705"]',
        "primary_component_id": 9999,
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _rf107_evidence(
            "CHEMBL4169", "Q28705", "9999", "9986"
        ),
    }
    projected = project_effective_subclass(row)
    assert projected["effective_subclasses"] == ('["Unresolved ion channel subclass"]')


def test_rf107_label_swap_without_matching_review_is_rejected_on_readback():
    from bioetl.domain.normalization.target_effective_subclass import (
        valid_effective_subclasses,
    )

    row = {
        "target_id": "CHEMBL4169",
        "effective_class": "Ion Channel",
        "component_accessions": '["P07293"]',
        "primary_component_id": 5025,
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": _rf107_evidence(
            "CHEMBL4169", "P07293", "5025", "9986"
        ),
    }
    sealed = {**row, **project_effective_subclass(row)}
    assert valid_effective_subclasses(sealed)
    swapped = {
        **sealed,
        "effective_subclasses": '["Ligand-gated ion channels"]',
    }
    assert not valid_effective_subclasses(swapped)


def test_rf107_registry_covers_twenty_five_unique_decisions():
    path = (
        Path(__file__).resolve().parents[2]
        / "configs/reference/iuphar/rf107-transporter-ion-channel-decisions.csv"
    )
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert len(rows) == 25
    assert len({row["target_id"] for row in rows}) == 25
    assert sum(1 for row in rows if row["label"] == "SLC") == 20
    assert sum(1 for row in rows if row["label"] == "V-type ATPases") == 1
    assert sum(1 for row in rows if row["label"] == "Voltage-gated ion channels") == 4
    assert all(row["subgroup"] == "" for row in rows)
    assert all(row["verdict"] == "ACCEPT_LOCAL" for row in rows)
    assert set(TRANSPORTER_REVIEWS) >= {
        row["target_id"] for row in rows if row["parent"] == "Transporter"
    }
    assert set(ION_CHANNEL_REVIEWS) == {
        row["target_id"] for row in rows if row["parent"] == "Ion Channel"
    }


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize(
    "parent", ["Receptor", "Ion Channel", "Other Protein Target", None]
)
def test_unprojected_parent_cannot_receive_a_local_label(schema, parent):
    frame, ec = _synthetic_partial_ec_row(schema, 2)
    original = frame.assign(
        effective_class=parent,
        effective_subclasses="[]",
        target_subclass_status="unassigned",
        target_subclass_evidence=_subclass_evidence(ec, reason="not_found"),
        effective_subclass_projection_version=EFFECTIVE_SUBCLASS_VERSION,
    )
    schema.validate(original)
    for artificial in (
        ["Hydrolase"],
        ["unknown"],
        ["G protein-coupled receptors", "Hydrolase"],
        ["Nuclear receptor"],
        ["Voltage-gated ion channels"],
    ):
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(
                original.assign(
                    effective_subclasses=serialize_json_canonical(artificial)
                )
            )


def test_unprojected_official_membership_keeps_every_label():
    frame, ec = _synthetic_partial_ec_row(TargetSchemaV37, 2)
    labels = ["G protein-coupled receptors", "Catalytic receptors"]
    encoded = serialize_json_canonical(labels)
    data = frame.iloc[0].to_dict()
    data.update(
        effective_class="Receptor",
        effective_subclasses=encoded,
        effective_source="iuphar_normalized",
        iuphar_class="Receptor",
        iuphar_match_status="matched",
        iuphar_target_id="123",
        iuphar_subclasses=encoded,
        target_working_subclass=labels[0],
        target_subclass_status="official",
        target_subclass_evidence=_subclass_evidence(
            ec,
            reason="matched",
            source="GtoPdb",
            provider_target_id="123",
        ),
        effective_subclass_projection_version=EFFECTIVE_SUBCLASS_VERSION,
    )
    assert valid_projected_effective_subclasses(data)
    for values in (
        [],
        labels[:1],
        labels[1:],
        list(reversed(labels)),
        [*labels, "Hydrolase"],
        [*labels, labels[1]],
    ):
        assert not valid_projected_effective_subclasses(
            {**data, "effective_subclasses": serialize_json_canonical(values)}
        )
    assert not valid_projected_effective_subclasses(
        {**data, "effective_class": "Ion Channel"}
    )


@pytest.mark.parametrize("parent", [None, float("nan"), "", "   "])
def test_missing_effective_parent_cannot_support_subclasses(parent):
    from bioetl.domain.normalization.target_effective_subclass import (
        valid_effective_subclasses,
    )

    row = {
        "effective_class": parent,
        "effective_source": "none",
        "effective_subclasses": "[]",
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_VERSION,
    }
    for check in (valid_effective_subclasses, valid_projected_effective_subclasses):
        assert check(row)
        assert check({**row, "effective_subclasses": None})
        for labels in ('["Hydrolase"]', '["unknown"]', '["GPCR","Hydrolase"]'):
            assert not check({**row, "effective_subclasses": labels})
