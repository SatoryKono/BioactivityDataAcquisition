"""Scope independently authorized decisions and physical projection seals."""

from __future__ import annotations

from _thread import LockType
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from types import MappingProxyType

from bioetl.domain.normalization.target_owner_scope import ScopeAuthorization
from bioetl.domain.normalization.target_working_subclass_sync import (
    _QUALIFIED,
    owner_seal_fields,
)

type Row = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class OwnerAuthorization:
    """A review decision and write gate bound to immutable release bytes."""

    decision_id: str
    verdict: str
    evidence_sha256: str
    review_sha256: str
    write_sha256: str
    roles: frozenset[str]
    formal_verdict: str = "APPROVED"
    reason: str = ""
    reason_source_field: str = ""
    supersedes: str = ""
    source_evidence_sha256: str = ""
    historical_reason: str = ""
    signed_verdicts: Mapping[str, str] = field(default_factory=dict)
    reconciliation_reason: str = ""
    reviewer_kind: str = "human-formal-independent"
    ai_scientific_verdicts: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OwnerQualification:
    """Bind one admitted release to guarded replay and per-layer audit records."""

    authorizations: Mapping[str, OwnerAuthorization]
    scope_authorizations: Mapping[str, ScopeAuthorization] = field(default_factory=dict)
    sealed: dict[str, dict[str, Row]] = field(default_factory=dict)
    dispositions: dict[str, dict[str, dict[str, object]]] = field(default_factory=dict)
    scope_dispositions: dict[str, dict[str, dict[str, object]]] = field(
        default_factory=dict
    )
    _finalized: dict[str, set[str]] = field(default_factory=dict, repr=False)
    _lock: LockType = field(default_factory=Lock, repr=False)

    def record(
        self, layers: tuple[str, ...], target: str, disposition: dict[str, object]
    ) -> None:
        """Retain the signed rationale and actual outcome for every visited ID."""
        self._record(self.dispositions, layers, target, disposition)

    def record_scope(
        self, layers: tuple[str, ...], target: str, disposition: dict[str, object]
    ) -> None:
        """Keep a versioned scope outcome separate from historical owner decisions."""
        self._record(self.scope_dispositions, layers, target, disposition)

    def _record(
        self,
        destination: dict[str, dict[str, dict[str, object]]],
        layers: tuple[str, ...],
        target: str,
        disposition: dict[str, object],
    ) -> None:
        with self._lock:
            for layer in layers:
                records = destination.setdefault(layer, {})
                if records.get(target, disposition) != disposition:
                    raise ValueError(
                        "Owner disposition changed during qualification replay"
                    )
                records[target] = deepcopy(disposition)

    def seal(self, layers: tuple[str, ...], target: str, row: Row) -> None:
        """Register exactly one immutable projection per target and physical layer."""
        projection = owner_seal_fields(row)
        with self._lock:
            for layer in layers:
                if target in self._finalized.get(layer, ()):
                    continue
                rows = self.sealed.setdefault(layer, {})
                expected = rows.get(target)
                if expected is not None and expected != projection:
                    raise ValueError(
                        "Owner projection changed during qualification replay"
                    )
                rows[target] = MappingProxyType(deepcopy(projection))

    def publish_final(self, layers: tuple[str, ...], target: str, row: Row) -> None:
        """Seal the write projection after cascade and keep later replay identical."""
        projection = owner_seal_fields(row)
        with self._lock:
            for layer in layers:
                rows = self.sealed.setdefault(layer, {})
                finalized = self._finalized.setdefault(layer, set())
                expected = rows.get(target)
                if target in finalized and expected != projection:
                    raise ValueError(
                        "Owner projection changed during qualification replay"
                    )
                rows[target] = MappingProxyType(deepcopy(projection))
                finalized.add(target)


_ACTIVE: ContextVar[OwnerQualification | None] = ContextVar(
    "owner_qualification", default=None
)


@contextmanager
def _owner_qualification_rows(
    authorizations: Mapping[str, OwnerAuthorization],
    scope_authorizations: Mapping[str, ScopeAuthorization] | None = None,
) -> Iterator[OwnerQualification]:
    """Bind verified release rows for the full replay, validation and write scope."""
    scope = OwnerQualification(
        MappingProxyType(dict(authorizations)),
        MappingProxyType(dict(scope_authorizations or {})),
    )
    token = _ACTIVE.set(scope)
    sealed_token = _QUALIFIED.set(scope.sealed)
    try:
        yield scope
    finally:
        _QUALIFIED.reset(sealed_token)
        _ACTIVE.reset(token)
