"""Validate UniProt input formats at the record and Silver boundaries."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from pandera.errors import SchemaError

from bioetl.domain.behavior.dq_rule_evaluator import evaluate_dq_rules_for_record
from bioetl.domain.config import DQConfig
from bioetl.domain.schemas.uniprot import UniprotTargetSchema
from bioetl.domain.types.dq_contracts import DQDisposition
from bioetl.infrastructure.config.dq_config_loader import DQConfigLoader

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def protein_dq() -> DQConfig:
    return DQConfigLoader(Path("configs")).load("uniprot", "protein")


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        *((code, True) for code in "ACDEFGHIKLMNPQRSTVWYUOBJXZ"),
        ("BXZ", True),
        (None, False),
        ("", False),
        ("a", False),
        ("A1", False),
        ("A*", False),
        ("A ", False),
        ("A\n", False),
    ],
)
def test_protein_sequence_format_agrees_before_and_during_silver_write(
    value: str | None,
    valid: bool,
    protein_dq: DQConfig,
) -> None:
    """Keep malformed values out of the batch and preserve documented codes."""
    record = {
        "accession": "Q99999",
        "entry_name": "TEST_X",
        "content_hash": "a" * 64,
        "sequence": value,
    }
    outcomes = evaluate_dq_rules_for_record(record, protein_dq)
    column = UniprotTargetSchema.to_schema().columns["sequence"]
    values = pd.DataFrame({"sequence": [value]})
    if valid:
        assert not outcomes
        column.validate(values)
    else:
        assert any(
            outcome.rule_id.startswith("field.sequence.")
            and outcome.disposition == DQDisposition.QUARANTINE
            for outcome in outcomes
        )
        with pytest.raises(SchemaError):
            column.validate(values)


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        ("North-West virus (strain X)", True),
        ("Alpha-Beta-Gamma test virus (strain Y)", True),
        ("ABC8 sample virus", True),
        ("ABC8 sample-group virus", True),
        ("ABC8 -- virus", False),
        ("ABC8 x--y virus", False),
        ("North-West virus\n", False),
        ("North--West virus", False),
        ("ABC8 species", False),
        ("A- virus", False),
        ("North-West viruslike", False),
    ],
)
def test_protein_scientific_name_requires_a_qualifier(
    name: str, valid: bool, protein_dq: DQConfig
) -> None:
    """Accept hyphens and digits in viral names without changing genus checks."""
    record = {
        "accession": "Q99999",
        "entry_name": "TEST_X",
        "content_hash": "a" * 64,
        "sequence": "X",
        "organism_scientific": name,
    }
    outcomes = evaluate_dq_rules_for_record(record, protein_dq)
    if valid:
        assert not outcomes
    else:
        assert [(o.rule_id, o.disposition) for o in outcomes] == [
            ("field.organism_scientific.pattern", DQDisposition.QUARANTINE)
        ]
