"""Read-only TC-RF-215 component-role projection for the research profile.

Run python -m iuphar_target_class.component_role_profile --gold PATH.
Role evidence stays in the logical profile (ADR-068).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .csv_io import read_csv_records
from .review_sources import read_review_source

_PROFILE_DIGEST = "62d8b6a21a6ef85a6db4038acaddfce16df54a57cc8505082cd960cc223355d7"  # pragma: allowlist secret
_DIRECTORY = Path("reports/evidence/14830")
_PROFILE = Path("reports/evidence/14831/profile.json")
_GOLD_COLUMNS = (
    "target_id",
    "taxonomy_id",
    "target_components",
    "target_class_profile_sha256",
    "effective_class",
    "effective_subclasses",
    "iuphar_class",
    "iuphar_subclasses",
    "local_class",
    "local_subclasses",
    "target_subgroup",
    "target_subclass_evidence",
    "classification_evidence_refs",
    "ec_evidence",
    "_is_current",
)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verified(path: Path, digest: str) -> bytes:
    data = path.read_bytes()
    if _hash(data) != digest:
        raise ValueError(f"source checksum mismatch: {path.name}")
    return data


@dataclass(frozen=True, slots=True, order=True)
class Component:
    """A description fingerprints the source object and does not establish a form."""

    component_id: str
    accession: str
    description_sha256: str


@dataclass(frozen=True, slots=True)
class RoleReview:
    """One applicable versioned record, with evidence for each reviewed role."""

    target_id: str
    taxon: str
    component: Component
    form: str
    version: str
    reference: str
    roles: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Decision:
    """One target decision retains every component from the source record."""

    taxon: str
    components: tuple[Component, ...]
    stage: str
    source: str
    reason: str
    reviews: tuple[RoleReview, ...] = ()


@dataclass(frozen=True, slots=True)
class Projection:
    """The logical role axis travels alongside an unchanged physical row."""

    row: Mapping[str, object]
    decision: Decision
    component_role_refs: tuple[RoleReview, ...]


def _component_forms(value: object) -> dict[Component, str | None]:
    objects = json.loads(value) if isinstance(value, str) else value
    if isinstance(objects, dict):
        objects = [objects]
    if not isinstance(objects, list) or not objects:
        raise ValueError("missing component list")
    result: dict[Component, str | None] = {}
    for obj in objects:
        if not isinstance(obj, dict):
            raise ValueError("invalid component")
        description = obj.get("component_description")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("missing component description")
        accession = obj.get("accession")
        component_id = str(obj.get("component_id"))
        if (
            not isinstance(accession, str)
            or not accession.strip()
            or not component_id.isdecimal()
        ):
            raise ValueError("missing component identity")
        key = Component(component_id, accession, _hash(description.encode()))
        if key in result:
            raise ValueError("duplicate component")
        result[key] = obj.get("component_form")
    return result


def _approved_roles(
    target: str, decision: Decision, forms: Mapping[Component, str | None], version: str
) -> tuple[RoleReview, ...]:
    if not decision.reviews:
        if decision.reason == "ACCEPT_ROLE":
            raise ValueError("missing role evidence")
        return ()
    if decision.reason != "ACCEPT_ROLE":
        raise ValueError("withheld role")
    seen: set[Component] = set()
    for review in decision.reviews:
        if (
            review.target_id != target
            or review.taxon != decision.taxon
            or review.version != version
            or not review.form.strip()
            or forms.get(review.component) != review.form
            or review.component in seen
        ):
            raise ValueError("inapplicable component review")
        if (
            not review.reference.strip()
            or not review.roles
            or any(
                not role.strip() or not evidence.strip()
                for role, evidence in review.roles
            )
        ):
            raise ValueError("missing role evidence")
        seen.add(review.component)
    return decision.reviews


@dataclass(frozen=True, slots=True)
class ComponentRoleProfile:
    """Isolated research projection, with no production writer or schema change."""

    version: str
    base_profile_sha256: str
    decisions: Mapping[str, Decision]

    def project(self, row: Mapping[str, object]) -> Projection:
        """Match the complete source object before resolving any logical role."""
        target = str(row.get("target_id"))
        decision = self.decisions.get(target)
        if decision is None or decision.stage != "gold":
            raise ValueError("outside reviewed Gold cohort")
        if row.get("target_class_profile_sha256") != self.base_profile_sha256:
            raise ValueError("foreign profile")
        taxon = row.get("taxonomy_id")
        if isinstance(taxon, float) and taxon.is_integer():
            taxon = int(taxon)
        if row.get("component_role_ref") is not None:
            raise ValueError("unverified component role reference")
        forms = _component_forms(row.get("target_components"))
        if str(taxon) != decision.taxon or tuple(sorted(forms)) != decision.components:
            raise ValueError("subject mismatch")
        refs = _approved_roles(target, decision, forms, self.version)
        return Projection(dict(row), decision, refs)


def _load_decisions(root: Path, manifest: dict[str, Any]) -> dict[str, Decision]:
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for packet in manifest["packets"]:
        raw = _verified(root / _DIRECTORY / packet["file"], packet["sha256"])
        for row in read_csv_records(raw)[1]:
            row["source"] = f"{packet['file']}#{row['record']}"
            grouped[row["target_id"]].append(row)
    decisions = {}
    for target, group in grouped.items():
        first = group[0]
        components = tuple(
            sorted(
                Component(r["component_id"], r["accession"], r["description_sha256"])
                for r in group
                if r["component_id"]
            )
        )
        decisions[target] = Decision(
            first["taxon"], components, first["stage"], first["source"], first["reason"]
        )
    if Counter(d.reason for d in decisions.values()) != manifest["dispositions"]:
        raise ValueError("incomplete review")
    return decisions


def load_component_role_profile(root: Path) -> ComponentRoleProfile:
    """Bind the exact #14830 delivery. New approvals require a new profile version."""
    config = json.loads(_verified(root / _PROFILE, _PROFILE_DIGEST))
    raw = _verified(root / _DIRECTORY / "manifest.json", config["review_sha256"])
    manifest = json.loads(raw)
    for name, digest in manifest["source_sha256"].items():
        read_review_source(root, name, digest)
    if (
        manifest["decision"] != "WITHHOLD_ROLE"
        or manifest["unaccounted_ids"]
        or manifest["production_admitted"] is not False
        or config["review"] != manifest["protocol"]
        or config["base_profile_sha256"] != manifest["inputs"]["gold"]["profile_sha256"]
        or config["component_role_refs"]
        or config["production_admitted"] is not False
    ):
        raise ValueError("unapproved research profile")
    return ComponentRoleProfile(
        config["version"],
        config["base_profile_sha256"],
        MappingProxyType(_load_decisions(root, manifest)),
    )


