"""RF-217 phase 1. Rebuild the research binding from immutable evidence only."""

from __future__ import annotations

import csv
import io
import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_BY_ID,
    FAMILY_SUBCLASS_SNAPSHOT,
    FAMILY_SUBCLASS_SOURCE_SHA256,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
R = ROOT / "reports/evidence"
REF = ROOT / "configs/reference/iuphar"
SOURCE = REF / "2026.3.1/sources/reviewed/_IUPHAR_family.csv"
TEMPLATE = REF / "v37-offline-l2c/profile-offline.template.json"
REGISTRY = REF / "reviewed-subclasses/v1/manifest.json"
LEDGER = R / "14782/decisions-979.csv"
DENIALS = R / "14812/eligibility.csv"
DICTIONARY = R / "14846/dictionary.csv"
ROLES = R / "14830/manifest.json"
NODES = R / "14850/manifest.json"
PROFILE = R / "14859/profile-binding.json"
type Record = dict[str, Any]


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(raw.encode()).hexdigest()


def _sha(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _json(path: Path) -> Record:
    value = json.loads(path.read_bytes())
    assert isinstance(value, dict)
    return value


def _csv(raw: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))


def _packets(manifest: Path) -> list[Path]:
    paths = []
    for packet in _json(manifest)["packets"]:
        path = manifest.parent / packet["file"]
        assert _sha(path) == packet["sha256"]
        paths.append(path)
    return paths


def _index(raw: bytes) -> dict[str, Record]:
    """Use logical CSV record numbers, excluding the header, never physical lines."""
    entries: dict[str, Record] = {}
    for position, row in enumerate(_csv(raw), 1):
        literal = row["family_id"]
        if not literal.isascii() or not literal.isdecimal():
            continue
        key = str(int(literal))
        if key in FAMILY_SUBCLASS_BY_ID:
            if key in entries:
                raise ValueError("ambiguous family alias")
            entries[key] = {"literal": literal, "position": position}
    if entries.keys() != FAMILY_SUBCLASS_BY_ID.keys():
        raise ValueError("incomplete catalog")
    return entries


def _resolve(raw: bytes, digest: str, key: str, address: Record) -> str:
    if sha256(raw).hexdigest() != digest:
        raise ValueError("stale source")
    return _lookup(_index(raw), key, address)


def _lookup(index: dict[str, Record], key: str, address: Record) -> str:
    entry = index[key]
    kind = address["kind"]
    if kind not in ("key", "position"):
        raise ValueError("unknown locator")
    expected = key if kind == "key" else entry["position"]
    if type(address["value"]) is not type(expected) or address["value"] != expected:
        raise ValueError("wrong locator")
    return str(entry["literal"])


def _join(
    target: dict[str, str],
    position: int,
    denial: dict[str, str],
    roles: list[Path],
    vocabulary: list[dict[str, str]],
) -> Record:
    tid = target["target_id"]
    assert denial["decision_id"] == f"RF101:1.0.0:{tid}"
    assert denial["scope"] == "L2C_REPLAY" and denial["gold_v13_binding"] == "MATCHED"
    assert denial["l2d_admission"] == "DENIED" and denial["credited_gain"] == "0"
    label = target["approved_label"]
    (term,) = [
        v for v in vocabulary if (v["parent"], v["label"]) == (target["parent"], label)
    ]
    assert term["decision"] == "KEEP_EXACT" and term["axis"] in {"family", "catalysis"}
    (role,) = [
        (p.name, i, row)
        for p in roles
        for i, row in enumerate(_csv(p.read_bytes()), 1)
        if row["target_id"] == tid
    ]
    assert role[2]["reason"] == "NO_ROLE_REVIEW"
    assert all(target[k] == role[2][k] for k in ("accession", "taxon", "component_id"))
    key = {
        k: target[k]
        for k in (
            "target_id",
            "entity_id",
            "component_id",
            "accession",
            "taxon",
            "form_sha256",
            "parent",
        )
    }
    return {
        "key": key,
        "decision_id": denial["decision_id"],
        "decision_sha256": denial["bound_decision_sha256"],
        "input": {"kind": "position", "value": position, "file": LEDGER.name},
        "previous_labels": json.loads(target["previous_labels"]),
        "operation": "historical_replay",
        "axis": term["axis"],
        "alias": [
            "rf005c-user-approved-979.csv",
            "approved_subclass",
            target["parent"],
            "1.0.0",
            term["axis"],
            label,
        ],
        "local_label": label,
        "official": "preserve",
        "effective": "preserve",
        "component_role": {
            "value": "unknown",
            "reason": role[2]["reason"],
            "kind": "position",
            "file": role[0],
            "position": role[1],
        },
        "l2d": "DENIED",
        "reason": denial["reason"],
    }


