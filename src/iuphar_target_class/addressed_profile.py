"""RF-103 research profile for the frozen RF-101/Gold v13 decision set.

Eligibility and identity are independent. This version has no L2D grants.
Only a verified historical projection can expose a previously assigned label.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)

from .csv_io import read_csv_records

_PIN = "091d2d5319ab42ffc3581990ace09b4c92725709bb2ebaf1762f36b27d0c5273"  # pragma: allowlist secret
_BINDING = "b129b18ff77fa8aad1e33ce821603e97144fa84a182a6061d0b3b5c641c34b2e"  # pragma: allowlist secret
_CONTROL = "31dcf52870f127098bc1b72ec34c49b0baf8ac15e4d457fc19f98b9c5adb109d"  # pragma: allowlist secret
_COLUMNS = [
    "target_id",
    "entity_id",
    "target_type",
    "pref_name",
    "taxonomy_id",
    "primary_component_id",
    "component_accessions",
    "component_descriptions",
    "component_ids",
    "component_types",
    "component_relationships",
    "target_components",
    "iuphar_target_id",
    "iuphar_class",
    "iuphar_match_status",
    "iuphar_annotation_status",
    "iuphar_family_ids",
    "iuphar_family_paths",
    "iuphar_subclasses",
    "local_class",
    "local_status",
    "local_subclasses",
    "local_rule_ids",
    "effective_class",
    "effective_source",
    "decision_status",
    "effective_subclasses",
    "conflict_codes",
    "classification_evidence_refs",
    "target_class_profile_sha256",
    "target_working_subclass",
    "target_subgroup",
    "target_subclass_status",
    "target_subclass_evidence",
    "ec_top_level_categories",
    "ec_assignment_status",
    "ec_evidence",
    "effective_subclass_projection_version",
    "_is_current",
]
GOLD_FIELDS = tuple(_COLUMNS)
type Row = Mapping[str, object]
type State = Literal["MATCHED", "MISMATCHED", "INSUFFICIENT_EVIDENCE"]


def fingerprint(row: Row) -> str:
    """Seal the exact input including nulls, form, prior labels and both proofs."""
    raw = json.dumps(
        dict(row),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return sha256(raw.encode()).hexdigest()


def _read(path: Path, expected: str) -> bytes:
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"RF-103 checksum mismatch: {path.name}")
    return data


def _index(data: bytes) -> dict[str, dict[str, str]]:
    _, records = read_csv_records(data)
    rows = {r["target_id"]: r for r in records}
    if len(rows) != len(records) or len(rows) != 979:
        raise ValueError("invalid RF-103 cohort")
    return rows


@dataclass(frozen=True, slots=True)
class _Entry:
    decision_id: str
    bound_sha256: str
    reason: str
    prior_sha256: str
    replay_sha256: str
    historical: str | None
    historical_sha256: str | None


@dataclass(frozen=True, slots=True)
class Readback:
    """A denied decision has no overlay. Prior values are returned separately."""

    decision_id: str
    bound_sha256: str
    identity: State
    reason: str
    effective_subclasses: str | None = None
    target_subclass_evidence: str | None = None
    projection_changed: bool | None = None
    l2d_admission: Literal["DENIED"] = "DENIED"


def _identity(row: Row, expected: str) -> State:
    if not set(GOLD_FIELDS).issubset(row):
        return "INSUFFICIENT_EVIDENCE"
    if any(
        row[k] is None
        for k in (
            "target_id",
            "target_type",
            "taxonomy_id",
            "primary_component_id",
            "component_accessions",
            "component_descriptions",
            "target_components",
            "target_class_profile_sha256",
            "target_subclass_evidence",
        )
    ):
        return "INSUFFICIENT_EVIDENCE"
    # Closed input schema. Qualified copies can confirm a field but never supply it.
    for name in row.keys() - set(GOLD_FIELDS):
        plain = name.removeprefix("chembl.target.")
        if (
            plain == name
            or plain not in GOLD_FIELDS
            or type(row[name]) is not type(row[plain])
            or row[name] != row[plain]
        ):
            return "MISMATCHED"
    try:
        digest = fingerprint({key: row[key] for key in GOLD_FIELDS})
    except (TypeError, ValueError):
        return "MISMATCHED"
    return "MATCHED" if digest == expected else "MISMATCHED"


@dataclass(frozen=True, slots=True)
class AddressedProfile:
    """Immutable RF-103/1 readback. No on-demand file access or inference."""

    entries: Mapping[str, _Entry]

    def project(self, target: str, row: Row) -> Readback:
        """Bind by external address before looking at any submitted label."""
        entry = self.entries[target]
        state = _identity(row, entry.prior_sha256)
        if state != "MATCHED":
            return Readback(entry.decision_id, entry.bound_sha256, state, state)
        original = {key: row[key] for key in GOLD_FIELDS}
        replay = project_effective_subclass(original)
        if fingerprint(replay) != entry.replay_sha256:
            raise ValueError("effective subclass replay drift")
        changed = not valid_effective_subclasses(original)
        if changed != (
            replay.get("effective_subclasses", original["effective_subclasses"])
            != original["effective_subclasses"]
        ):
            raise ValueError("unexplained subclass validation failure")
        return Readback(
            entry.decision_id,
            entry.bound_sha256,
            state,
            entry.reason,
            str(original["effective_subclasses"]),
            str(original["target_subclass_evidence"]),
            changed,
        )

    def replay(self, rows: Iterable[Row]) -> tuple[Readback, ...]:
        """Require a complete keyed replay, independent of record order."""
        results = {}
        for row in rows:
            key = row.get("target_id")
            if not isinstance(key, str) or key not in self.entries or key in results:
                raise ValueError("foreign or duplicate target")
            results[key] = self.project(key, row)
        if results.keys() != self.entries.keys():
            raise ValueError("incomplete RF-103 replay")
        return tuple(results[k] for k in sorted(results))

    def historical_subclasses(
        self, target: str, row: Row, *, accepted: Mapping[str, str | None]
    ) -> str:
        """Read the six L2C controls only against an independent adapter replay."""
        entry = self.entries[target]
        if (
            entry.historical is None
            or row.get("target_id") != target
            or row.get("effective_subclasses") != entry.historical
            or fingerprint(row) != entry.historical_sha256
            or not valid_effective_subclasses(row, accepted=accepted)
        ):
            raise ValueError("unverified L2C decision")
        return entry.historical


def load_addressed_profile(root: Path) -> AddressedProfile:
    """Open all pinned inputs once. Any new grant requires a new profile."""
    folder = root / "reports/evidence/14812"
    manifest = json.loads(_read(folder / "summary.json", _PIN))
    for path, digest in manifest["inputs"].items():
        _read(root / path, digest)
    verified = _index(
        _read(folder / "eligibility.csv", manifest["results"]["eligibility.csv"])
    )
    binding = _index(_read(folder.parent / "14813/readback.csv", _BINDING))
    if binding.keys() != verified.keys() or manifest["rf115_handoff"] is not False:
        raise ValueError("incompatible RF-103 evidence")
    sealed = json.loads(_read(folder.parent / "14813/historical.json", _CONTROL))
    entries = {}
    for key, decision in verified.items():
        record = binding[key]
        if (
            decision["l2d_admission"] != "DENIED"
            or decision["credited_gain"] != "0"
            or decision["gold_v13_binding"] != "MATCHED"
            or any(
                record[k] != decision[k]
                for k in ("decision_id", "bound_decision_sha256", "reason")
            )
        ):
            raise ValueError("unverified admission or binding")
        entries[key] = _Entry(
            decision["decision_id"],
            decision["bound_decision_sha256"],
            decision["reason"],
            record["prior_sha256"],
            record["replay_sha256"],
            manifest["l2c_replay"]["positive"].get(key),
            sealed.get(key),
        )
    return AddressedProfile(MappingProxyType(entries))
