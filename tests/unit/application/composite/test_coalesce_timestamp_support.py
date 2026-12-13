# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for composite timestamp coalesce helpers (ARCH-REF-06)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from bioetl.application.composite._coalesce_timestamp_support import (
    count_timestamp_companions,
    is_timestamp_field,
    order_field_groups_for_latest,
    resolve_timestamp_companion,
    should_replace_latest_candidate,
    timestamp_sort_key,
)

pytestmark = pytest.mark.unit


def test_resolve_timestamp_companion_finds_updated_at() -> None:
    assert (
        resolve_timestamp_companion(
            "chembl.activity.value",
            {"chembl.activity.value", "chembl.activity.updated_at"},
        )
        == "chembl.activity.updated_at"
    )


def test_is_timestamp_field_recognizes_known_suffixes() -> None:
    assert is_timestamp_field("updated_at")
    assert is_timestamp_field("publication.modified_at")
    assert not is_timestamp_field("title")


def test_order_field_groups_for_latest_puts_timestamps_last() -> None:
    ordered = order_field_groups_for_latest(
        {
            "updated_at": ["chembl.publication.updated_at"],
            "title": ["chembl.publication.title"],
            "modified_at": ["crossref.publication.modified_at"],
            "doi": ["chembl.publication.doi"],
        }
    )
    assert [field for field, _ in ordered] == [
        "doi",
        "title",
        "modified_at",
        "updated_at",
    ]


def test_timestamp_sort_key_orders_datetime_above_string() -> None:
    dt = datetime(2026, 1, 1, tzinfo=UTC)
    assert timestamp_sort_key(dt)[0] > timestamp_sort_key("2026-01-01")[0]


def test_should_replace_prefers_newer_timestamp() -> None:
    assert should_replace_latest_candidate(
        current_timestamp_key=(3, 100.0),
        rank=1,
        best_timestamp_key=(3, 50.0),
        best_rank=0,
    )


def test_count_timestamp_companions() -> None:
    assert count_timestamp_companions({"a": "t1", "b": None, "c": "t2"}) == 2