def _line(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()


def connect_gold(
    profile: ComponentRoleProfile, rows: Iterable[Mapping[str, object]]
) -> dict[str, object]:
    """Require one unchanged physical projection for every reviewed Gold target."""
    expected = {key for key, d in profile.decisions.items() if d.stage == "gold"}
    before, after, bindings = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()
    reasons: Counter[str] = Counter()
    reviewed = 0
    for row in sorted(rows, key=lambda r: str(r["target_id"])):
        key = str(row["target_id"])
        if key not in expected or row.get("_is_current") is not True:
            raise ValueError("unexpected or repeated Gold target")
        expected.remove(key)
        before.update(_line(row))
        result = profile.project(row)
        after.update(_line(result.row))
        decision = result.decision
        reasons[decision.reason] += 1
        reviewed += bool(result.component_role_refs)
        bindings.update(_line([key, decision.source, decision.reason]))
    if expected or before.digest() != after.digest():
        raise ValueError("missing target or changed physical projection")
    return {
        "rows": sum(reasons.values()),
        "reviewed_role_targets": reviewed,
        "withheld": sum(reasons.values()) - reviewed,
        "reasons": dict(reasons),
        "ordered_bindings_sha256": bindings.hexdigest(),
        "before_sha256": before.hexdigest(),
        "after_sha256": after.hexdigest(),
    }


def verify_connection(root: Path, gold: Path) -> dict[str, object]:
    """Read the pinned Delta snapshot and produce a deterministic receipt in memory."""
    from deltalake import DeltaTable

    profile = load_component_role_profile(root)
    config = json.loads(_verified(root / _PROFILE, _PROFILE_DIGEST))
    snapshot = json.loads(
        _verified(root / _DIRECTORY / "manifest.json", config["review_sha256"])
    )["inputs"]["gold"]
    table = DeltaTable(str(gold.resolve()), version=snapshot["version"])
    if table.metadata().id != snapshot["delta_id"] or [
        Path(uri).resolve() for uri in table.file_uris()
    ] != [(gold / snapshot["file"]).resolve()]:
        raise ValueError("foreign Gold snapshot")
    _verified(gold / snapshot["file"], snapshot["file_sha256"])
    rows = table.to_pyarrow_table(columns=list(_GOLD_COLUMNS)).to_pylist()
    return {
        "issue": 14831,
        "research_profile": profile.version,
        "profile_sha256": _PROFILE_DIGEST,
        "review_sha256": config["review_sha256"],
        "input_targets": len(profile.decisions),
        "last_stage": dict(Counter(d.stage for d in profile.decisions.values())),
        "input_reasons": dict(Counter(d.reason for d in profile.decisions.values())),
        "gold": snapshot,
        "columns": list(_GOLD_COLUMNS),
        "projection": connect_gold(profile, rows),
        "production_admitted": False,
        "composite": "NOT_RUN",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    json.dump(
        verify_connection(Path.cwd(), parser.parse_args().gold),
        sys.stdout,
        indent=2,
        sort_keys=True,
    )
    sys.stdout.write("\n")
