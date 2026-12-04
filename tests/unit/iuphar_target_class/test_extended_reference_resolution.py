from dataclasses import replace

import pytest

from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
    FamilyIdentifierAlias,
    resolve_reference_annotations,
    validate_reference_projection,
    validate_saved_reference_projection,
)
from iuphar_target_class.reference_catalog import (
    FamilyEdge,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)

pytestmark = pytest.mark.unit

P = Provenance("source", "row", "hash", "accepted")


def reference(memberships=(), graph=(), types=(), families=()):
    catalog = ReferenceCatalog((), memberships, graph, types, (), (), Limits(100, 10))
    return AcceptedReference("v1", catalog, families)


def resolve(ref, *ids):
    return resolve_reference_annotations(ids, ref, taxon="human", entity="target")


def test_saved_projection_requires_independent_snapshot_scope_and_reference():
    ref = reference(
        (Membership("a", "1", "human", "target", None, P),),
        families=(FamilyDefinition("1", "family", P),),
    )
    saved = resolve(ref, "a")
    context = {
        "snapshot_id": "snapshot-1",
        "expected_snapshot_id": "snapshot-1",
        "candidate_ids": ("a",),
        "taxon": "human",
        "entity": "target",
        "component": None,
    }
    validate_saved_reference_projection(saved, ref, **context)
    for changed in (
        {"snapshot_id": "other"},
        {"snapshot_id": "", "expected_snapshot_id": ""},
        {"candidate_ids": ("other",)},
        {"taxon": "mouse"},
        {"entity": "component"},
        {"component": "x"},
    ):
        with pytest.raises(ValueError):
            validate_saved_reference_projection(saved, ref, **(context | changed))
    with pytest.raises(ValueError):
        validate_saved_reference_projection(
            replace(saved, iuphar_family_name="forged"), ref, **context
        )
    with pytest.raises(ValueError):
        validate_saved_reference_projection(saved, reference(), **context)


def test_chain_consensus_and_validator():
    memberships = (
        Membership("a", "1", "human", "target", None, P),
        Membership("a", "2", "human", "target", None, P),
        Membership("b", "2", "human", "target", None, P),
    )
    ref = reference(
        memberships,
        (FamilyEdge("2", "1", P),),
        (
            TypeAssertion("a", "Transferase", "3-02", "human", "target", None, P),
            TypeAssertion("b", "Transferase", "3-02", "human", "target", None, P),
        ),
        (FamilyDefinition("1", "parent", P), FamilyDefinition("2", "child", P)),
    )
    result = resolve(ref, "a", "b")
    assert (result.iuphar_family_id, result.iuphar_type_name) == ("2", "Transferase")
    validate_reference_projection(result, ref)
    for bad in (
        replace(result, iuphar_family_name="fabricated"),
        replace(result, iuphar_type_index=None),
        replace(result, dictionary_version="other"),
        replace(result, provenance=()),
    ):
        with pytest.raises(ValueError):
            validate_reference_projection(bad, ref)
    assert resolve(ref, "a", "unknown").iuphar_family_id is None
    assert resolve(ref, "a", "unknown").iuphar_type_name is None


def test_incomparable_and_graph_defects_fail_closed():
    families = (FamilyDefinition("1", "one", P), FamilyDefinition("2", "two", P))
    members = tuple(Membership("a", x, "human", "target", None, P) for x in ("1", "2"))
    assert resolve(reference(members, families=families), "a").iuphar_family_id is None
    for graph in (
        (FamilyEdge("1", "missing", P),),
        (FamilyEdge("1", "2", P), FamilyEdge("2", "1", P)),
    ):
        assert (
            resolve(reference(members, graph, families=families), "a").status
            == "invalid_graph"
        )


def test_scope_and_nonunique_type_index():
    types = (
        TypeAssertion("a", "first", "3-02", "human", "target", None, P),
        TypeAssertion("a", "second", "3-02", "human", "target", None, P),
    )
    assert resolve(reference(types=types), "a").iuphar_type_name is None
    assert resolve(reference(types=types[:1]), "b").iuphar_type_name is None


def test_synthetic_key_is_not_published_as_official_family_id():
    ref = reference(
        (Membership("a", "local:1", "human", "target", None, P),),
        families=(FamilyDefinition("local:1", "local family", P),),
    )
    result = resolve(ref, "a")
    assert result.iuphar_family_id is None
    assert result.iuphar_family_name is None
    validate_reference_projection(result, ref)


