"""Regression controls for the isolated P6 Composite restoration."""

from __future__ import annotations

import pytest

from scripts.ops import target_qualification_tooling as tool


@pytest.mark.parametrize("value", ["[]", '[ "Unresolved enzyme subclass" ]'])
def test_restore_explicit_placeholders_once(value: str) -> None:
    result = tool.restored_subclasses(value, ["Hydrolase"])
    assert result == '["Hydrolase"]'
    assert tool.restored_subclasses(result, ["Other"]) == result


@pytest.mark.parametrize(
    "value",
    [
        None,
        '["Translocase"]',
        '["SLC","Other"]',
        '["Unresolved enzyme subclass","SLC"]',
    ],
)
def test_preserve_non_placeholder(value: str | None) -> None:
    assert tool.restored_subclasses(value, ["Original"]) == value


@pytest.mark.parametrize("bad", ["", "null", "{}", "[1]", "malformed"])
def test_do_not_coerce_to_empty_array(bad: str) -> None:
    with pytest.raises(ValueError):
        tool.restored_subclasses(bad, ["Original"])


def test_no_fabricated_label() -> None:
    assert tool.restored_subclasses("[]", []) == "[]"
    assert tool.restored_subclasses("[]", ["Unresolved enzyme subclass"]) == "[]"


def test_missing_or_changed_parent_never_overwritten() -> None:
    rows = {
        key: {"effective_class": parent, "effective_subclasses": "[]"}
        for key, parent in [("a", None), ("b", "Receptor")]
    }
    registry = [
        {
            "target_id": key,
            "previous_class": "Enzyme",
            "previous_subclasses": ["Hydrolase"],
        }
        for key in rows
    ]
    plan = tool._restoration_plan(rows, rows, registry)
    assert plan["a"]["parent_review"] == "missing"
    assert plan["b"]["parent_review"] == "changed"
    assert plan["b"]["current_class"] == "Receptor"
    assert rows["a"]["effective_subclasses"] == "[]"
    with pytest.raises(ValueError, match="Duplicate"):
        tool._restoration_plan(rows, rows, registry * 2)
    with pytest.raises(ValueError, match="IDs"):
        tool._restoration_plan(rows, {}, registry)
    with pytest.raises(ValueError, match="classification"):
        tool._restoration_plan(rows, {**rows, "b": rows["a"]}, registry)
