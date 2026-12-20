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
"""Unit tests for documentation governance sync checks."""

from __future__ import annotations

import json

import pytest

from scripts.documentation_governance_check import DocumentationGovernanceChecker


pytestmark = pytest.mark.unit


def test_adr_registry_sync_check_passes_on_current_repository() -> None:
    checker = DocumentationGovernanceChecker()

    passed, warnings, results = checker.check_adr_registry_sync()

    assert passed, results
    assert warnings == []
    registry = checker.docs_dir / "02-architecture" / "adr-registry" / "registry.json"
    entries = json.loads(registry.read_text(encoding="utf-8"))["adrs"]
    latest = max((entry["adr_number"] for entry in entries), key=int)
    assert results == [f"ADR registry mirrors are synchronized through ADR-{latest}"]
