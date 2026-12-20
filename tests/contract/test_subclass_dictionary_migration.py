"""Replay the RF-212 comparison view without assigning a subclass to a target."""

from __future__ import annotations

import csv
import json
from collections import Counter
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_family_subclass_catalog import (
    canonical_other_protein_label,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_ROOT = Path(__file__).resolve().parents[2] / "reports/evidence"
_DICT = _ROOT / "14846"
_ALIASES = _ROOT / "14847/aliases.json"
_PASSPORT = _ROOT / "14848/migration.json"
type _Key = tuple[str, ...]
type _Rule = tuple[_Key, _Key, frozenset[str]]
type _Index = dict[_Key, tuple[_Key, frozenset[str]]]
type _Row = tuple[str, _Key]


def _digest(value: object) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _rules() -> list[_Rule]:
    return [
        (tuple(r["key"]), tuple(r["canonical"]), frozenset(r["allowed"]))
        for r in json.loads(_ALIASES.read_bytes())["rules"]
    ]


def _index(rules: Iterable[_Rule]) -> _Index:
    result: _Index = {}
    for source, dest, allowed in rules:
        if source in result or not allowed or len(source) != 6 or not all(source):
            raise ValueError("duplicate or incomplete alias")
        if source[4] != "family" or source[0] != dest[0] or source[2:5] != dest[2:5]:
            raise ValueError("context changed")
        result[source] = (dest, allowed)
    return result


def _project(index: _Index, target: str, source: _Key) -> _Key:
    rule = index.get(source)
    return rule[0] if rule and target in rule[1] else source


def _view(index: _Index, rows: Iterable[_Row]) -> list[tuple[str, _Key, _Key]]:
    return sorted({(i, key, _project(index, i, key)) for i, key in rows})


def test_dictionary_contexts_and_sources() -> None:
    receipt = json.loads(_PASSPORT.read_bytes())
    for source in (_DICT / "dictionary.csv", _DICT / "manifest.json", _ALIASES):
        assert sha256(source.read_bytes()).hexdigest() == receipt["inputs"][source.name]
    manifest = json.loads((_DICT / "manifest.json").read_bytes())
    assert manifest["version"] == receipt["dictionary"] == "1.0.0"
    with (_DICT / "dictionary.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    contexts = []
    for layer, fields in manifest["layers"].items():
        stats = receipt["contexts"]["layers"][layer]
        assert stats.items() <= fields.items()
        assert stats["pairs"] == sum(int(r[layer]) for r in rows)
        for row in rows:
            if int(row[layer]):
                key = (
                    fields["source"],
                    fields["field"],
                    row["parent"],
                    fields["version"],
                    row["axis"],
                    row["label"],
                )
                contexts.append((key, int(row[layer]), row["decision"]))
    raw = {k for k, _, _ in contexts}
    assert len(raw) == len(contexts) == receipt["contexts"]["observed_keys"]
    assert not raw.intersection(_index(_rules()))
    assert _digest(sorted(contexts)) == receipt["contexts"]["observed_keys_sha256"]
    assert (
        manifest["outside_dictionary"]["null_subgroups"]
        == receipt["contexts"]["subgroup_nulls"]
    )


def test_round_trip_preserves_sources_and_refinements() -> None:
    packet = json.loads(_ALIASES.read_bytes())
    receipt = json.loads(_PASSPORT.read_bytes())["migration"]
    rows = [(r["target_id"], tuple(r["raw"])) for r in packet["rows"]]
    assert len(rows) == len({i for i, _ in rows}) == 150
    rules = _rules()
    index = _index(rules)
    view = _view(index, rows)
    assert view == _view(_index(reversed(rules)), reversed(rows + rows))
    assert _digest(view) == receipt["raw_and_projected_sha256"]
    assert _digest([(i, k) for i, k, _ in view]) == receipt["raw_sha256"]
    assert all(_project(index, i, value) == value for i, _, value in view)
    changed = [(i, k[-1], v[-1]) for i, k, v in view if k != v]
    assert changed == [
        (i, "Cyclins (CCN)", "Cyclins") for i in ("CHEMBL2093", "CHEMBL2412")
    ]
    assert all(canonical_other_protein_label(k) == v for _, k, v in changed)
    observed = Counter((r["raw"][-1], r["comparison"][-1]) for r in packet["rows"])
    assert observed[("Nuclear hormone receptors", "Nuclear receptor")] == 96
    assert observed[("GPCR", "G protein-coupled receptors")] == 42
    assert all(not r["writes"] for r in packet["rows"])


@pytest.mark.parametrize("position", range(6))
def test_an_alias_cannot_escape_its_scope(position: int) -> None:
    for source, dest, allowed in _rules():
        index = _index([(source, dest, allowed)])
        other = (*source[:position], "undetermined", *source[position + 1 :])
        for target in allowed:
            assert _project(index, target, source) == dest
            assert _project(index, target, other) == other
        assert _project(index, "unknown", source) == source
        with pytest.raises(ValueError, match="duplicate"):
            _index([(source, dest, allowed), (source, source, allowed)])


def test_replay_detects_a_swap_and_secondary_label_loss() -> None:
    index = _index(_rules())
    first, second = _rules()
    owner = min(first[2])
    other = min(second[2])
    rows = [(owner, first[0]), (other, second[0]), (owner, second[0])]
    swapped = [(other, first[0]), (owner, second[0]), (other, second[0])]
    assert Counter(k for _, k in rows) == Counter(k for _, k in swapped)
    assert {i for i, _ in rows} == {i for i, _ in rows[:-1]} == {i for i, _ in swapped}
    assert len(_view(index, rows)) == 3
    assert _view(index, rows) != _view(index, swapped)
    assert _view(index, rows) != _view(index, rows[:-1])