def _build() -> Record:
    nodes, roles = _packets(NODES), _packets(ROLES)
    family = _index(SOURCE.read_bytes())
    assert len(family) == 626 and _sha(SOURCE) == FAMILY_SUBCLASS_SOURCE_SHA256
    mapped = [
        row for path in nodes for row in _csv(path.read_bytes()) if row["catalog_label"]
    ]
    assert len(mapped) == len(family)
    historical = {row["provider_key"]: row["catalog_label"] for row in mapped}
    assert historical.keys() == {v["literal"] for v in family.values()}
    conflicts = {
        v["literal"]: [historical[v["literal"]], FAMILY_SUBCLASS_BY_ID[k]]
        for k, v in family.items()
        if historical[v["literal"]] != FAMILY_SUBCLASS_BY_ID[k]
    }
    assert len(conflicts) == 34 and all(
        pair == ["ABC", "SLC"] for pair in conflicts.values()
    )
    assert all(
        row["slc_path_review"] == "HOLD_PATH_LABEL_CONFLICT"
        for row in mapped
        if row["provider_key"] in conflicts
    )
    assert _json(NODES)["catalog_version"] == FAMILY_SUBCLASS_SNAPSHOT
    assert _json(R / "14851/passport.json")["assignment_manifest_sha256"] == _sha(NODES)
    aliases = _json(R / "14847/aliases.json")
    assert aliases["inputs"]["dictionary.csv"] == _sha(DICTIONARY)
    assert (
        aliases["dictionary_version"]
        == _json(R / "14846/manifest.json")["version"]
        == "1.0.0"
    )
    template, inputs = _json(TEMPLATE), _json(R / "14803/input-manifest.json")
    for path in (TEMPLATE, REGISTRY, LEDGER):
        assert inputs["repo_blob_sha256"][path.relative_to(ROOT).as_posix()] == _sha(
            path
        )
    assert template["acceptance"] is None and _json(REGISTRY)["version"] == "1.0.0"
    denials = _csv(DENIALS.read_bytes())
    ledger = _csv(LEDGER.read_bytes())
    vocabulary = _csv(DICTIONARY.read_bytes())
    by_id = {row["target_id"]: row for row in denials}
    assert len(by_id) == len(denials) == len(ledger) == 979
    cases = [
        _join(row, i, by_id[row["target_id"]], roles, vocabulary)
        for i, row in enumerate(ledger, 1)
        if row["in_l2c"] == "1"
    ]
    assert len(cases) == len({c["decision_id"] for c in cases}) == 6
    files = [
        TEMPLATE,
        REGISTRY,
        SOURCE,
        LEDGER,
        DENIALS,
        DICTIONARY,
        ROLES,
        NODES,
        R / "14803/input-manifest.json",
        R / "14812/summary.json",
        R / "14846/manifest.json",
        R / "14847/aliases.json",
        R / "14849/node-id.schema.json",
        R / "14849/passport.json",
        R / "14851/passport.json",
        *nodes,
        *roles,
    ]
    binding = {
        "schema": "TC-RF-217/research-binding/1",
        "base": "ebdc33102eacb2d3c4ff2f63e742248dbd006b3d",
        "legacy": template,
        "inputs": inputs["versions"],
        "registry": "1.0.0",
        "registry_sha256": _json(REGISTRY)["canonical_sha256"],
        "bound_registry_sha256": _json(R / "14812/summary.json")["bound_sha256"],
        "dictionary": aliases["dictionary_version"],
        "alias_key": aliases["key_fields"],
        "exceptions_sha256": _digest(aliases["exceptions"]),
        "rules_sha256": _digest(aliases["rules"]),
        "identity": _json(NODES)["schema"],
        "node_release": _json(NODES)["release"],
        "catalog": FAMILY_SUBCLASS_SNAPSHOT,
        "catalog_application": "DISABLED",
        "node_labels_sha256": _digest(historical),
        "runtime_labels_sha256": _digest(dict(FAMILY_SUBCLASS_BY_ID)),
        "label_conflicts_hold": conflicts,
        "family_positions_sha256": _digest(family),
        "component_policy": _json(ROLES)["protocol"],
        "gating": {"enabled": False},
        "sha256": {p.relative_to(ROOT).as_posix(): _sha(p) for p in files},
        "decisions": sorted(cases, key=lambda c: c["decision_id"]),
    }
    return {
        "binding": binding,
        "research_sha256": _digest(binding),
        "acceptance": None,
        "release_sha256": None,
        "release_authorized": False,
        "qualification": "NOT_RUN",
    }


def test_research_snapshot_is_the_exact_six_case_join() -> None:
    assert _json(PROFILE) == _build()


