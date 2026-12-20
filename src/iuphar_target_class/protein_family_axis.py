"""Read reviewed family memberships without changing the classification.

Only the pinned, offline RF-214 sidecar is eligible. The release review binds
a direct provider observation and an explicit family/subfamily relationship
to each Gold component. A graph ancestor alone does not establish that role.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType

from .stage0.io import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class ProteinFamily:
    """Two independent sets of stable IDs and their source observation."""

    protein_family_ids: tuple[str, ...]
    protein_subfamily_ids: tuple[str, ...]
    source_record: int
    provider_payload_sha256: str


def _digest(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    return sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class FamilyScope:
    """Exact Gold readback key including form and original evidence digests."""

    target_id: str
    entity_id: str
    taxon: int
    component_id: int
    component_sha256: str
    subclass_evidence_sha256: str
    provider_target_id: str
    profile: str
    paths: tuple[tuple[str, ...], ...]

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> FamilyScope | None:
        """Read only direct memberships of matched targets."""
        if row.get("iuphar_match_status") != "matched":
            return None
        component = _digest(row.get("target_components"))
        evidence = _digest(row.get("target_subclass_evidence"))
        if not component or not evidence:
            return None
        try:
            paths = _paths(row)
            if not paths:
                return None
            return cls(
                str(row["target_id"]),
                str(row["entity_id"]),
                _integer(row["taxonomy_id"]),
                _integer(row["primary_component_id"]),
                component,
                evidence,
                str(row["iuphar_target_id"]),
                str(row["target_class_profile_sha256"]),
                paths,
            )
        except (KeyError, TypeError, ValueError):
            return None


def _paths(row: Mapping[str, object]) -> tuple[tuple[str, ...], ...]:
    raw_paths = json.loads(str(row["iuphar_family_paths"]))
    ids = json.loads(str(row["iuphar_family_ids"]))
    if not isinstance(ids, list) or not isinstance(raw_paths, list):
        return ()
    paths = []
    for path in raw_paths:
        nodes = path["root_to_leaf"]
        if not isinstance(nodes, list) or nodes[-1:] != [path["family_id"]]:
            return ()
        if not all(isinstance(node, str) for node in nodes):
            return ()
        paths.append(tuple(nodes))
    if sorted(ids) != sorted({path[-1] for path in paths}):
        return ()
    return tuple(sorted(paths))


def _integer(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("numeric key required")
    if value <= 0 or (isinstance(value, float) and not value.is_integer()):
        raise ValueError("invalid key")
    return int(value)


@dataclass(frozen=True, slots=True)
class ProteinFamilyIndex:
    """An immutable registry for qualification with no classification write path."""

    catalog: str
    _members: Mapping[FamilyScope, ProteinFamily]

    @classmethod
    def from_bytes(
        cls, content: bytes, *, expected_sha256: str, catalog: str
    ) -> ProteinFamilyIndex:
        """Require an independently pinned digest and the reviewed graph version."""
        if sha256(content).hexdigest() != expected_sha256:
            raise ValueError("family registry digest mismatch")
        data = json.loads(content)
        if data["version"] != "1.0.0" or data["catalog"] != catalog:
            raise ValueError("family registry version mismatch")
        members = {}
        for item in data["memberships"]:
            scope = FamilyScope(
                item["target_id"],
                item["entity_id"],
                int(item["taxon"]),
                int(item["component_id"]),
                item["component_sha256"],
                item["subclass_evidence_sha256"],
                item["provider_target_id"],
                data["gold"]["profile"],
                tuple(sorted(tuple(path) for path in item["paths"])),
            )
            if scope in members:
                raise ValueError("duplicate family binding")
            members[scope] = ProteinFamily(
                tuple(item["protein_family_ids"]),
                tuple(item["protein_subfamily_ids"]),
                item["source_record"],
                item["provider_payload_sha256"],
            )
        return cls(catalog, MappingProxyType(members))

    def lookup(
        self, scope: FamilyScope | None, *, payload: Mapping[str, object]
    ) -> ProteinFamily | None:
        """Verify the original provider observation before returning either axis."""
        if scope is None or (member := self._members.get(scope)) is None:
            return None
        digest = sha256(canonical_json_bytes(dict(payload))).hexdigest()
        if member.provider_payload_sha256 != digest:
            return None
        return member