def test_target_type_survives_unrelated_family_graph_defect():
    ref = reference(
        graph=(FamilyEdge("1", "missing", P),),
        types=(TypeAssertion("a", "Transferase", "3-02", "human", "target", None, P),),
        families=(FamilyDefinition("1", "family", P),),
    )
    result = resolve(ref, "a")
    assert result.status == "invalid_graph"
    assert result.iuphar_family_id is None
    assert (result.iuphar_type_name, result.iuphar_type_index) == (
        "Transferase",
        "3-02",
    )
    validate_reference_projection(result, ref)


def test_family_ids_are_not_implicitly_normalized_or_inferred():
    ref = reference(
        (Membership("a", "104", "human", "target", None, P),),
        families=(FamilyDefinition("0104", "Isomerase", P),),
    )
    assert resolve(ref, "a").iuphar_family_id is None


def test_family_identifier_alias_requires_explicit_provenance():
    ref = reference(
        (Membership("a", "104", "human", "target", None, P),),
        families=(FamilyDefinition("0104", "Isomerase", P),),
    )
    normalization = Provenance("normalizer", "rule-104", "hash", "approved")
    ref = replace(
        ref,
        family_aliases=(FamilyIdentifierAlias("104", "0104", normalization),),
    )
    result = resolve(ref, "a")
    assert (result.iuphar_family_id, result.iuphar_family_name) == ("0104", "Isomerase")
    assert normalization in result.provenance
    validate_reference_projection(result, ref)
    assert resolve(replace(ref, family_aliases=()), "a").iuphar_family_id is None


def test_type_pair_is_target_specific_even_if_index_is_shared():
    ref = reference(
        types=(
            TypeAssertion("2435", "Transferase", "3-02", "human", "target", None, P),
            TypeAssertion("other", "Isomerase", "3-02", "human", "target", None, P),
        ),
    )
    result = resolve(ref, "2435")
    assert (result.iuphar_type_name, result.iuphar_type_index) == (
        "Transferase",
        "3-02",
    )
    validate_reference_projection(result, ref)


def test_family_membership_does_not_replace_target_specific_type():
    ref = reference(
        memberships=(
            Membership("1797", "0320", "human", "target", None, P),
            Membership("2435", "0104", "human", "target", None, P),
        ),
        types=(
            TypeAssertion(
                "1797",
                "Receptor.Catalytic Receptor",
                "1-02",
                "human",
                "target",
                None,
                P,
            ),
            TypeAssertion(
                "2435", "Enzyme.Transferase", "3-02", "human", "target", None, P
            ),
        ),
        families=(
            FamilyDefinition("0320", "EGFR family", P),
            FamilyDefinition("0104", "Isomerase family", P),
        ),
    )
    egfr = resolve(ref, "1797")
    assert (egfr.iuphar_family_id, egfr.iuphar_type_name, egfr.iuphar_type_index) == (
        "0320",
        "Receptor.Catalytic Receptor",
        "1-02",
    )
    kinase = resolve(ref, "2435")
    assert (
        kinase.iuphar_family_id,
        kinase.iuphar_type_name,
        kinase.iuphar_type_index,
    ) == ("0104", "Enzyme.Transferase", "3-02")
    validate_reference_projection(egfr, ref)
    validate_reference_projection(kinase, ref)


@pytest.mark.parametrize("name", ["", "  "])
def test_blank_family_name_invalidates_dictionary(name):
    ref = reference(
        (Membership("a", "1", "human", "target", None, P),),
        families=(FamilyDefinition("1", name, P),),
    )
    assert resolve(ref, "a").status == "invalid_dictionary"


@pytest.mark.parametrize(
    "name,index", [(" ", "3"), ("name", " "), ("", "3"), ("name", None)]
)
def test_incomplete_type_blocks_consensus(name, index):
    ref = reference(
        types=(
            TypeAssertion("a", " name ", " 3 ", "human", "target", None, P),
            TypeAssertion("a", name, index, "human", "target", None, P),
        )
    )
    assert resolve(ref, "a").iuphar_type_name is None
    valid = resolve(
        reference(
            types=(TypeAssertion("a", " name ", " 3 ", "human", "target", None, P),)
        ),
        "a",
    )
    assert (valid.iuphar_type_name, valid.iuphar_type_index) == (" name ", " 3 ")


