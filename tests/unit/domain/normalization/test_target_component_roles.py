"""Controls for TC-RF-215 component and complex biological roles."""

from __future__ import annotations

import pytest

from bioetl.domain.normalization.target_component_roles import (
    ROLE_BOUNDARIES,
    ROLE_IDS,
    ROLE_VOCABULARY_VERSION,
    assertion_key,
    bind_complex_subject,
    bind_component_subjects,
    collect_role_links_before_fold,
    complex_subject_key,
    component_subject_key,
    fold_role_assertions,
    project_role_assertions,
    restore_role_triples,
    serialize_role_projection,
)

pytestmark = pytest.mark.unit
_VERSION = ROLE_VOCABULARY_VERSION


def _component(
    component_id: int,
    accession: str,
    form: str,
    *,
    taxon: int = 9606,
) -> dict[str, object]:
    return {
        "component_id": component_id,
        "accession": accession,
        "tax_id": taxon,
        "component_description": form,
        "relationship": "PROTEIN SUBUNIT",
        "component_type": "PROTEIN",
    }


def _complex_row(
    components: list[dict[str, object]],
    *,
    target_id: str = "CHEMBL_COMPLEX",
) -> dict[str, object]:
    return {
        "target_id": target_id,
        "target_type": "PROTEIN COMPLEX",
        "taxonomy_id": 9606,
        "complex_id": target_id,
        "target_components": components,
    }


def _review(
    component_id: int,
    accession: str,
    form: str,
    role_id: str,
    reference: str,
    *,
    taxon: str = "9606",
) -> dict[str, object]:
    return {
        "subject_type": "component",
        "component_id": str(component_id),
        "accession": accession,
        "taxon": taxon,
        "form": form,
        "role_id": role_id,
        "references": [reference],
        "version": _VERSION,
    }


def test_vocabulary_covers_required_roles_and_close_boundaries() -> None:
    assert ROLE_IDS == (
        "catalytic_subunit",
        "regulatory_subunit",
        "pore_forming_subunit",
        "auxiliary_subunit",
        "ligand_binding_subunit",
        "adapter",
        "scaffold",
        "unknown",
    )
    assert set(ROLE_BOUNDARIES) == set(ROLE_IDS)
    assert "catalysis" in ROLE_BOUNDARIES["ligand_binding_subunit"]
    assert "pore" in ROLE_BOUNDARIES["auxiliary_subunit"]
    assert "adapter" in ROLE_BOUNDARIES["scaffold"]


def test_subject_and_assertion_keys_keep_form_taxon_and_version() -> None:
    key = component_subject_key(
        target_id="CHEMBL1",
        component_id="10",
        accession="P12345",
        taxon="9606",
        form="Kinase catalytic subunit",
        version=_VERSION,
    )
    assert key == (
        "component|CHEMBL1|10|P12345|9606|Kinase catalytic subunit|" + _VERSION
    )
    assert (
        complex_subject_key(target_id="CHEMBL1", complex_id="CHEMBL1", version=_VERSION)
        == f"complex|CHEMBL1|CHEMBL1|{_VERSION}"
    )
    row = _complex_row(
        [_component(10, "P12345", "Kinase catalytic subunit")],
        target_id="CHEMBL1",
    )
    subject = bind_component_subjects(row, version=_VERSION)[0]
    assert assertion_key(subject, "catalytic_subunit").endswith("|catalytic_subunit")
    assert bind_complex_subject(row, version=_VERSION) is not None
    unknown = dict(row)
    unknown["target_type"] = "SINGLE PROTEIN"
    assert bind_complex_subject(unknown, version=_VERSION) is None


