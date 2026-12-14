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

from datetime import UTC, date, datetime

import pytest

from bioetl.application.composite._coalesce_timestamp_support import (
    count_timestamp_companions,
    is_timestamp_field,
    order_field_groups_for_latest,
    pick_latest_timestamp_value,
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


def test_timestamp_sort_key_compares_date_and_datetime_on_utc_epoch() -> None:
    """date and datetime must share one scale (issue #14203)."""
    older_datetime = datetime(2020, 1, 1, 0, 0, tzinfo=UTC)
    newer_date = date(2021, 1, 1)
    midnight_same_day = datetime(2021, 1, 1, 0, 0, tzinfo=UTC)

    assert timestamp_sort_key(newer_date) > timestamp_sort_key(older_datetime)
    assert timestamp_sort_key(newer_date) == timestamp_sort_key(midnight_same_day)
    assert timestamp_sort_key(date(2020, 1, 2)) > timestamp_sort_key(date(2020, 1, 1))
    assert timestamp_sort_key(datetime(2020, 1, 2, tzinfo=UTC)) > timestamp_sort_key(
        datetime(2020, 1, 1, tzinfo=UTC)
    )


@pytest.mark.parametrize(
    ("left_ts", "right_ts", "expected"),
    [
        (date(2020, 1, 1), date(2021, 1, 1), "new"),
        (date(2021, 1, 1), date(2020, 1, 1), "old"),
        (
            datetime(2020, 1, 1, tzinfo=UTC),
            datetime(2021, 1, 1, tzinfo=UTC),
            "new",
        ),
        (
            datetime(2021, 1, 1, tzinfo=UTC),
            datetime(2020, 1, 1, tzinfo=UTC),
            "old",
        ),
        (datetime(2020, 1, 1, tzinfo=UTC), date(2021, 1, 1), "new"),
        (date(2021, 1, 1), datetime(2020, 1, 1, tzinfo=UTC), "old"),
        (date(2020, 1, 1), datetime(2021, 1, 1, tzinfo=UTC), "new"),
        (datetime(2021, 1, 1, tzinfo=UTC), date(2020, 1, 1), "old"),
        # Equal civil dates: seed-priority rank wins (chembl first).
        (date(2021, 1, 1), date(2021, 1, 1), "old"),
        (
            datetime(2021, 1, 1, tzinfo=UTC),
            datetime(2021, 1, 1, tzinfo=UTC),
            "old",
        ),
        (datetime(2021, 1, 1, 0, 0, tzinfo=UTC), date(2021, 1, 1), "old"),
        (date(2021, 1, 1), datetime(2021, 1, 1, 0, 0, tzinfo=UTC), "old"),
    ],
)
def test_pick_latest_timestamp_value_date_datetime_matrix(
    left_ts: date | datetime,
    right_ts: date | datetime,
    expected: str,
) -> None:
    """Cover date/date, datetime/datetime, date/datetime, both orders, ties."""
    row = {
        "chembl.publication.title": "old",
        "chembl.publication.updated_at": left_ts,
        "crossref.publication.title": "new",
        "crossref.publication.updated_at": right_ts,
    }
    compatible_cols = [
        "chembl.publication.title",
        "crossref.publication.title",
    ]
    timestamp_columns = {
        "chembl.publication.title": "chembl.publication.updated_at",
        "crossref.publication.title": "crossref.publication.updated_at",
    }
    priority_rank = {column: index for index, column in enumerate(compatible_cols)}

    assert (
        pick_latest_timestamp_value(
            row=row,
            compatible_cols=compatible_cols,
            timestamp_columns=timestamp_columns,
            priority_rank=priority_rank,
        )
        == expected
    )


def test_should_replace_prefers_newer_timestamp() -> None:
    assert should_replace_latest_candidate(
        current_timestamp_key=(3, 100.0),
        rank=1,
        best_timestamp_key=(3, 50.0),
        best_rank=0,
    )


def test_count_timestamp_companions() -> None:
    assert count_timestamp_companions({"a": "t1", "b": None, "c": "t2"}) == 2
