"""TC-RF-212: versioned subclass dictionary and scoped aliases."""

from __future__ import annotations

import pytest

from bioetl.domain.normalization.target_family_subclass_catalog import (
    canonical_other_protein_label,
)
from bioetl.domain.normalization.target_subclass_dictionary import (
    DICTIONARY_VERSION,
    KEY_FIELDS,
    UPDATE_ORDER,
    Assignment,
    collision_keys,
    count_assignments,
    dictionary_size,
    normalize_assignments,
    reconcile_label_sets,
    resolve_label,
)

pytestmark = [pytest.mark.unit, pytest.mark.no_api]


def _row(
    target_id: str,
    label: str,
    *,
    source: str = "bioetl",
    layer: str = "effective",
    target_class: str = "Enzyme",
    dimension_id: str | None = "catalysis",
    subgroup: str | None = None,
) -> Assignment:
    return Assignment(
        target_id,
        source,
        layer,
        target_class,
        DICTIONARY_VERSION,
        dimension_id,
        label,
        subgroup,
    )


def test_update_order_and_full_key_are_pinned() -> None:
    assert UPDATE_ORDER == (
        "validate_key",
        "require_dimension",
        "exact_lookup",
        "scoped_alias",
        "collision_exit",
        "hold",
    )
    assert KEY_FIELDS == (
        "source",
        "layer",
        "target_class",
        "version",
        "dimension_id",
        "original_label",
    )
    assert dictionary_size() > 0


def test_working_alias_keeps_original_and_yields_one_node() -> None:
    resolved = resolve_label(
        source="rf001b",
        layer="local",
        target_class="Other Protein Target",
        version=DICTIONARY_VERSION,
        dimension_id="family",
        original_label="Cyclins (CCN)",
    )
    assert resolved.status == "resolved"
    assert resolved.relation == "alias"
    assert resolved.canonical_label == "Cyclins"
    assert resolved.original_label == "Cyclins (CCN)"
    assert canonical_other_protein_label("Cyclins (CCN)") == "Cyclins"


@pytest.mark.parametrize("order", ["forward", "reverse"])
def test_alias_applies_only_in_the_allowed_dimension(order: str) -> None:
    rows = [
        _row(
            "CHEMBL1",
            "Cyclins (CCN)",
            source="rf001b",
            layer="local",
            target_class="Other Protein Target",
            dimension_id="family",
        ),
        _row(
            "CHEMBL2",
            "Cyclins (CCN)",
            source="rf001b",
            layer="local",
            target_class="Other Protein Target",
            dimension_id="role",
        ),
    ]
    if order == "reverse":
        rows = list(reversed(rows))
    normalized = normalize_assignments(rows)
    by_dimension = {item.dimension_id: item for item in normalized}
    assert by_dimension["family"].canonical_label == "Cyclins"
    assert by_dimension["family"].original_label == "Cyclins (CCN)"
    assert by_dimension["role"].status == "hold"
    assert by_dimension["role"].canonical_label is None
    assert by_dimension["role"].reason == "dimension_mismatch"


def test_normalization_is_independent_of_input_order() -> None:
    rows = [
        _row("CHEMBL1", "Hydrolase"),
        _row(
            "CHEMBL2",
            "GPCR",
            source="owner-979",
            layer="owner",
            target_class="Receptor",
            dimension_id="pharmacology",
        ),
        _row("CHEMBL3", "not-a-label"),
    ]
    assert normalize_assignments(rows) == normalize_assignments(list(reversed(rows)))
    assert normalize_assignments(rows) == normalize_assignments(rows)


def test_nuclear_gpcr_and_cyclin_layers_stay_distinct() -> None:
    working = resolve_label(
        source="iuphar",
        layer="working",
        target_class="Receptor",
        version=DICTIONARY_VERSION,
        dimension_id="pharmacology",
        original_label="Nuclear hormone receptors",
    )
    effective = resolve_label(
        source="bioetl",
        layer="effective",
        target_class="Receptor",
        version=DICTIONARY_VERSION,
        dimension_id="family",
        original_label="Nuclear receptor",
    )
    crossed = resolve_label(
        source="iuphar",
        layer="official",
        target_class="Receptor",
        version=DICTIONARY_VERSION,
        dimension_id="pharmacology",
        original_label="Nuclear receptor",
    )
    gpcr_owner = resolve_label(
        source="owner-979",
        layer="owner",
        target_class="Receptor",
        version=DICTIONARY_VERSION,
        dimension_id="pharmacology",
        original_label="GPCR",
    )
    gpcr_official = resolve_label(
        source="iuphar",
        layer="official",
        target_class="Receptor",
        version=DICTIONARY_VERSION,
        dimension_id="pharmacology",
        original_label="GPCR",
    )
    assert working.canonical_label == "Nuclear hormone receptors"
    assert effective.canonical_label == "Nuclear receptor"
    assert crossed.status == "hold"
    assert crossed.canonical_label is None
    assert gpcr_owner.canonical_label == "G protein-coupled receptors"
    assert gpcr_owner.original_label == "GPCR"
    assert gpcr_official.status == "hold"
    assert gpcr_official.original_label == "GPCR"


