"""Bind RF-220 decisions to read-only Silver and Gold research projections."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from .csv_io import read_csv_records
from .taxonomy_profile import load_historical_profile

_PROFILE = "ae2f8dd0b862cd3f7c55746fbd96f7961c43175c0b8233c9ff748f48c63ad4a6"  # pragma: allowlist secret
_COHORT = Path("reports/evidence/14821")
_CONNECTION = Path("reports/evidence/14822")
_GOLD = "GOLD"
_QUARANTINE = "quarantine:INVALID_DATA"
type Layer = Literal["silver", "gold"]
type Row = Mapping[str, Any]


def _read(path: Path, digest: str) -> bytes:
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"cohort input changed: {path.name}")
    return data


def _canonical(row: Row) -> bytes:
    data = dict(row)
    taxon = data["taxonomy_id"]
    if type(taxon) is not int and (type(taxon) is not float or not taxon.is_integer()):
        raise ValueError("invalid taxonomy identifier")
    data["taxonomy_id"] = int(taxon)
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


@dataclass(frozen=True, slots=True)
class CohortDecision:
    """Provenance and disposition, including records withheld before Silver."""

    packet: str
    position: int
    component_record: str
    route: str
    role_hold: str
    registry_scope: str
    registry_reason: str
    rf214: str
    rf216_disabled: str
    decision: str
    release: str
    projection_sha256: str

    def includes(self, layer: Layer) -> bool:
        """Only historical Gold keys may cross both layers."""
        if layer == "silver":
            return self.route != _QUARANTINE
        if layer == "gold":
            return self.route == _GOLD
        raise ValueError("unsupported Target layer")


@dataclass(frozen=True, slots=True)
class TaxonomyCohortProfile:
    """Constrain an RF-217 research snapshot to the reviewed cohort.

    No operation was authorized in this version, including annotation-only
    operations. The returned fields are precisely the verified projection.
    """

    version: str
    research_sha256: str
    columns: tuple[str, ...]
    decisions: Mapping[str, CohortDecision]

    def fields(self, layer: Layer) -> tuple[str, ...]:
        """Names to select from the specified physical table."""
        if layer == "gold":
            return (*self.columns, "_is_current")
        if layer == "silver":
            return self.columns
        raise ValueError("unsupported Target layer")

    def project(self, layer: Layer, row: Row) -> tuple[Row, CohortDecision]:
        """Reject extra assertions and unreviewed changes, even on denied IDs."""
        original = dict(row)
        if original.keys() != set(self.fields(layer)):
            raise ValueError("unexpected projection fields")
        decision = self.decisions.get(original["target_id"])
        if decision is None or not decision.includes(layer):
            raise ValueError("target outside reviewed layer")
        if layer == "gold" and original["_is_current"] is not True:
            raise ValueError("historical Gold row is not current")
        data = {name: original[name] for name in self.columns}
        if sha256(_canonical(data)).hexdigest() != decision.projection_sha256:
            raise ValueError("unreviewed projection")
        return MappingProxyType(original), decision

    def replay(self, layer: Layer, rows: Iterable[Row]) -> dict[str, Any]:
        """Verify all keys once and compare hashes in stable target order."""
        remaining = {k for k, d in self.decisions.items() if d.includes(layer)}
        observed: dict[str, tuple[bytes, bytes]] = {}
        counts: Counter[str] = Counter()
        for row in rows:
            projected, decision = self.project(layer, row)
            key = projected["target_id"]
            if key not in remaining:
                raise ValueError("repeated subject")
            remaining.remove(key)
            observed[key] = (
                sha256(_canonical(row)).digest(),
                sha256(_canonical(projected)).digest(),
            )
            counts[decision.decision] += 1
        if remaining:
            raise ValueError("missing subjects")
        before, after = sha256(), sha256()
        for key in sorted(observed):
            original, result = observed[key]
            before.update(original)
            after.update(result)
        return {
            "rows": len(observed),
            "before": before.hexdigest(),
            "after": after.hexdigest(),
            "dispositions": dict(counts),
        }


def _decisions(
    folder: Path, packets: Mapping[str, str]
) -> Mapping[str, CohortDecision]:
    index: dict[str, CohortDecision] = {}
    for name, digest in packets.items():
        _, records = read_csv_records(_read(folder / name, digest))
        for pos, record in enumerate(records, 1):
            key = record.pop("target_id")
            if key in index or record["release"] != "NO_GO":
                raise ValueError("duplicate or unauthorized decision")
            index[key] = CohortDecision(name, pos, **record)
    return MappingProxyType(index)


def load_cohort_profile(root: Path) -> TaxonomyCohortProfile:
    """Resolve the reviewed packet addresses against one historical binding."""
    folder = root / _COHORT
    profile = json.loads(_read(root / _CONNECTION / "profile.json", _PROFILE))
    selection = json.loads(
        _read(folder / "selection.json", profile["selection_sha256"])
    )
    receipt = json.loads(_read(folder / "receipt.json", profile["receipt_sha256"]))
    for name, digest in selection["input_sha256"].items():
        _read(folder.parent / name, digest)
    history = load_historical_profile(root)
    if (
        profile["admitted_operations"]
        or profile["release_authorized"]
        or profile["release_sha256"] is not None
        or selection["activation_enabled"]
        or selection["l3a_operations"]
        or receipt["decision"] != "NO_GO"
        or receipt["selection_sha256"] != profile["selection_sha256"]
        or history.research_sha256 != selection["research_sha256"]
        or history.research_sha256 != profile["research_sha256"]
    ):
        raise ValueError("incompatible research profile")
    decisions = _decisions(folder, receipt["packets"])
    if decisions.keys() != history.components.decisions.keys():
        raise ValueError("incomplete component coverage")
    for key, item in decisions.items():
        subject = history.components.decisions[key]
        if item.component_record != subject.source or item.role_hold != subject.reason:
            raise ValueError("wrong component reference")
    return TaxonomyCohortProfile(
        profile["version"],
        history.research_sha256,
        tuple(receipt["columns"]),
        decisions,
    )