def test_permutation_and_repeat_keep_canonical_assertion_set() -> None:
    components = [
        _component(1, "P1", "SEC61A"),
        _component(2, "P2", "SEC61B"),
        _component(3, "P3", "SEC61G"),
    ]
    reviews = [
        _review(1, "P1", "SEC61A", "pore_forming_subunit", "PMID:SEC61A"),
        _review(2, "P2", "SEC61B", "auxiliary_subunit", "PMID:SEC61B"),
        _review(3, "P3", "SEC61G", "auxiliary_subunit", "PMID:SEC61G"),
    ]
    first = project_role_assertions(_complex_row(components), reviews, version=_VERSION)
    second = project_role_assertions(
        _complex_row(list(reversed(components))),
        list(reversed(reviews)),
        version=_VERSION,
    )
    repeated = project_role_assertions(
        _complex_row(components), reviews + reviews, version=_VERSION
    )
    assert serialize_role_projection(first) == serialize_role_projection(second)
    assert serialize_role_projection(first) == serialize_role_projection(repeated)
    assert len(first.assertions) == 3
    assert first.aggregation == "heterogeneous_complex"


def test_incomplete_composition_does_not_assign_roles_to_first_component() -> None:
    row = _complex_row([_component(1, "P1", "SEC61A")])
    projection = project_role_assertions(
        row,
        [_review(1, "P1", "SEC61A", "pore_forming_subunit", "PMID:SEC61A")],
        version=_VERSION,
    )
    assert projection.assertions == ()
    assert "incomplete_complex_composition" in projection.uncertainty
    assert projection.aggregation == "uncertain"


def test_foreign_component_form_and_taxon_are_rejected() -> None:
    row = _complex_row(
        [
            _component(1, "P1", "Catalytic kinase subunit"),
            _component(2, "P2", "Regulatory kinase subunit"),
        ]
    )
    foreign = project_role_assertions(
        row,
        [_review(99, "P1", "Catalytic kinase subunit", "catalytic_subunit", "PMID:1")],
        version=_VERSION,
    )
    form = project_role_assertions(
        row,
        [_review(1, "P1", "Fragment", "catalytic_subunit", "PMID:1")],
        version=_VERSION,
    )
    taxon = project_role_assertions(
        row,
        [
            _review(
                1,
                "P1",
                "Catalytic kinase subunit",
                "catalytic_subunit",
                "PMID:1",
                taxon="10090",
            )
        ],
        version=_VERSION,
    )
    assert foreign.assertions == ()
    assert "foreign_component" in foreign.uncertainty
    assert form.assertions == ()
    assert "incompatible_form" in form.uncertainty
    assert taxon.assertions == ()
    assert "taxon_conflict" in taxon.uncertainty


def test_duplicate_accession_keeps_distinct_component_roles() -> None:
    row = _complex_row(
        [
            _component(1, "P99999", "Catalytic chain"),
            _component(2, "P99999", "Regulatory chain"),
        ]
    )
    projection = project_role_assertions(
        row,
        [
            _review(1, "P99999", "Catalytic chain", "catalytic_subunit", "PMID:A"),
            _review(2, "P99999", "Regulatory chain", "regulatory_subunit", "PMID:B"),
        ],
        version=_VERSION,
    )
    keys = {item.subject.component_id: item.role_id for item in projection.assertions}
    assert keys == {"1": "catalytic_subunit", "2": "regulatory_subunit"}


def test_isoform_fragment_and_processed_chain_block_automatic_transfer() -> None:
    for form, reason in (
        ("Isoform 2", "form_blocks_automatic_transfer"),
        ("Fragment", "form_blocks_automatic_transfer"),
        ("Processed chain", "form_blocks_automatic_transfer"),
    ):
        row = _complex_row(
            [_component(1, "P1", form), _component(2, "P2", "Partner subunit")]
        )
        projection = project_role_assertions(
            row,
            [_review(1, "P1", form, "catalytic_subunit", "PMID:1")],
            version=_VERSION,
        )
        assert projection.assertions == ()
        assert reason in projection.uncertainty


