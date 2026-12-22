"""Test identity."""

from bioetl.infrastructure.audit.identity_audit import verify_identity

import pytest

pytestmark = pytest.mark.unit


def test_identity() -> None:
    assert verify_identity()["keys"] == 1731