def test_family_provenance_includes_ancestor_definitions():
    parent = Provenance("source", "parent", "hash", "parent-decision")
    child = Provenance("source", "child", "hash", "child-decision")
    edge = Provenance("source", "edge", "hash", "edge-decision")
    ref = reference(
        tuple(Membership("a", i, "human", "target", None, P) for i in ("1", "2")),
        (FamilyEdge("2", "1", edge),),
        families=(
            FamilyDefinition("1", "parent", parent),
            FamilyDefinition("2", "child", child),
        ),
    )
    result = resolve(ref, "a")
    assert result.iuphar_family_id == "2"
    assert {parent, child, edge} <= set(result.provenance)
    validate_reference_projection(result, ref)


def test_shared_graph_ancestors_and_cycle_detection():
    nodes = ["root"]
    edges = []
    previous = ["root"]
    for level in range(20):
        current = [f"{level}-{side}" for side in range(2)]
        nodes.extend(current)
        edges.extend(
            FamilyEdge(child, parent, P) for child in current for parent in previous
        )
        previous = current
    families = tuple(FamilyDefinition(node, node, P) for node in nodes)
    members = (Membership("a", previous[0], "human", "target", None, P),)
    ref = reference(members, tuple(edges), families=families)
    ref = replace(ref, catalog=replace(ref.catalog, limits=Limits(200, 10)))
    assert resolve(ref, "a").iuphar_family_id == previous[0]
    cyclic = replace(
        ref,
        catalog=replace(
            ref.catalog, family_graph=(*edges, FamilyEdge("root", previous[1], P))
        ),
    )
    assert resolve(cyclic, "a").status == "invalid_graph"


def test_transitive_memberships_choose_child_but_parent_alone_does_not():
    families = tuple(FamilyDefinition(i, i, P) for i in ("1", "2", "3"))
    graph = (FamilyEdge("3", "2", P), FamilyEdge("2", "1", P))
    memberships = tuple(
        Membership("a", i, "human", "target", None, P) for i in ("1", "3")
    )
    result = resolve(reference(memberships, graph, families=families), "a")
    assert (result.iuphar_family_id, result.iuphar_family_name) == ("3", "3")
    parent_only = resolve(reference(memberships[:1], graph, families=families), "a")
    assert (parent_only.iuphar_family_id, parent_only.iuphar_family_name) == ("1", "1")


def test_same_family_name_does_not_resolve_distinct_memberships():
    ref = reference(
        tuple(Membership("a", i, "human", "target", None, P) for i in ("1", "2")),
        families=(
            FamilyDefinition("1", "Kinases", P),
            FamilyDefinition("2", "Kinases", P),
        ),
    )
    result = resolve(ref, "a")
    assert (result.iuphar_family_id, result.iuphar_family_name) == (None, None)


def test_shared_ancestor_does_not_resolve_incomparable_families():
    ref = reference(
        tuple(Membership("a", i, "human", "target", None, P) for i in ("2", "3")),
        (FamilyEdge("2", "1", P), FamilyEdge("3", "1", P)),
        families=tuple(FamilyDefinition(i, i, P) for i in ("1", "2", "3")),
    )
    result = resolve(ref, "a")
    assert (result.iuphar_family_id, result.iuphar_family_name) == (None, None)


def test_ambiguous_candidates_require_exact_family_and_type_consensus():
    ref = reference(
        (
            Membership("a", "1", "human", "target", None, P),
            Membership("b", "2", "human", "target", None, P),
        ),
        (FamilyEdge("2", "1", P),),
        (
            TypeAssertion("a", "first", "3-02", "human", "target", None, P),
            TypeAssertion("b", "second", "3-02", "human", "target", None, P),
        ),
        (FamilyDefinition("1", "parent", P), FamilyDefinition("2", "child", P)),
    )
    result = resolve(ref, "a", "b")
    assert (result.iuphar_family_id, result.iuphar_family_name) == (None, None)
    assert (result.iuphar_type_name, result.iuphar_type_index) == (None, None)

    memberships = ref.catalog.memberships
    types = ref.catalog.type_assertions
    family_agreement = reference(
        (memberships[0], replace(memberships[1], family_id="1")),
        ref.catalog.family_graph,
        types,
        ref.families,
    )
    result = resolve(family_agreement, "a", "b")
    assert (result.iuphar_family_id, result.iuphar_family_name) == ("1", "parent")
    assert (result.iuphar_type_name, result.iuphar_type_index) == (None, None)

    type_agreement = reference(
        memberships,
        ref.catalog.family_graph,
        (types[0], replace(types[1], type_name="first")),
        ref.families,
    )
    result = resolve(type_agreement, "a", "b")
    assert (result.iuphar_family_id, result.iuphar_family_name) == (None, None)
    assert (result.iuphar_type_name, result.iuphar_type_index) == ("first", "3-02")
