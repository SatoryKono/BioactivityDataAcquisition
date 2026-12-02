"""Extended contract declarations must not mutate caller-owned collections."""

from dataclasses import FrozenInstanceError, replace

import pytest

from iuphar_target_class.models import RawTargetRow, RunProvenance, ScopedIdentifier
from iuphar_target_class.normalization import isolated_invalid_result, validate_input
from iuphar_target_class.semantics import EXTENDED_DIAGNOSTIC_REASONS, MATCH_STATUSES

pytestmark = pytest.mark.unit


def test_scoped_input_is_an_immutable_snapshot() -> None:
    provenance = RunProvenance("snapshot", None, None, None, "at", "at")
    row = validate_input(RawTargetRow("one", {}), provenance=provenance)
    token = ScopedIdentifier("HGNC:5", "hgnc", "source", "alternative")
    tokens = [token]
    scoped = replace(row, scoped_identifiers=tokens)
    tokens.clear()
    assert scoped.scoped_identifiers == (token,)
    with pytest.raises(FrozenInstanceError):
        token.raw_token = "changed"


def test_invalid_input_keeps_extended_scalars_null() -> None:
    provenance = RunProvenance("snapshot", None, None, None, "at", "at")
    row = validate_input(RawTargetRow("one", {}), provenance=provenance)
    result = isolated_invalid_result(
        replace(row, input_validation_status="invalid_input")
    )
    assert result.iuphar_family_name is result.iuphar_family_id is None
    assert result.iuphar_type_name is result.iuphar_type_index is None
    assert not {"text_conflict", "resource_limit"} & MATCH_STATUSES.keys()
    assert {"text_conflict", "resource_limit"} <= EXTENDED_DIAGNOSTIC_REASONS.keys()


def test_evidence_origins_preserve_per_value_origin_groups() -> None:
    from iuphar_target_class.pipeline import _evidence_origins

    provenance = RunProvenance("snapshot", None, None, None, "at", "at")
    row = validate_input(RawTargetRow("one", {}), provenance=provenance)
    scoped = replace(
        row,
        scoped_identifiers=(
            ScopedIdentifier("alpha", "gene_name", "a", "primary"),
            ScopedIdentifier("beta", "gene_name", "b", "alternative"),
            ScopedIdentifier("H", "hgnc_name", "a", "primary"),
        ),
    )
    assert _evidence_origins(scoped) == (
        ("gene_name", "alpha", "a"),
        ("gene_name", "beta", "b"),
        ("hgnc_name", "H", "a"),
    )


def test_evidence_origins_keep_repeated_value_across_origins() -> None:
    from iuphar_target_class.pipeline import _evidence_origins

    provenance = RunProvenance("snapshot", None, None, None, "at", "at")
    row = validate_input(RawTargetRow("one", {}), provenance=provenance)
    scoped = replace(
        row,
        scoped_identifiers=(
            ScopedIdentifier("alpha", "gene_name", "a", "primary"),
            ScopedIdentifier("alpha", "gene_name", "b", "alternative"),
            ScopedIdentifier("H", "hgnc_name", "a", "primary"),
        ),
    )
    assert _evidence_origins(scoped) == (
        ("gene_name", "alpha", "a"),
        ("gene_name", "alpha", "b"),
        ("hgnc_name", "H", "a"),
    )


def test_evidence_origins_decode_gene_name_escapes() -> None:
    from iuphar_target_class.pipeline import _evidence_origins

    provenance = RunProvenance("snapshot", None, None, None, "at", "at")
    row = validate_input(RawTargetRow("one", {}), provenance=provenance)
    scoped = replace(
        row,
        scoped_identifiers=(
            ScopedIdentifier(r"alpha\|beta", "gene_name", "src", "primary"),
        ),
    )
    assert _evidence_origins(scoped) == (("gene_name", "alpha|beta", "src"),)