def test_unknown_role_and_role_without_grounds_are_not_new_subclass() -> None:
    row = {
        "target_id": "CHEMBL_SINGLE",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "target_components": [_component(7, "P7", "Full chain")],
    }
    unknown = project_role_assertions(
        row,
        [
            {
                **_review(7, "P7", "Full chain", "unknown", "PMID:U"),
                "grounds": "unknown_role_unestablished",
            }
        ],
        version=_VERSION,
    )
    bare = project_role_assertions(
        row,
        [
            {
                "subject_type": "component",
                "component_id": "7",
                "accession": "P7",
                "taxon": "9606",
                "form": "Full chain",
                "role_id": "scaffold",
                "references": [],
            }
        ],
        version=_VERSION,
    )
    assert unknown.assertions[0].role_id == "unknown"
    assert unknown.assertions[0].subclass_eligible is False
    assert unknown.assertions[0].grounds == "unknown_role_unestablished"
    assert bare.assertions == ()
    assert "role_without_independent_grounds" in bare.uncertainty
    assert unknown.aggregation == "single_component"


def test_complex_role_is_not_copied_onto_subunits() -> None:
    row = _complex_row(
        [
            _component(1, "P1", "Channel alpha"),
            _component(2, "P2", "Channel beta"),
        ]
    )
    projection = project_role_assertions(
        row,
        [
            {
                "subject_type": "complex",
                "complex_id": "CHEMBL_COMPLEX",
                "role_id": "pore_forming_subunit",
                "references": ["PMID:COMPLEX"],
            },
            _review(2, "P2", "Channel beta", "auxiliary_subunit", "PMID:BETA"),
        ],
        version=_VERSION,
    )
    types = {
        (item.subject.subject_type, item.role_id) for item in projection.assertions
    }
    assert types == {
        ("complex", "pore_forming_subunit"),
        ("component", "auxiliary_subunit"),
    }
    assert all(
        item.subject.component_id != "1" or item.role_id != "pore_forming_subunit"
        for item in projection.assertions
    )


def test_four_assertions_restore_component_role_reference_triples() -> None:
    row = _complex_row(
        [
            _component(11, "P11111", "First subunit"),
            _component(22, "P22222", "Second subunit"),
        ]
    )
    reviews = [
        _review(11, "P11111", "First subunit", "catalytic_subunit", "PMID:C1"),
        _review(11, "P11111", "First subunit", "ligand_binding_subunit", "PMID:L1"),
        _review(22, "P22222", "Second subunit", "regulatory_subunit", "PMID:R2"),
        {
            "subject_type": "complex",
            "complex_id": "CHEMBL_COMPLEX",
            "role_id": "scaffold",
            "references": ["PMID:CX"],
        },
    ]
    projection = project_role_assertions(row, reviews, version=_VERSION)
    triples = restore_role_triples(projection)
    assert len(projection.assertions) == 4
    assert triples == (
        ("CHEMBL_COMPLEX", "scaffold", ("PMID:CX",)),
        ("11", "catalytic_subunit", ("PMID:C1",)),
        ("11", "ligand_binding_subunit", ("PMID:L1",)),
        ("22", "regulatory_subunit", ("PMID:R2",)),
    )
    extra = project_role_assertions(
        row,
        [
            *reviews,
            _review(11, "P11111", "First subunit", "catalytic_subunit", "PMID:C1"),
        ],
        version=_VERSION,
    )
    assert len(extra.assertions) == 4
    added = project_role_assertions(
        row,
        [
            *reviews,
            _review(11, "P11111", "First subunit", "catalytic_subunit", "PMID:C2"),
        ],
        version=_VERSION,
    )
    catalytic = next(
        item for item in added.assertions if item.role_id == "catalytic_subunit"
    )
    assert catalytic.references == ("PMID:C1", "PMID:C2")
    assert len(added.assertions) == 4


