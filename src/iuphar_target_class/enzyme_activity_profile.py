"""Offline RF-207 overlay on the reviewed RF-215 component profile.

This version has no authorizations to change a class, an EC or a subclass.
Each projection is bound to the whole reviewed selection of Gold fields.
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from .component_role_profile import ComponentRoleProfile, load_component_role_profile

_PROFILE = Path("reports/evidence/14828")
_COHORT = Path("reports/evidence/14827")
_PROFILE_SHA = "9770f04845bb0c2bd93da43b95691436e3bd25b967343a6381f736198dd122c7"  # pragma: allowlist secret
type Row = Mapping[str, object]


def _read(path: Path, digest: str) -> bytes:
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"activity checksum mismatch for {path.name}")
    return data


def _canonical(row: Row) -> bytes:
    return json.dumps(
        dict(row),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode()


@dataclass(frozen=True, slots=True)
class ActivityBinding:
    """Address a decision in one immutable source packet, excluding the CSV header."""

    packet: str
    position: int
    disposition: str
    reason: str
    affects: str
    gold_sha256: str


@dataclass(frozen=True, slots=True)
class ActivityProfile:
    """Read a pinned projection without promoting annotations into assignments."""

    version: str
    columns: tuple[str, ...]
    components: ComponentRoleProfile
    bindings: Mapping[str, ActivityBinding]

    def project(self, row: Row) -> tuple[Row, ActivityBinding]:
        """Require all reviewed fields, never pass unverified extensions downstream."""
        target = str(row.get("target_id"))
        if target not in self.bindings:
            raise ValueError("outside activity cohort")
        if row.keys() != set(self.columns):
            raise ValueError("unexpected activity fields")
        binding = self.bindings[target]
        result = self.components.project(row)
        if result.component_role_refs or binding.disposition not in {
            "HOLD",
            "PRESERVE",
        }:
            raise ValueError("unauthorized activity change")
        if sha256(_canonical(result.row)).hexdigest() != binding.gold_sha256:
            raise ValueError("activity projection mismatch")
        return MappingProxyType(dict(result.row)), binding

    def replay(self, rows: Iterable[Row]) -> dict[str, object]:
        """Prove exact coverage and byte equality in target order."""
        remaining = set(self.bindings)
        before, after = sha256(), sha256()
        outcomes: Counter[str] = Counter()
        for row in sorted(rows, key=lambda item: str(item["target_id"])):
            key = str(row["target_id"])
            if key not in remaining:
                raise ValueError("duplicate or foreign activity ID")
            remaining.remove(key)
            before.update(_canonical(row) + b"\n")
            projected, binding = self.project(row)
            after.update(_canonical(projected) + b"\n")
            outcomes[binding.disposition] += 1
        if remaining or before.digest() != after.digest():
            raise ValueError("incomplete or changed activity projection")
        return {
            "version": self.version,
            "profile_sha256": _PROFILE_SHA,
            "records": sum(outcomes.values()),
            "dispositions": dict(outcomes),
            "before_sha256": before.hexdigest(),
            "after_sha256": after.hexdigest(),
            "new_assignments": 0,
        }


def _load_bindings(
    folder: Path,
    packets: Mapping[str, str],
    anchors: Mapping[str, str],
    components: ComponentRoleProfile,
) -> dict[str, ActivityBinding]:
    bindings: dict[str, ActivityBinding] = {}
    for name, digest in packets.items():
        raw = _read(folder / name, digest)
        if not name.startswith("batch-"):
            continue
        for position, row in enumerate(
            csv.DictReader(io.StringIO(raw.decode(), newline="")), 1
        ):
            key = row["target_id"]
            if key in bindings or key not in anchors or not row["reason"]:
                raise ValueError("ambiguous activity decision")
            decision = components.decisions[key]
            (component,) = decision.components
            if (
                component.component_id,
                component.accession,
                component.description_sha256,
                decision.taxon,
            ) != (
                row["component_id"],
                row["accession"],
                row["description_sha256"],
                row["taxon"],
            ):
                raise ValueError("foreign activity component")
            bindings[key] = ActivityBinding(
                name,
                position,
                row["disposition"],
                row["reason"],
                row["affects"],
                anchors[key],
            )
    if bindings.keys() != anchors.keys():
        raise ValueError("incomplete activity cohort")
    return bindings


def load_activity_profile(root: Path) -> ActivityProfile:
    """Connect the #14827 decisions to the read-only component profile."""
    cfg = json.loads(_read(root / _PROFILE / "profile.json", _PROFILE_SHA))
    cohort = json.loads(_read(root / _COHORT / "manifest.json", cfg["cohort_sha256"]))
    anchors = json.loads(_read(root / _PROFILE / "anchors.json", cfg["anchors_sha256"]))
    components = load_component_role_profile(root)
    if (
        cfg["component_profile"] != components.version
        or cfg["gold_profile_sha256"] != components.base_profile_sha256
        or cfg["write_allowed"] is not False
        or cfg["accepted_changes"]
        or cohort["write_allowed"] is not False
        or cohort["accepted_for_14661"]
    ):
        raise ValueError("incompatible activity policy")
    bindings = _load_bindings(
        root / _COHORT, cohort["files_sha256_lf"], anchors, components
    )
    if Counter(b.disposition for b in bindings.values()) != cohort["decisions"]:
        raise ValueError("activity count mismatch")
    return ActivityProfile(
        cfg["version"], tuple(cfg["columns"]), components, MappingProxyType(bindings)
    )


def replay_gold(root: Path, gold: Path) -> dict[str, object]:
    """Reproduce the complete activity cohort from the immutable Gold v13 file."""
    from deltalake import DeltaTable

    profile = load_activity_profile(root)
    cfg = json.loads(_read(root / _PROFILE / "profile.json", _PROFILE_SHA))
    pin = json.loads(_read(root / _COHORT / "manifest.json", cfg["cohort_sha256"]))[
        "gold"
    ]
    table = DeltaTable(str(gold.resolve()), version=pin["version"])
    part = (gold / pin["file"]).resolve()
    if table.metadata().id != pin["delta_id"] or [
        Path(uri).resolve() for uri in table.file_uris()
    ] != [part]:
        raise ValueError("foreign activity snapshot")
    _read(part, pin["file_sha256"])
    rows = table.to_pyarrow_table(
        columns=list(profile.columns), filters=[("_is_current", "=", True)]
    ).to_pylist()
    keys = sorted(r["target_id"] for r in rows)
    if (
        len(keys) != pin["rows"]
        or sha256("".join(k + "\n" for k in keys).encode()).hexdigest()
        != pin["sorted_ids_lf"]
    ):
        raise ValueError("unexpected Gold membership")
    return profile.replay(row for row in rows if row["target_id"] in profile.bindings)
