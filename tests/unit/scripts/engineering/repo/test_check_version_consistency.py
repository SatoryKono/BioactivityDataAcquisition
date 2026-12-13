# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Tests for release and governance version consistency."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.engineering.repo.check_version_consistency import (
    VersionCheckError,
    extract_docs_governance_version,
    extract_rules_version,
)

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5]


def test_release_and_governance_versions_are_separate_concepts() -> None:
    """A docs governance baseline is parsed independently of package release."""
    docs = (
        "# Project\n\n"
        "## Current Version\n\n"
        "**v6.1.5** (governance baseline per [RULES.md](RULES.md))\n"
    )

    assert extract_docs_governance_version(docs) == "6.1.5"
    assert extract_rules_version("Version: 6.1.5\nStatus: active\n") == "6.1.5"


def test_docs_governance_parser_rejects_unclassified_version() -> None:
    """A generic bold version must not be mistaken for governance metadata."""
    with pytest.raises(VersionCheckError, match="governance baseline"):
        extract_docs_governance_version("Current package: **v6.1.0**")


def test_repo_index_governance_version_matches_rules_header() -> None:
    """docs/00-project/index.md must advertise the same governance version as RULES.md."""
    index_text = (_ROOT / "docs/00-project/index.md").read_text(encoding="utf-8")
    rules_text = (_ROOT / "docs/00-project/RULES.md").read_text(encoding="utf-8")

    assert extract_docs_governance_version(index_text) == extract_rules_version(
        rules_text
    )