def test_retained_historical_labels_are_not_rewritten() -> None:
    for label in ("Multifunctional", "Regulatory enzyme subunit"):
        dimension = "catalysis" if label == "Multifunctional" else "role"
        resolved = resolve_label(
            source="bioetl",
            layer="effective",
            target_class="Enzyme",
            version=DICTIONARY_VERSION,
            dimension_id=dimension,
            original_label=label,
        )
        assert resolved.canonical_label == label
        assert resolved.original_label == label
        assert resolved.relation == "identity"


@pytest.mark.parametrize(
    ("label", "dimension_id", "target_class", "reason"),
    [
        ("CCN", "family", "Other Protein Target", "unknown_label"),
        ("GPCR", "family", "Receptor", "dimension_mismatch"),
        ("Hydrolase", "catalysis", "Receptor", "incompatible_parent"),
        (
            "Regulatory enzyme subunit",
            "family",
            "Enzyme",
            "dimension_mismatch",
        ),
    ],
)
def test_unknown_parent_alias_and_role_mix_are_rejected(
    label: str, dimension_id: str, target_class: str, reason: str
) -> None:
    source = "rf001b" if target_class == "Other Protein Target" else "bioetl"
    layer = "local" if target_class == "Other Protein Target" else "effective"
    if label == "GPCR":
        source, layer = "owner-979", "owner"
    resolved = resolve_label(
        source=source,
        layer=layer,
        target_class=target_class,
        version=DICTIONARY_VERSION,
        dimension_id=dimension_id,
        original_label=label,
    )
    assert resolved.status == "hold"
    assert resolved.canonical_label is None
    assert resolved.original_label == label
    assert resolved.reason == reason


def test_missing_dimension_stays_hold() -> None:
    resolved = resolve_label(
        source="rf001b",
        layer="local",
        target_class="Other Protein Target",
        version=DICTIONARY_VERSION,
        dimension_id=None,
        original_label="Cyclins (CCN)",
    )
    assert resolved.status == "hold"
    assert resolved.reason == "missing_dimension"
    assert resolved.canonical_label is None


def test_ambiguous_alias_collision_exits() -> None:
    collisions = collision_keys(
        [
            {
                "source": "rf001b",
                "layer": "local",
                "target_class": "Other Protein Target",
                "version": DICTIONARY_VERSION,
                "dimension_id": "family",
                "original_label": "Cyclins (CCN)",
                "canonical_label": "Cyclins",
            },
            {
                "source": "rf001b",
                "layer": "local",
                "target_class": "Other Protein Target",
                "version": DICTIONARY_VERSION,
                "dimension_id": "family",
                "original_label": "Cyclins (CCN)",
                "canonical_label": "Cyclin",
            },
        ]
    )
    assert len(collisions) == 1
    assert collisions[0].original_label == "Cyclins (CCN)"


def test_null_subgroup_duplicates_and_second_label() -> None:
    one = [
        _row("CHEMBL1", "Hydrolase", subgroup=None),
        _row("CHEMBL1", "Hydrolase", subgroup=None),
        _row("CHEMBL2", "Transferase"),
    ]
    two = [
        *one,
        _row("CHEMBL1", "Regulatory enzyme subunit", dimension_id="role"),
    ]
    first = count_assignments(one)
    second = count_assignments(two)
    assert first.assignment_count == 2
    assert first.specific_target_count == 2
    assert second.assignment_count == 3
    assert second.specific_target_count == 2
    assert second.dictionary_size == first.dictionary_size


def test_generic_unknown_and_unresolved_do_not_count() -> None:
    rows = [
        _row(
            "CHEMBL1",
            "Other protein targets",
            target_class="Other Protein Target",
            dimension_id="pharmacology",
        ),
        _row(
            "CHEMBL2",
            "Unresolved enzyme subclass",
            dimension_id="family",
        ),
        _row("CHEMBL3", "mystery"),
        _row("CHEMBL4", "Hydrolase"),
    ]
    counts = count_assignments(rows)
    assert counts.assignment_count == 1
    assert counts.specific_target_count == 1


def test_label_swap_is_detected_when_aggregates_match() -> None:
    reference = [
        _row("CHEMBL1", "Hydrolase"),
        _row("CHEMBL2", "Transferase"),
    ]
    swapped = [
        _row("CHEMBL1", "Transferase"),
        _row("CHEMBL2", "Hydrolase"),
    ]
    assert count_assignments(reference) == count_assignments(swapped)
    mismatched = reconcile_label_sets(swapped, reference)
    assert len(mismatched) == 2
    assert reconcile_label_sets(reference, reference) == ()
