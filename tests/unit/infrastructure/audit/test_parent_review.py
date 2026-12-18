"""Test parent RF-102."""

from bioetl.infrastructure.audit.parent_review import verify_parent_matrix


def test_parent_685():
    assert verify_parent_matrix()["added"] == 685
