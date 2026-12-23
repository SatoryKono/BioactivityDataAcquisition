"""Conservative release-scoped ChEMBL protein classification for Target V40."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from bioetl.domain.chembl.target_protein_classification import coerce_positive_int
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_PARENTS,
    PROTEIN_CLASS_SHA256,
)


def _canonical_positive_id(value: object) -> int | None:
    """Accept only exact positive integers and their canonical Silver text."""
    if type(value) not in (int, str):
        return None
    parsed = coerce_positive_int(value)
    return parsed if parsed is not None and str(parsed) == str(value) else None


def _has_trailing_path(record: Mapping[str, object], level: int) -> bool:
    return any(
        record.get(f"l{deeper}_{field}") is not None
        for deeper in range(level, 6)
        for field in ("id", "name")
    )


@dataclass(frozen=True, slots=True)
class ProteinClassHit:
    parent: str
    label: str
    class_id: int
    level: int
    source_hash: str


@dataclass(frozen=True, slots=True)
class ProteinClassCatalog:
    nodes: Mapping[str, Mapping[str, object]]

    @classmethod
    def load(cls, raw: bytes) -> ProteinClassCatalog:
        data = raw.replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != PROTEIN_CLASS_SHA256:
            raise ValueError("Unrecognized ChEMBL protein class catalog")
        document = json.loads(data)
        if document.get("release") != "ChEMBL_37" or len(document["nodes"]) != 905:
            raise ValueError("Unexpected ChEMBL protein class source release")
        nodes = document["nodes"]
        for node in nodes.values():
            assignment = node["assignment"]
            if (
                assignment is not None
                and CASCADE_PARENTS.get(assignment[1]) != assignment[0]
            ):
                raise ValueError("Protein class label outside candidate vocabulary")
        return cls(
            MappingProxyType(
                {
                    key: MappingProxyType(
                        {
                            **node,
                            "assignment": tuple(node["assignment"])
                            if node["assignment"] is not None
                            else None,
                        }
                    )
                    for key, node in nodes.items()
                }
            )
        )

    def _leaf(self, record: Mapping[str, object]) -> Mapping[str, object] | None:
        parent_id = 0
        leaf = None
        for level in range(1, 6):
            raw = record.get(f"l{level}_id")
            if raw is None:
                if _has_trailing_path(record, level):
                    return None
                break
            key = _canonical_positive_id(raw)
            if key is None:
                return None
            leaf = self.nodes.get(str(key))
            if leaf is None or (leaf["parent_id"], leaf["level"], leaf["name"]) != (
                parent_id,
                level,
                record.get(f"l{level}_name"),
            ):
                return None
            parent_id = key
        return (
            leaf
            if leaf is not None
            and leaf["id"] == _canonical_positive_id(record.get("leaf_id"))
            else None
        )

    def _hit(
        self, record: Mapping[str, object], parent: str, source_hash: str
    ) -> ProteinClassHit | None:
        leaf = self._leaf(record)
        if leaf is None:
            return None
        assignment = leaf.get("assignment")
        if not isinstance(assignment, tuple) or (parent and assignment[0] != parent):
            return None
        anchor = self.nodes[str(leaf["anchor_id"])]
        return ProteinClassHit(
            str(assignment[0]),
            str(assignment[1]),
            int(str(anchor["id"])),
            int(str(anchor["level"])),
            source_hash,
        )

    def resolve(
        self, row: Mapping[str, object], scope: Mapping[str, str]
    ) -> ProteinClassHit | None:
        observations = row.get("candidate_protein_classifications")
        if (
            not isinstance(observations, dict)
            or observations.get("release") != "ChEMBL_37"
            or observations.get("target_id") != scope["target_id"]
        ):
            return None
        source_hash = observations.get("source_hash")
        records = observations.get("classifications")
        if (
            not isinstance(source_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", source_hash) is None
            or not isinstance(records, list)
            or not records
        ):
            return None
        hits: list[ProteinClassHit] = []
        for record in records:
            if not isinstance(record, dict):
                return None
            component_id = _canonical_positive_id(record.get("component_id"))
            if (
                record.get("classification_status") != "resolved"
                or record.get("chembl_release", observations["release"]) != "ChEMBL_37"
                or component_id is None
                or str(component_id) != scope["component_id"]
            ):
                return None
            hit = self._hit(record, str(row.get("effective_class") or ""), source_hash)
            if hit is None:
                return None
            hits.append(hit)
        if len({(h.parent, h.label) for h in hits}) != 1:
            return None
        return min(hits, key=lambda h: (-h.level, h.class_id))
