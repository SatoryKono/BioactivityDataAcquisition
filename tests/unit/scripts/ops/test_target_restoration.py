"""Regression controls for the isolated P6 Composite restoration."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ops import target_qualification_tooling as tool

pytestmark = pytest.mark.unit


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


def test_copy_refreshes_only_classification_digest(tmp_path: Path) -> None:
    from bioetl.application.composite.helpers.target_classification_features import (
        row_hash,
    )
    from deltalake import DeltaTable, write_deltalake
    import pyarrow as pa

    original = {
        "target_id": "CHEMBL1",
        "effective_subclasses": "[]",
        "target_classification_owner": "composite.target_classification",
        "_target_classification_source_hash": "a" * 64,
        "target_working_subclass": "unchanged",
        "decision_status": "requires_review",
    }
    original["content_hash"] = row_hash(original)
    root = tmp_path / "original"
    write_deltalake(root, pa.Table.from_pylist([original]))
    info = tool._copy_restored_layer(
        DeltaTable(str(root)), tmp_path / "new", "silver", {"CHEMBL1": '["Hydrolase"]'}
    )
    assert info["rows"] == 1
    [copy] = tool.load_table_rows(tmp_path / "new/silver/composite/target")
    assert copy["content_hash"] == row_hash(copy) != original["content_hash"]
    assert copy == {
        **original,
        "effective_subclasses": '["Hydrolase"]',
        "content_hash": copy["content_hash"],
    }
    assert tool.load_table_rows(root) == [original]
    with pytest.raises(ValueError, match="Stale source"):
        tool._changed_row(
            {**original, "content_hash": "bad"}, {"CHEMBL1": '["X"]'}, silver=True
        )


def test_cli_never_writes_into_an_attempt(tmp_path: Path) -> None:
    nested = tmp_path / "data"
    with pytest.raises(SystemExit) as err:
        tool.main(
            [
                "restore-subclasses",
                "--attempt-root",
                str(tmp_path),
                "--measurement",
                "unused",
                "--measurement-sha256",
                "invalid",
                "--parent-history",
                "unused",
                "--trace",
                "unused",
                "--output",
                str(nested),
            ]
        )
    assert err.value.code == 2
    assert not nested.exists()


def test_parent_history_cannot_override_current_receptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    history = tmp_path / "history.jsonl"
    plan = {
        k: {"target_id": k, "prior_class": "Enzyme", "parent_review": status}
        for k, status in (("a", "missing"), ("b", "changed"), ("c", "missing"))
    }
    labels = {"a": "Hydrolase", "b": "Hydrolase", "c": "outside vocabulary"}
    changes = {k: json.dumps([v]) for k, v in labels.items()}
    history.write_text(
        "".join(
            json.dumps(
                {
                    "target_id": k,
                    "prior": {"effective_class": "Enzyme", "effective_subclasses": [v]},
                }
            )
            + "\n"
            for k, v in labels.items()
        ),
        encoding="utf8",
    )
    policy = tool.CandidatePolicy(
        (tool.DEFAULT_CANDIDATE_ROOT / "admission-v1.json").read_bytes()
    )
    with pytest.raises(ValueError, match="fingerprint"):
        tool._parent_review(plan, changes, history, policy)
    monkeypatch.setattr(tool, "_check_digest", lambda *args: None)
    result = tool._parent_review(plan, changes, history, policy)
    assert [x["proposed_parent"] for x in result] == ["Enzyme", None, None]
    assert not any(x["automatic_write"] for x in result)
    with pytest.raises(ValueError, match="historical parent"):
        tool._parent_review(plan, {**changes, "a": '["Transferase"]'}, history, policy)
