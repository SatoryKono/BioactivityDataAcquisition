"""Read the six historical RF-217 decisions from one pinned research snapshot.

This module never issues a release hash, adds a classification or writes Gold.
Run python -m iuphar_target_class.taxonomy_profile --gold PATH at the repo root.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .component_role_profile import ComponentRoleProfile, load_component_role_profile
from .csv_io import read_csv_records

_BINDING = "reports/evidence/14859/profile-binding.json"
_PIN = "4f1e4c0eaf64b1d272107ee29a760a6789fc39283a9f7ab210ecf227a8e553bf"  # pragma: allowlist secret
_GOLD_PIN = "6189add1d1ac689e005fb7b894c7c717dc105dce1f77e39b0e7c41c292ccb50d"  # pragma: allowlist secret
_BASE = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"  # pragma: allowlist secret
_IDENTITY = (
    "target_id",
    "entity_id",
    "component_id",
    "accession",
    "taxon",
    "form_sha256",
    "parent",
)
_CONTROLS = "reports/evidence/14860/controls.json"
_CONTROLS_PIN = "672fed612a7a3ec29883f0b6d474bf1edc36ca0962b42ba091112e9df4432cf2"  # pragma: allowlist secret
_COLUMNS = (
    "target_id",
    "entity_id",
    "target_type",
    "taxonomy_id",
    "target_components",
    "target_class_profile_sha256",
    "effective_class",
    "effective_subclasses",
    "iuphar_class",
    "iuphar_subclasses",
    "iuphar_target_id",
    "iuphar_family_ids",
    "iuphar_family_paths",
    "local_class",
    "local_subclasses",
    "local_rule_ids",
    "target_subgroup",
    "target_subclass_evidence",
    "classification_evidence_refs",
    "ec_assignment_status",
    "ec_evidence",
    "_is_current",
    "component_descriptions",
)
type Record = dict[str, Any]
type IndexKey = tuple[str, ...]


def _encode(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read(path: Path, expected: str) -> bytes:
    raw = path.read_bytes()
    if _sha(raw) != expected:
        raise ValueError(f"source checksum mismatch: {path.name}")
    return raw


def _position(
    address: Record, rows: tuple[dict[str, str], ...], field: str
) -> dict[str, str]:
    number = address[field]
    if (
        address["kind"] != "position"
        or type(number) is not int
        or not 1 <= number <= len(rows)
    ):
        raise ValueError("invalid source position")
    return rows[number - 1]


def _check_entry(
    entry: Record,
    rows: Mapping[str, tuple[dict[str, str], ...]],
    denials: Mapping[str, dict[str, str]],
) -> IndexKey:
    source, role, key = entry["input"], entry["component_role"], entry["key"]
    record = _position(source, rows[source["file"]], "value")
    component = _position(role, rows[role["file"]], "position")
    denied = denials[key["target_id"]]
    if (
        any(record[k] != key[k] for k in _IDENTITY)
        or any(
            component[k] != key[k]
            for k in ("target_id", "component_id", "accession", "taxon")
        )
        or component["reason"] != role["reason"]
        or role["value"] != "unknown"
        or record["in_l2c"] != "1"
        or json.loads(record["previous_labels"]) != entry["previous_labels"]
    ):
        raise ValueError("decision subject or previous state mismatch")
    if (
        entry["operation"] != "historical_replay"
        or entry["effective"] != "preserve"
        or entry["official"] != "preserve"
        or entry["l2d"] != "DENIED"
        or denied["l2d_admission"] != "DENIED"
        or entry["reason"] != denied["reason"]
        or entry["decision_id"] != denied["decision_id"]
        or entry["decision_sha256"] != denied["bound_decision_sha256"]
    ):
        raise ValueError("unverified operation")
    if entry["local_label"] != record["approved_label"] or entry["alias"] != [
        "rf005c-user-approved-979.csv",
        "approved_subclass",
        key["parent"],
        "1.0.0",
        entry["axis"],
        record["approved_label"],
    ]:
        raise ValueError("alias mismatch")
    return (entry["axis"], *(key[k] for k in _IDENTITY))


def _row_key(row: Mapping[str, Any]) -> IndexKey:
    if row["target_class_profile_sha256"] != _BASE or row["_is_current"] is not True:
        raise ValueError("wrong historical profile")
    taxon = row["taxonomy_id"]
    if type(taxon) not in (int, float) or int(taxon) != taxon:
        raise ValueError("invalid taxon")
    if not isinstance(row["target_components"], str) or not isinstance(
        row["component_descriptions"], str
    ):
        raise ValueError("incomplete components")
    component = json.loads(row["target_components"])
    descriptions = json.loads(row["component_descriptions"])
    if (
        not isinstance(component, dict)
        or component.get("component_form") is not None
        or not {"component_description", "component_id", "accession"}.issubset(
            component
        )
        or descriptions != [component["component_description"]]
    ):
        raise ValueError("unexpected form or assembly")
    return (
        row["target_id"],
        row["entity_id"],
        str(component["component_id"]),
        component["accession"],
        str(int(taxon)),
        _sha(_encode(descriptions)),
        row["effective_class"],
    )


@dataclass(frozen=True, slots=True)
class HistoricalProfile:
    """Read-only RF-217 index scoped to the exact release of the input evidence."""

    research_sha256: str
    table_id: str
    version: int
    components: ComponentRoleProfile
    fingerprints: Mapping[str, str]
    entries: Mapping[IndexKey, bytes]
    aliases: Mapping[IndexKey, tuple[IndexKey, ...]]

    def resolve(self, row: Mapping[str, Any], axis: str) -> Record:
        """Return an isolated copy of the decision, never a replacement row."""
        if row.keys() != set(_COLUMNS):
            raise ValueError("unexpected fields")
        key = (axis, *_row_key(row))
        raw = self.entries.get(key)
        if raw is None:
            raise ValueError("outside historical cohort")
        decision: Record = json.loads(raw)
        if (
            not isinstance(row["effective_subclasses"], str)
            or json.loads(row["effective_subclasses"]) != decision["previous_labels"]
        ):
            raise ValueError("previous labels changed")
        if self.components.project(row).component_role_refs:
            raise ValueError("unexpected role")
        if _sha(_encode(dict(row))) != self.fingerprints[key[1]]:
            raise ValueError("historical projection changed")
        return decision

    def replay(self, rows: Iterable[Mapping[str, Any]]) -> Record:
        """Bind the full historical cohort without assigning any local labels."""
        remaining = set(self.entries)
        accepted = []
        for row in rows:
            if row.keys() != set(_COLUMNS):
                raise ValueError("unexpected fields")
            subject = _row_key(row)
            axes = [key[0] for key in remaining if key[1:] == subject]
            if not axes:
                raise ValueError("foreign or repeated subject")
            for axis in axes:
                decision = self.resolve(row, axis)
                remaining.remove((axis, *subject))
                accepted.append(
                    {
                        "decision_id": decision["decision_id"],
                        "decision_sha256": decision["decision_sha256"],
                        "row_sha256": _sha(
                            _encode({column: row[column] for column in _COLUMNS})
                        ),
                        "component_role": decision["component_role"]["value"],
                        "axis": axis,
                        "operation": decision["operation"],
                        "l2d": decision["l2d"],
                        "reason": decision["reason"],
                    }
                )
        if remaining:
            raise ValueError("missing historical subjects")
        accepted.sort(key=lambda r: r["decision_id"])
        return {
            "research_sha256": self.research_sha256,
            "release_sha256": None,
            "release_authorized": False,
            "decisions": accepted,
            "unexamined": [],
            "gating_enabled": False,
            "catalog_application": "DISABLED",
        }


def load_historical_profile(root: Path) -> HistoricalProfile:
    """Pin the outer document before reading any referenced file or address."""
    document = json.loads(_read(root / _BINDING, _PIN))
    binding = document["binding"]
    sha = _sha(_encode(binding))
    if (
        sha != document["research_sha256"]
        or document["release_authorized"] is not False
        or document["acceptance"] is not None
        or document["release_sha256"] is not None
        or binding["gating"] != {"enabled": False}
        or binding["catalog_application"] != "DISABLED"
    ):
        raise ValueError("invalid research binding")
    files = {}
    for name, expected in binding["sha256"].items():
        filename = Path(name).name
        data = _read(root / name, expected)
        if filename.endswith(".csv") and not filename.startswith("nodes-"):
            if filename in files:
                raise ValueError("ambiguous CSV address")
            files[filename] = read_csv_records(data)[1]
    denials = {r["target_id"]: r for r in files["eligibility.csv"]}
    entries: dict[IndexKey, bytes] = {}
    aliases: dict[IndexKey, list[IndexKey]] = {}
    for decision in binding["decisions"]:
        key = _check_entry(decision, files, denials)
        if key in entries:
            raise ValueError("duplicate decision")
        entries[key] = _encode(decision)
        aliases.setdefault(tuple(decision["alias"]), []).append(key)
    gold = binding["inputs"]["gold"]
    controls = json.loads((root / _CONTROLS).read_bytes())
    if _sha(_encode(controls)) != _CONTROLS_PIN:
        raise ValueError("historical controls changed")
    fingerprints = {r["target_id"]: _sha(_encode(r)) for r in controls}
    if (
        len(fingerprints) != len(controls)
        or {k[1] for k in entries} != fingerprints.keys()
    ):
        raise ValueError("incomplete controls")
    return HistoricalProfile(
        sha,
        gold["delta_id"],
        gold["version"],
        load_component_role_profile(root),
        MappingProxyType(fingerprints),
        MappingProxyType(entries),
        MappingProxyType({k: tuple(v) for k, v in aliases.items()}),
    )


def replay_gold(root: Path, gold: Path) -> Record:
    """Read only the bytes verified against the historical Gold v13 file pin."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from deltalake import DeltaTable

    profile = load_historical_profile(root)
    table = DeltaTable(str(gold.resolve()), version=profile.version)
    parts = table.file_uris()
    if str(table.metadata().id) != profile.table_id or len(parts) != 1:
        raise ValueError("wrong Gold snapshot")
    path = Path(parts[0]).resolve()
    if path.parent != gold.resolve():
        raise ValueError("foreign Gold file")
    data = _read(path, _GOLD_PIN)
    targets = sorted({k[1] for k in profile.entries})
    rows = pq.read_table(
        pa.BufferReader(data),
        columns=list(_COLUMNS),
        filters=[("target_id", "in", targets)],
    ).to_pylist()
    return {
        "issue": 14860,
        "controls_sha256": _CONTROLS_PIN,
        "binding_sha256": _PIN,
        "gold_sha256": _GOLD_PIN,
        "version": profile.version,
        "table_id": profile.table_id,
        **profile.replay(rows),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    json.dump(
        replay_gold(Path.cwd(), parser.parse_args().gold),
        sys.stdout,
        indent=2,
        ensure_ascii=False,
    )
    sys.stdout.write("\n")
