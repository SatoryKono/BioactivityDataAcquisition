"""Identity bound to one physical merged Delta transaction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


def _require_path_text(uri: object) -> str:
    if isinstance(uri, str) and uri:
        return uri
    raise ValueError("merged transaction target must be a canonical local path")


def _validate_target_uri(uri: str) -> None:
    text = _require_path_text(uri)
    path = Path(text)
    if path.is_absolute() and str(path) == text and ".." not in path.parts:
        return
    raise ValueError("merged transaction target must be a canonical local path")


def _validate_table_name(name: str) -> None:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("merged transaction table names are required")


@dataclass(frozen=True, slots=True)
class MergedTransactionTargets:
    """Canonical local physical paths and logical names for a merged write."""

    silver_uri: str
    gold_uri: str
    silver_table: str
    gold_table: str

    def __post_init__(self) -> None:
        for uri in (self.silver_uri, self.gold_uri):
            _validate_target_uri(uri)
        if Path(self.silver_uri) == Path(self.gold_uri):
            raise ValueError("merged transaction targets must be distinct")
        for name in (self.silver_table, self.gold_table):
            _validate_table_name(name)


@dataclass(frozen=True, slots=True)
class MergedTransactionIdentity:
    """Identity of the sealed evidence associated with merged writes."""

    run_id: str
    attempt_id: str
    seal_digest: str


@dataclass(frozen=True, slots=True)
class MergedTransactionMetadata:
    """Immutable identity of the evidence seal and its intended target."""

    run_id: str
    attempt_id: str
    seal_digest: str
    layer: Literal["silver", "gold"]
    table: str
