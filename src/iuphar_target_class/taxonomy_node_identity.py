"""Stable taxonomy node identifiers independent of display names.

Official GtoPdb family IDs stay literal. Local, auxiliary and composite keys
live in separate namespaces so a local node cannot collide with an official ID.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

GRAPH_VERSION = "2026.3.1"
CATALOG_VERSION = (
    "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7"
)
REGISTRY_SCHEMA = "taxonomy-node-registry/v1"
SUPPORTED_GRAPH_VERSIONS = frozenset({GRAPH_VERSION})

NS_OFFICIAL = "gtopdb.family"
NS_AUX = "iuphar.family.aux"
NS_COMPOSITE = "iuphar.family.composite"
NS_LOCAL = "bioetl.local"
ALLOWED_NAMESPACES = frozenset({NS_OFFICIAL, NS_AUX, NS_COMPOSITE, NS_LOCAL})

DIMENSION_FAMILY = "family"
DIMENSION_CATALOG = "catalog_label"
DIMENSION_LOCAL = "local_label"

AUX_ONLY_IDS = frozenset({"971", "1032", "1058", "1084"})
UNNAMED_OFFICIAL_IDS = frozenset({"1132", "1134"})
UNLABELED_BRANCH_863 = frozenset({"1118", "1119"})

_OFFICIAL_NATIVE = re.compile(r"^[1-9]\d*$", re.ASCII)
_COMPOSITE_NATIVE = re.compile(r"^\d+-\d+$", re.ASCII)
_LOCAL_NATIVE = re.compile(r"^(local|synthetic|legacy):[A-Za-z0-9._:-]+$")
_STABLE = re.compile(
    r"^(gtopdb\.family|iuphar\.family\.aux|iuphar\.family\.composite|bioetl\.local):.+$"
)


class TaxonomyIdentityError(ValueError):
    """Raised when a taxonomy identifier or graph invariant is rejected."""


@dataclass(frozen=True, slots=True)
class StableNodeId:
    """Namespaced identity of one taxonomy node."""

    namespace: str
    native_id: str

    @property
    def stable_id(self) -> str:
        return f"{self.namespace}:{self.native_id}"


def official_id(native_id: str | int) -> StableNodeId:
    """Keep the official GtoPdb family ID literal inside its namespace."""
    native = str(native_id)
    if not _OFFICIAL_NATIVE.fullmatch(native):
        raise TaxonomyIdentityError(f"official native id is not literal: {native_id!r}")
    return StableNodeId(NS_OFFICIAL, native)


def aux_id(native_id: str) -> StableNodeId:
    """Auxiliary-only catalog key. Never promoted to an official family ID."""
    if native_id not in AUX_ONLY_IDS:
        raise TaxonomyIdentityError(f"aux native id is not pinned: {native_id!r}")
    return StableNodeId(NS_AUX, native_id)


def composite_id(native_id: str) -> StableNodeId:
    """Composite auxiliary key kept outside the official family graph."""
    if not _COMPOSITE_NATIVE.fullmatch(native_id):
        raise TaxonomyIdentityError(f"composite native id is invalid: {native_id!r}")
    return StableNodeId(NS_COMPOSITE, native_id)


def local_id(native_id: str) -> StableNodeId:
    """Local identifier that cannot reuse a bare official numeric ID."""
    if not _LOCAL_NATIVE.fullmatch(native_id):
        raise TaxonomyIdentityError(f"local native id is invalid: {native_id!r}")
    if native_id.split(":", 1)[-1].isdigit():
        raise TaxonomyIdentityError(
            f"local id collides with official numeric form: {native_id!r}"
        )
    return StableNodeId(NS_LOCAL, native_id)


def parse_stable_id(value: str) -> StableNodeId:
    """Parse a namespaced stable identifier."""
    if not _STABLE.fullmatch(value):
        raise TaxonomyIdentityError(f"stable id is not namespaced: {value!r}")
    namespace, native = value.split(":", 1)
    if namespace == NS_OFFICIAL:
        return official_id(native)
    if namespace == NS_AUX:
        return aux_id(native)
    if namespace == NS_COMPOSITE:
        return composite_id(native)
    return local_id(native)


def reject_name_derived_id(native_id: str, display_name: str | None) -> None:
    """Identity must not be computed from the display name."""
    if not display_name:
        return
    slug = re.sub(r"[^a-z0-9]+", "-", display_name.casefold()).strip("-")
    if native_id.casefold() in {display_name.casefold(), slug}:
        raise TaxonomyIdentityError(
            f"identifier depends on display name: {native_id!r}"
        )


def require_supported_version(graph_version: str) -> str:
    """Reject an unsupported or substituted graph version."""
    if graph_version not in SUPPORTED_GRAPH_VERSIONS:
        raise TaxonomyIdentityError(f"unsupported graph version: {graph_version!r}")
    return graph_version