def test_missing_chain_and_ambiguous_form_block_transfer_with_reason() -> None:
    missing_chain = _complex_row(
        [
            {
                "component_id": 1,
                "accession": "P1",
                "tax_id": 9606,
                "component_description": None,
            },
            _component(2, "P2", "Partner subunit"),
        ]
    )
    missing = project_role_assertions(
        missing_chain,
        [_review(2, "P2", "Partner subunit", "auxiliary_subunit", "PMID:2")],
        version=_VERSION,
    )
    assert missing.assertions == ()
    assert "incomplete_component_identity" in missing.uncertainty
    chain = project_role_assertions(
        _complex_row(
            [
                _component(1, "P1", "Chain missing"),
                _component(2, "P2", "Partner subunit"),
            ]
        ),
        [_review(1, "P1", "Chain missing", "catalytic_subunit", "PMID:1")],
        version=_VERSION,
    )
    assert chain.assertions == ()
    assert "form_blocks_automatic_transfer" in chain.uncertainty
    ambiguous_row = _complex_row(
        [_component(1, "P1", "Catalytic chain"), _component(2, "P2", "Partner subunit")]
    )
    review = _review(1, "P1", "Catalytic chain", "catalytic_subunit", "PMID:1")
    review.pop("form")
    ambiguous = project_role_assertions(ambiguous_row, [review], version=_VERSION)
    assert ambiguous.assertions == ()
    assert "ambiguous_form" in ambiguous.uncertainty
    unknown = project_role_assertions(
        ambiguous_row,
        [
            {
                "subject_type": "component",
                "accession": "P1",
                "taxon": "9606",
                "form": "Catalytic chain",
                "role_id": "catalytic_subunit",
                "references": ["PMID:1"],
            }
        ],
        version=_VERSION,
    )
    assert unknown.assertions == ()
    assert "unknown_component_is_not_complex" in unknown.uncertainty


def test_aggregation_is_explicit_for_encountered_target_types() -> None:
    single = {
        "target_id": "CHEMBL_SINGLE",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "target_components": [_component(7, "P7", "Full chain")],
    }
    single_projection = project_role_assertions(
        single,
        [_review(7, "P7", "Full chain", "catalytic_subunit", "PMID:S")],
        version=_VERSION,
    )
    assert single_projection.aggregation == "single_component"
    family = {
        "target_id": "CHEMBL_FAMILY",
        "target_type": "PROTEIN FAMILY",
        "taxonomy_id": 9606,
        "target_components": [
            _component(1, "P1", "Family member A"),
            _component(2, "P2", "Family member B"),
        ],
    }
    family_projection = project_role_assertions(
        family,
        [_review(1, "P1", "Family member A", "adapter", "PMID:F")],
        version=_VERSION,
    )
    assert family_projection.aggregation == "multi_component"
    assert {item.subject.component_id for item in family_projection.assertions} == {"1"}
    complex_projection = project_role_assertions(
        _complex_row(
            [_component(1, "P1", "Channel alpha"), _component(2, "P2", "Channel beta")]
        ),
        [_review(1, "P1", "Channel alpha", "pore_forming_subunit", "PMID:P")],
        version=_VERSION,
    )
    assert complex_projection.aggregation == "heterogeneous_complex"
    unknown = project_role_assertions(
        single,
        [_review(7, "P7", "Full chain", "unknown", "PMID:U")],
        version=_VERSION,
    )
    assert unknown.assertions[0].role_id == "unknown"
    assert unknown.assertions[0].subclass_eligible is False


def test_role_links_survive_shared_leaf_id_before_hierarchy_fold() -> None:
    rows = [
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "component_id": 11,
            "leaf_id": 50,
            "accession": "P11111",
            "taxon": "9606",
            "form": "First subunit",
            "role_id": "catalytic_subunit",
            "references": ["PMID:C1"],
        },
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "component_id": 11,
            "leaf_id": 50,
            "accession": "P11111",
            "taxon": "9606",
            "form": "First subunit",
            "role_id": "ligand_binding_subunit",
            "references": ["PMID:L1"],
        },
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "component_id": 22,
            "leaf_id": 50,
            "accession": "P22222",
            "taxon": "9606",
            "form": "Second subunit",
            "role_id": "regulatory_subunit",
            "references": ["PMID:R2"],
        },
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "complex_id": "CHEMBL_COMPLEX",
            "subject_type": "complex",
            "leaf_id": 50,
            "role_id": "scaffold",
            "references": ["PMID:CX"],
        },
    ]
    links = collect_role_links_before_fold(rows)
    assert len(links) == 4
    folded = fold_role_assertions([*links, links[0]])
    assert [item.assertion_key for item in folded] == [
        item.assertion_key for item in links
    ]
