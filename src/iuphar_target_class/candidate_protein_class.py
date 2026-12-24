"""Conservative release-scoped ChEMBL protein classification for Target V40."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_PARENTS,
    PROTEIN_CLASS_SHA256,
)

# fmt: off
PROTEIN_CLASS_L1_L5_SHA256 = (
    "1dc4f95f5e6fa97494e2c0258279b26614ff710e14ee098cbea3d2bb08e00a1c"  # pragma: allowlist secret
)
# fmt: on


def positive_class_id(value: object) -> int | None:
    """Accept Silver text IDs and frozen integer IDs without bool coercion."""
    if type(value) is int:
        return value if value > 0 else None
    if type(value) is str and value.strip().isdigit():
        number = int(value.strip())
        return number if number > 0 else None
    return None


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

    def projected_levels(
        self, node: Mapping[str, object]
    ) -> dict[str, int | str | None]:
        """Project one catalog node onto the Composite L1–L5 hierarchy."""
        path: list[Mapping[str, object]] = []
        current: Mapping[str, object] | None = node
        while current is not None and int(str(current["level"])) >= 1:
            path.append(current)
            parent_id = current.get("parent_id")
            current = (
                self.nodes.get(str(parent_id))
                if isinstance(parent_id, int) and parent_id > 0
                else None
            )
        rooted = list(reversed(path))
        projected: dict[str, int | str | None] = {
            **{f"l{level}_id": None for level in range(1, 6)},
            **{f"l{level}_name": None for level in range(1, 6)},
        }
        for item in rooted:
            level = int(str(item["level"]))
            if 1 <= level <= 5:
                projected[f"l{level}_id"] = int(str(item["id"]))
                projected[f"l{level}_name"] = str(item["name"])
        return projected

    def mapping_rows(self) -> list[dict[str, object]]:
        """Return the versioned l1–l5 mapping rows derived from this catalog."""
        rows: list[dict[str, object]] = []
        for key in sorted(self.nodes, key=lambda item: int(item)):
            node = self.nodes[key]
            assignment = node.get("assignment")
            pair = assignment if isinstance(assignment, tuple) else None
            rows.append(
                {
                    "protein_class_id": node["id"],
                    "level": node["level"],
                    "name": node["name"],
                    "parent_id": node["parent_id"],
                    "anchor_id": node["anchor_id"],
                    "status": node["status"],
                    "effective_class": None if pair is None else pair[0],
                    "target_working_subclass": None if pair is None else pair[1],
                    **self.projected_levels(node),
                }
            )
        return rows

    def _descends(self, node_id: int, ancestor_id: int) -> bool:
        seen: set[int] = set()
        current = node_id
        while current and current not in seen:
            seen.add(current)
            node = self.nodes.get(str(current))
            if node is None:
                return False
            parent = node.get("parent_id")
            if parent == ancestor_id:
                return True
            if not isinstance(parent, int) or parent <= 0:
                return False
            current = parent
        return False

    def _projected_leaf(
        self, record: Mapping[str, object]
    ) -> Mapping[str, object] | None:
        parent_id = 0
        leaf = None
        for level in range(1, 6):
            raw = record.get(f"l{level}_id")
            if raw is None:
                deeper = any(
                    record.get(f"l{item}_id") is not None
                    for item in range(level + 1, 6)
                )
                return None if deeper else leaf
            key = positive_class_id(raw)
            leaf = None if key is None else self.nodes.get(str(key))
            if (
                key is None
                or leaf is None
                or (leaf["parent_id"], leaf["level"], leaf["name"])
                != (
                    parent_id,
                    level,
                    record.get(f"l{level}_name"),
                )
            ):
                return None
            parent_id = key
        return leaf

    def _leaf(self, record: Mapping[str, object]) -> Mapping[str, object] | None:
        projected = self._projected_leaf(record)
        leaf_id = positive_class_id(record.get("leaf_id"))
        true_leaf = None if leaf_id is None else self.nodes.get(str(leaf_id))
        if projected is None or true_leaf is None or leaf_id is None:
            return None
        projected_id = positive_class_id(projected.get("id"))
        if projected_id == leaf_id:
            return projected
        true_level = true_leaf.get("level")
        if (
            type(true_level) is int
            and true_level > 5
            and projected_id is not None
            and self._descends(leaf_id, projected_id)
        ):
            return true_leaf
        return None

    def _hit(
        self, record: Mapping[str, object], parent: str, source_hash: str
    ) -> ProteinClassHit | None:
        leaf = self._leaf(record)
        if leaf is None:
            return None
        assignment = leaf.get("assignment")
        if not isinstance(assignment, tuple) or (parent and assignment[0] != parent):
            return None
        anchor = self.nodes.get(str(leaf.get("anchor_id")))
        if anchor is None:
            return None
        level = positive_class_id(anchor.get("level"))
        class_id = positive_class_id(anchor.get("id"))
        if level is None or class_id is None or level > 5:
            return None
        return ProteinClassHit(
            str(assignment[0]),
            str(assignment[1]),
            class_id,
            level,
            source_hash,
        )

    def _bound_records(
        self, observations: object, scope: Mapping[str, str]
    ) -> tuple[str, Sequence[object]] | None:
        if not isinstance(observations, Mapping):
            return None
        source_hash = observations.get("source_hash")
        records = observations.get("classifications")
        if (
            observations.get("release") != "ChEMBL_37"
            or observations.get("target_id") != scope["target_id"]
            or not isinstance(source_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", source_hash) is None
            or not isinstance(records, Sequence)
            or isinstance(records, (str, bytes))
            or not records
        ):
            return None
        return source_hash, records

    def resolve(
        self, row: Mapping[str, object], scope: Mapping[str, str]
    ) -> ProteinClassHit | None:
        bound = self._bound_records(row.get("candidate_protein_classifications"), scope)
        if bound is None:
            return None
        source_hash, records = bound
        hits: list[ProteinClassHit] = []
        parent = str(row.get("effective_class") or "")
        for record in records:
            if (
                not isinstance(record, Mapping)
                or record.get("classification_status") != "resolved"
                or str(record.get("component_id")) != scope["component_id"]
            ):
                return None
            hit = self._hit(record, parent, source_hash)
            if hit is None:
                return None
            hits.append(hit)
        if len({(hit.parent, hit.label) for hit in hits}) != 1:
            return None
        return min(hits, key=lambda hit: (-hit.level, hit.class_id))


def load_l1_l5_mapping_table(raw: bytes) -> dict[str, object]:
    """Load the pinned l1–l5 mapping table used by Composite enrichment."""
    data = raw.replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != PROTEIN_CLASS_L1_L5_SHA256:
        raise ValueError("Unrecognized ChEMBL protein class L1-L5 mapping table")
    loaded = json.loads(data)
    if not isinstance(loaded, dict):
        raise ValueError("Unexpected ChEMBL protein class L1-L5 mapping table")
    document: dict[str, object] = loaded
    rows = document.get("rows")
    if (
        document.get("version") != "chembl-protein-class-l1-l5-v1"
        or document.get("release") != "ChEMBL_37"
        or document.get("catalog_sha256") != PROTEIN_CLASS_SHA256
        or document.get("levels") != [1, 2, 3, 4, 5]
        or not isinstance(rows, list)
        or len(rows) != 905
    ):
        raise ValueError("Unexpected ChEMBL protein class L1-L5 mapping table")
    return document
