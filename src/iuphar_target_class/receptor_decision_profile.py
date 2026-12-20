"""TC-RF-209 research projection over the sealed #14818 Gold v13 columns.

Supported observations describe a context. They confer neither a new subclass
nor a component/form review under ADR-068. Run with --gold to replay physical
Target rows, or --slice for the portable projection. Both emit JSON to stdout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)

from .csv_io import read_csv_records

_CONFIG = Path("reports/evidence/14819/profile.json")
_REVIEW = Path("reports/evidence/14818")
_DIGEST = "efb5d94013d3bdb14c06b2675ca75e5b5d3cb0af672217c19d0112bf99d7bf64"  # pragma: allowlist secret
type Record = Mapping[str, Any]
type Source = Mapping[str, str]
_CONTEXT = (
    "role",
    "recognition",
    "complex_and_signal",
    "alternative_or_limit",
    "accession",
    "taxon",
    "component_id",
    "source",
    "sections",
    "entry_version",
)


def _verified(path: Path, expected: str) -> bytes:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"source checksum mismatch: {path.name}")
    return raw


def _checked_csv(raw: bytes, sealed: Mapping[str, Record]) -> dict[str, Source]:
    """Require the same individual component, accession and taxon on both sides."""
    index: dict[str, Source] = {}
    for record in read_csv_records(raw)[1]:
        key = record["target_id"]
        row = sealed[key]
        if (
            key in index
            or int(record["component_id"]) != row["primary_component_id"]
            or int(record["taxon"]) != row["taxonomy_id"]
            or [record["accession"]] != json.loads(row["component_accessions"])
        ):
            raise ValueError("ambiguous or mismatched review subject")
        index[key] = MappingProxyType(record)
    return index


@dataclass(frozen=True, slots=True)
class Projection:
    """Preserve the input separately from the contextual finding and its limits."""

    row: Record
    source_ref: str
    role_verdict: str
    supported_context: Source | None
    refusal_reason: str
    class_gate: str


@dataclass(frozen=True, slots=True)
class ReceptorDecisionProfile:
    """No caller-supplied label or reference can extend the reviewed set."""

    version: str
    review_sha256: str
    gold: Record
    reference: Mapping[str, Record]
    decisions: Mapping[str, Source]
    controls: Mapping[str, Source]

    def validate(self, row: Record) -> None:
        """Check the complete projection, including identifiers and historical nulls."""
        key = row.get("target_id")
        expected = self.reference.get(key) if isinstance(key, str) else None
        if expected is None:
            raise ValueError("outside receptor review and controls")
        if row.keys() != expected.keys():
            raise ValueError("unexpected or missing Gold fields")
        if not valid_effective_subclasses(row, accepted=expected) or row != expected:
            raise ValueError(f"unverified Gold projection: {key}")

    def project(self, row: Record) -> Projection:
        """Attach only supported observations. Control-only rows cannot be projected."""
        self.validate(row)
        key = row["target_id"]
        decision = self.decisions.get(key)
        if decision is None:
            raise ValueError("control-only target")
        verdict = decision["role_verdict"]
        supported = verdict == "SUPPORT"
        return Projection(
            row=MappingProxyType(dict(row)),
            source_ref=f"reports/evidence/14818/decisions.csv#{key}",
            role_verdict=verdict,
            supported_context=MappingProxyType({k: decision[k] for k in _CONTEXT})
            if supported
            else None,
            refusal_reason="" if supported else decision["alternative_or_limit"],
            class_gate=decision["class_gate"],
        )


def load_receptor_profile(root: Path) -> ReceptorDecisionProfile:
    """Pin the policy, upstream evidence and all declared text sources."""
    policy = json.loads(_verified(root / _CONFIG, _DIGEST))
    folder = root / _REVIEW
    manifest = json.loads(_verified(folder / "manifest.json", policy["review_sha256"]))
    if (
        policy["production_admitted"] is not False
        or manifest["production_admitted"] is not False
        or any(
            policy[k]
            for k in ("class_changes", "subclass_changes", "component_role_refs")
        )
        or manifest["gold"]["profile_sha256"] != policy["base_profile_sha256"]
        or manifest["gold"]["version"] != policy["gold_version"]
        or any(manifest[k] != policy[k] for k in ("gtopdb", "uniprot", "scope"))
    ):
        raise ValueError("incompatible receptor review policy")
    for path, digest in manifest["sources_lf_sha256"].items():
        _verified(root / path, digest)
    files = {
        name: _verified(folder / name, digest)
        for name, digest in manifest["evidence_lf_sha256"].items()
    }
    gold = manifest["gold"]
    gold["projection_fields"] = tuple(gold["projection_fields"])
    sealed: dict[str, Record] = {}
    for line in files["gold-slice.jsonl"].splitlines():
        record = json.loads(line)
        key = record["target_id"]
        if (
            key in sealed
            or record.keys() != set(gold["projection_fields"])
            or record["target_class_profile_sha256"] != policy["base_profile_sha256"]
        ):
            raise ValueError("invalid reference projection")
        sealed[key] = MappingProxyType(record)
    decisions = _checked_csv(files["decisions.csv"], sealed)
    controls = _checked_csv(files["controls.csv"], sealed)
    if (
        decisions.keys() | controls.keys() != sealed.keys()
        or decisions.keys() & controls.keys()
        != set(manifest["cohorts"]["original"]["ids"])
        or Counter(r["role_verdict"] for r in decisions.values()) != policy["verdicts"]
        or Counter(r["batch"] for r in controls.values()) != policy["control_batches"]
        or any(r["production_admitted"] != "0" for r in decisions.values())
    ):
        raise ValueError("incomplete receptor decision or control coverage")
    return ReceptorDecisionProfile(
        policy["version"],
        policy["review_sha256"],
        MappingProxyType(gold),
        MappingProxyType(sealed),
        MappingProxyType(decisions),
        MappingProxyType(controls),
    )


def _decision_record(result: Projection, decision: Source) -> dict[str, object]:
    return {
        "review": result.source_ref,
        "cohort": decision["cohort"],
        "role_verdict": result.role_verdict,
        "supported_context": result.supported_context["role"]
        if result.supported_context is not None
        else None,
        "refusal_reason": result.refusal_reason,
        "class_gate": result.class_gate,
        "class": result.row["effective_class"],
        "subclasses": json.loads(result.row["effective_subclasses"]),
        "new_subclass_admission": "WITHHELD_NO_APPROVED_CHANGE",
    }


def _line(row: Record) -> bytes:
    return (
        json.dumps(dict(row), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode()


def connect_receptors(
    profile: ReceptorDecisionProfile, rows: Iterable[Record]
) -> dict[str, Any]:
    """Require complete membership and replay each substitution in memory."""
    pending = set(profile.reference)
    before, after = hashlib.sha256(), hashlib.sha256()
    decisions: dict[str, dict[str, object]] = {}
    controls: dict[str, dict[str, str]] = {}
    for row in sorted(rows, key=lambda r: str(r.get("target_id"))):
        key = row.get("target_id")
        if not isinstance(key, str) or key not in pending:
            raise ValueError("unexpected or duplicate target")
        pending.remove(key)
        before.update(_line(row))
        if key in profile.decisions:
            projected = profile.project(row)
            decisions[key] = _decision_record(projected, profile.decisions[key])
            after.update(_line(projected.row))
        else:
            profile.validate(row)
            after.update(_line(row))
        if key in profile.controls:
            probe = profile.controls[key]
            changed = dict(
                row, effective_subclasses=json.dumps([probe["substitution"]])
            )
            try:
                profile.validate(changed)
            except ValueError:
                controls[key] = {
                    "batch": probe["batch"],
                    "substitution": probe["substitution"],
                    "reason": "REJECTED_CHANGED_EFFECTIVE_SUBCLASSES",
                }
            else:
                raise ValueError(f"accepted unverified label: {key}")
    if pending or before.digest() != after.digest():
        raise ValueError("incomplete or modified Gold projection")
    return {
        "issue": 14819,
        "version": profile.version,
        "profile_sha256": _DIGEST,
        "review_sha256": profile.review_sha256,
        "base_profile_sha256": profile.gold["profile_sha256"],
        "checked_targets": len(profile.reference),
        "before_sha256": before.hexdigest(),
        "after_sha256": after.hexdigest(),
        "verdicts": dict(Counter(d["role_verdict"] for d in decisions.values())),
        "decisions": decisions,
        "rejected_controls": controls,
        "new_subclass_admissions": 0,
        "unaccounted_ids": sorted(pending),
        "production_admitted": False,
    }


def _read_gold(profile: ReceptorDecisionProfile, path: Path) -> list[Record]:
    from deltalake import DeltaTable

    pin = profile.gold
    table = DeltaTable(str(path.resolve()), version=pin["version"])
    part = (path / pin["active_file"]).resolve()
    if (
        table.version() != pin["version"]
        or table.metadata().id != pin["table_id"]
        or [Path(uri).resolve() for uri in table.file_uris()] != [part]
        or hashlib.sha256(part.read_bytes()).hexdigest() != pin["sha256"]
    ):
        raise ValueError("foreign Gold snapshot")
    columns = [*pin["projection_fields"], "_is_current"]
    records = table.to_pyarrow_table(columns=columns).to_pylist()
    current = [r for r in records if r.pop("_is_current") is True]
    if len(current) != pin["current_rows"] or len(
        {r["target_id"] for r in current}
    ) != len(current):
        raise ValueError("missing or duplicate current target")
    return [r for r in current if r["target_id"] in profile.reference]


def verify_connection(root: Path, gold: Path | None = None) -> dict[str, Any]:
    """Return a deterministic receipt from the pinned Delta table or portable slice."""
    profile = load_receptor_profile(root)
    rows = _read_gold(profile, gold) if gold is not None else profile.reference.values()
    return connect_receptors(profile, rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--gold", type=Path)
    source.add_argument("--slice", action="store_true")
    result = verify_connection(Path.cwd(), parser.parse_args().gold)
    text = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False)
    sys.stdout.buffer.write((text + "\n").encode())