def test_physical_order_changes_source_and_positions_not_keys() -> None:
    raw = SOURCE.read_bytes()
    header, *rows = raw.splitlines(keepends=True)
    rotated = header + b"".join(rows[1:] + rows[:1])
    before, after = _index(raw), _index(rotated)
    assert _digest(before) == _digest(dict(reversed(before.items())))
    assert _digest(before) != _digest(after)
    assert {k: v["literal"] for k, v in before.items()} == {
        k: v["literal"] for k, v in after.items()
    }
    assert all(before[k]["position"] != after[k]["position"] for k in before)
    assert len(before) == len(after) == 626
    for data, index, previous in ((raw, before, after), (rotated, after, before)):
        physical = _csv(data)
        for key, record in index.items():
            position = int(record["position"])
            literal = physical[position - 1]["family_id"]
            assert _lookup(index, key, {"kind": "key", "value": key}) == literal
            assert (
                _lookup(index, key, {"kind": "position", "value": position}) == literal
            )
            with pytest.raises(ValueError, match="wrong locator"):
                _lookup(
                    index, key, {"kind": "position", "value": previous[key]["position"]}
                )
    new_sha = sha256(rotated).hexdigest()
    for k in ("104", "840", "849"):
        pos = {"kind": "position", "value": before[k]["position"]}
        assert _resolve(raw, _sha(SOURCE), k, pos) == k.zfill(4)
        assert _resolve(rotated, new_sha, k, {"kind": "key", "value": k}) == k.zfill(4)
        with pytest.raises(ValueError, match="stale source"):
            _resolve(rotated, _sha(SOURCE), k, pos)
        with pytest.raises(ValueError, match="wrong locator"):
            _resolve(rotated, new_sha, k, pos)


@pytest.mark.parametrize(
    "kind,value", [("key", 101), ("position", "104"), ("line", 101), ("position", 0)]
)
def test_address_is_typed(kind: str, value: str | int) -> None:
    with pytest.raises(ValueError, match="locator"):
        _resolve(
            SOURCE.read_bytes(), _sha(SOURCE), "104", {"kind": kind, "value": value}
        )


def test_duplicate_and_missing_source_keys_fail_closed() -> None:
    raw = SOURCE.read_bytes()
    with pytest.raises(ValueError, match="ambiguous"):
        _index(raw + b"\n104,duplicate\n")
    with pytest.raises(ValueError, match="incomplete"):
        _index(raw.replace(b"\n0104,", b"\nxxxx,"))


def _verify_research(
    document: Record, trusted: str, activation: Record | None = None
) -> None:
    binding = document["binding"]
    digest = _digest(binding)
    if document["research_sha256"] != digest or digest != trusted:
        raise ValueError("unrecognized binding")
    if (
        document["release_authorized"] is not False
        or document["release_sha256"] is not None
        or document["acceptance"] is not None
    ):
        raise ValueError("unauthorized release")
    if (
        binding["schema"] != "TC-RF-217/research-binding/1"
        or binding["dictionary"] != "1.0.0"
    ):
        raise ValueError("incompatible version")
    if any(
        case["operation"] != "historical_replay" or case["l2d"] != "DENIED"
        for case in binding["decisions"]
    ):
        raise ValueError("unsupported operation")
    keys = {(c["axis"], _digest(c["key"])) for c in binding["decisions"]}
    if len(keys) != len(binding["decisions"]):
        raise ValueError("duplicate or conflicting key")
    gating = binding["gating"]
    if gating == {"enabled": False} and gating["enabled"] is False:
        return
    if (
        not activation
        or gating["enabled"] is not True
        or gating != {"enabled": True, "accepted_rf216": activation}
    ):
        raise ValueError("unaccepted activation")


def test_gating_requires_external_acceptance_and_a_distinct_profile() -> None:
    document = _json(PROFILE)
    pinned = document["research_sha256"]
    _verify_research(document, pinned)
    synthetic = {"version": "test-only", "sha256": _digest("control")}
    document["binding"]["gating"] = {"enabled": True, "accepted_rf216": synthetic}
    current = document["research_sha256"] = _digest(document["binding"])
    with pytest.raises(ValueError, match="unrecognized"):
        _verify_research(document, pinned, synthetic)
    with pytest.raises(ValueError, match="activation"):
        _verify_research(document, current)
    with pytest.raises(ValueError, match="activation"):
        _verify_research(document, current, {**synthetic, "version": "obsolete"})
    _verify_research(document, current, synthetic)


@pytest.mark.parametrize(
    "change",
    ["operation", "dictionary", "version", "digest", "release", "admit", "conflict"],
)
def test_invalid_profile_cannot_replace_the_replay(change: str) -> None:
    document = _json(PROFILE)
    binding = document["binding"]
    if change == "operation":
        binding["decisions"][0]["operation"] = "replace"
    elif change == "dictionary":
        binding["dictionary"] = "1.0.1"
    elif change == "version":
        binding["schema"] = "1"
    elif change == "digest":
        document["research_sha256"] = "0" * 64
    elif change == "release":
        document["release_sha256"] = document["research_sha256"]
    elif change == "admit":
        binding["decisions"][0]["l2d"] = "ALLOW"
    else:
        binding["decisions"].append({**binding["decisions"][0], "local_label": "Other"})
    original = document["research_sha256"]
    if change != "digest":
        original = document["research_sha256"] = _digest(binding)
    with pytest.raises(ValueError):
        _verify_research(document, original)
