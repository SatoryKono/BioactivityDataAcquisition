"""Test other protein."""

from bioetl.infrastructure.audit.other_protein_audit import verify_other_protein

import pytest

pytestmark = pytest.mark.unit


def test_other_protein_audit_counts_reviewed_targets() -> None:
    assert verify_other_protein()["other"] == 496
