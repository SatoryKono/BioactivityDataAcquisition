"""RF-212 v1 is an inventory of exact spellings, never an assignment or an alias."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from typing import TypedDict
from hashlib import sha256
from pathlib import Path

import pytest

from iuphar_target_class.review_sources import read_review_source

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_ROOT = Path(__file__).resolve().parents[2]
_EVIDENCE = _ROOT / "reports/evidence"
_PACKET = _EVIDENCE / "14846"
_MANIFEST = json.loads((_PACKET / "manifest.json").read_bytes())
_LAYERS = _MANIFEST["layers"]
_GENERIC = {"Other protein targets", "Transporters", "Enzymes"}
_UNRESOLVED = {"Unresolved enzyme subclass", "Unresolved transporter subclass"}
_OPT = "Other Protein Target"
type _Entry = tuple[str, str, str]


class _Projection(TypedDict):
    iteration: str
    new_specific: list[str]
    lost_specific: list[str]
    changed_specific: list[str]


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _sha(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _id_sha(ids: set[str]) -> str:
    return sha256("".join(k + "\n" for k in sorted(ids)).encode()).hexdigest()


def _stats(entries: Iterable[_Entry]) -> dict[str, int | str]:
    triples = set(entries)
    groups: dict[tuple[str, str], set[str]] = defaultdict(set)
    for key, parent, label in triples:
        groups[key, parent].add(label)
    payload = sorted((k, p, sorted(values)) for (k, p), values in groups.items())
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return {
        "labels": len({x for _, _, x in triples}),
        "pairs": len({(key, x) for key, _, x in triples}),
        "targets": len({key for key, _, _ in triples}),
        "sets_sha256": sha256(raw).hexdigest(),
    }


def _check_layer(name: str, entries: Iterable[_Entry]) -> None:
    values = set(entries)
    counts = Counter((p, x) for _, p, x in values)
    assert counts == {
        (r["parent"], r["label"]): int(r[name])
        for r in _read(_PACKET / "dictionary.csv")
        if int(r[name])
    }
    assert _stats(values).items() <= _LAYERS[name].items()
    if "specific" in _LAYERS[name]:
        assert (
            _stats(row for row in values if row[2] not in _GENERIC | _UNRESOLVED)
            == _LAYERS[name]["specific"]
        )


def test_version_status_and_full_context_keys() -> None:
    for path, digest in _MANIFEST["repo_sha256"].items():
        assert sha256(read_review_source(_ROOT, path, digest)).hexdigest() == digest
    assert _sha(_PACKET / "dictionary.csv") == _MANIFEST["dictionary_sha256"]
    assert _MANIFEST["version"] == "1.0.0"
    assert (
        _MANIFEST["aliases_applied"]
        == _MANIFEST["accepted_gain"]
        == _MANIFEST["production_writes"]
        == 0
    )
    rows = _read(_PACKET / "dictionary.csv")
    assert len(rows) == len({r["label"] for r in rows}) == 144
    assert _MANIFEST["counts"] == dict(
        values=144, unexamined=0, **Counter(r["decision"] for r in rows)
    )
    contexts = set()
    for r in rows:
        assert r["label"].strip() == r["label"] and r["label"]
        present = {name for name in _LAYERS if int(r[name]) > 0}
        assert present and all(int(r[name]) >= 0 for name in _LAYERS)
        for name in present:
            source = _LAYERS[name]
            key = (
                source["source"],
                source["field"],
                source["version"],
                r["parent"],
                r["axis"],
                r["label"],
            )
            assert key not in contexts
            contexts.add(key)
        if present & {"A_original", "A_proposed"}:
            assert present <= {"A_original", "A_proposed"}
            assert r["reason"] == "APPENDIX_UNVERIFIED"
        elif r["label"] == "GPCR":
            assert present == {"owner_raw"} and r["owner_raw"] == "42"
            assert r["reason"] == "RAW_ABBREVIATION"
        else:
            assert r["decision"] == "KEEP_EXACT"
            assert r["axis"] in {"family", "pharmacology", "catalysis", "role"}
            continue
        assert r["decision"] == "HOLD" and r["axis"] == "undetermined"
    assert _MANIFEST["appendix"]["signed"] is False
    assert _MANIFEST["counts"]["HOLD"] == 77
    observed = {r["label"]: r for r in rows}
    assert observed["Multifunctional"]["axis"] == "catalysis"
    assert observed["Regulatory enzyme subunit"]["axis"] == "role"
    assert observed["Nuclear hormone receptors"]["official"] == "96"
    assert observed["Nuclear receptor"]["effective"] == "96"
    assert observed["Cyclins"]["working"] == "3"
    assert "Cyclins (CCN)" not in observed
    for name, source in _LAYERS.items():
        assert sum(int(row[name]) for row in rows) == source["pairs"]
        assert sum(int(row[name]) > 0 for row in rows) == source["labels"]
    assert {r["label"] for r in rows if r["reason"] == "GENERIC"} == _GENERIC
    assert {r["label"] for r in rows if r["reason"] == "UNRESOLVED"} == _UNRESOLVED


def test_versions_against_tracked_projections_and_owner_ledger() -> None:
    rows = _read(_PACKET / "dictionary.csv")
    timeline = json.loads(
        (_EVIDENCE / "target-gold-v13/rf005c-coverage.json").read_bytes()
    )["timeline"]
    for t in timeline[:4]:
        name = "effective" if t["iteration"] == "005" else t["iteration"]
        assert t["sha256"] == _MANIFEST["profiles_sha256"][t["iteration"]]
        pairs: Counter[tuple[str, str]] = Counter()
        for change in t["transitions"]:
            for label in set(change["labels_to"]):
                pairs[change["parent_to"], label] += change["n"]
        assert pairs == {
            (r["parent"], r["label"]): int(r[name]) for r in rows if int(r[name])
        }
        assert (
            sum(n for (_, x), n in pairs.items() if x not in _GENERIC | _UNRESOLVED)
            == t["specific"]
            == _LAYERS[name]["specific"]["targets"]
        )
    assert (
        _LAYERS["effective"]["specific"].items()
        >= {"labels": 23, "pairs": 5525, "targets": 5525}.items()
    )
    ledger = _read(_EVIDENCE / "14782/decisions-979.csv")
    members = {(r["target_id"], r["parent"], r["approved_label"]) for r in ledger}
    _check_layer("owner", members)
    opt = {row for row in members if row[1] == _OPT}
    previous = {r["target_id"] for r in ledger if r["in_l2c"] == "1"}
    new = {row for row in opt if row[0] not in previous}
    assert _stats(opt) == _MANIFEST["owner_opt"]["all"]
    assert _stats(new) == _MANIFEST["owner_opt"]["excluding_L2C"]
    assert (len(opt), len(new), _stats(opt)["labels"], _stats(new)["labels"]) == (
        501,
        496,
        37,
        36,
    )
    assert {x for _, _, x in opt} - {x for _, _, x in new} == {
        "TEAD (transcriptional enhanced associate domain) transcription factors"
    }
    if sources := os.environ.get("RF212_SOURCES"):
        _replay(Path(sources), timeline)


def _replay(root: Path, timeline: list[_Projection]) -> None:
    """When present, re-open the pinned physical inputs. Never read review answers."""
    from deltalake import DeltaTable

    runs = root / "reports/audit-runs"
    paths = [
        runs
        / "l2-14538/outputs/rf005c-e5216daa/approval-20261218-ec/rf005c-user-approved-979.csv",
        runs
        / "closeout-14706-14724-20261219/14721/source-check/A-transcription-normalized.csv",
        runs
        / "l2-14615-14636-20261218T1051Z/iuphar-classification-extension/history-9142.csv",
    ]
    assert {p.name: _sha(p) for p in paths} == _MANIFEST["raw_input_sha256"]
    owners, appendix, history = map(_read, paths)
    delta = DeltaTable(
        str(
            root
            / "reports/local/gold13-0025-a58d6f14/a2/full/data/output/gold/chembl/target"
        ),
        version=13,
    )
    pin = _MANIFEST["gold"]
    assert delta.metadata().id == pin["id"] and delta.version() == pin["version"]
    assert [_sha(Path(p)) for p in delta.file_uris()] == pin["parts_sha256"]
    columns = "target_id iuphar_class iuphar_subclasses local_class local_subclasses effective_class effective_subclasses target_working_subclass target_subgroup target_class_profile_sha256"
    gold = delta.to_pyarrow_table(columns=columns.split()).to_pylist()
    assert {r["target_class_profile_sha256"] for r in gold} == {
        _MANIFEST["profiles_sha256"]["005"]
    }
    ids = {r["target_id"] for r in gold}
    assert (
        len(gold) == len(ids) == pin["rows"] == 9142
        and _id_sha(ids) == pin["ids_sha256"]
    )
    assert ids == {r["target_id"] for r in history} and len(history) == 9142
    assert len(appendix) == _MANIFEST["appendix"]["rows"] == 254
    assert (
        _id_sha({r["target_id"] for r in appendix})
        == _MANIFEST["appendix"]["ids_sha256"]
    )

    def entries(
        data: list[dict[str, str]], parent: str, field: str
    ) -> Iterator[_Entry]:
        for r in data:
            value = r[field]
            if value:
                for label in (
                    json.loads(value) if field.endswith("_subclasses") else [value]
                ):
                    yield r["target_id"], r[parent], label

    for name, parent in (
        ("official", "iuphar_class"),
        ("local", "local_class"),
        ("working", "effective_class"),
    ):
        _check_layer(name, entries(gold, parent, _LAYERS[name]["field"]))
    _check_layer(
        "operational_specific", entries(history, "operational", "operational_subclass")
    )
    for name in ("owner", "owner_prior", "owner_raw", "owner_ec"):
        _check_layer(name, entries(owners, "parent", _LAYERS[name]["field"]))
    _check_layer("A_original", entries(appendix, "parent", "original_subclass"))
    _check_layer(
        "A_proposed", entries(appendix, "proposed_parent", "proposed_subclass")
    )
    side = _MANIFEST["outside_dictionary"]
    assert (
        _stats(entries(gold, "effective_class", "target_subgroup"))
        == side["target_subgroup"]
    )
    assert sum(r["target_subgroup"] is None for r in gold) == side["null_subgroups"]
    effective = set(entries(gold, "effective_class", "effective_subclasses"))
    _check_layer("effective", effective)
    joint = set(entries(history, "l2c", "l2c_subclass"))
    for t in timeline[1:4]:
        added = set(t["new_specific"])
        assert not t["lost_specific"] and not t["changed_specific"]
        _check_layer(
            t["iteration"],
            {r for r in effective if r[0] not in added}
            | {r for r in joint if r[0] in added},
        )


def test_duplicates_order_second_label_and_same_totals_substitution() -> None:
    entries = [("one", "Enzyme", "Hydrolase"), ("two", "Enzyme", "Transferase")]
    assert _stats(entries) == _stats(reversed(entries + entries))
    second = _stats([entries[0], ("one", "Enzyme", "Transferase")])
    assert (second["labels"], second["pairs"], second["targets"]) == (2, 2, 1)
    swapped = _stats([("one", "Enzyme", "Transferase"), ("two", "Enzyme", "Hydrolase")])
    original = _stats(entries)
    assert swapped.pop("sets_sha256") != original.pop("sets_sha256")
    assert swapped == original


@pytest.mark.parametrize(
    ("layer", "parent", "axis", "label"),
    [
        ("official", "Receptor", "family", "GPCR"),
        ("effective", "Receptor", "family", "Nuclear hormone receptors"),
        ("working", "Receptor", "family", "Nuclear receptor"),
        ("effective", "Receptor", "catalysis", "Hydrolase"),
        ("effective", "Enzyme", "family", "Regulatory enzyme subunit"),
        ("effective", "Enzyme", "role", "Multifunctional"),
        ("working", "Other Protein Target", "family", "Cyclins (CCN)"),
        ("working", "Receptor", "family", "UNKNOWN"),
    ],
)
def test_wrong_context_has_no_exact_match(
    layer: str, parent: str, axis: str, label: str
) -> None:
    accepted = {
        (r["parent"], r["axis"], r["label"])
        for r in _read(_PACKET / "dictionary.csv")
        if r["decision"] == "KEEP_EXACT" and int(r[layer])
    }
    assert (parent, axis, label) not in accepted
