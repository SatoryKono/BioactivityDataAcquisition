"""In-memory observations for an isolated composite target replay."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import polars as pl

from bioetl.domain.ports.target_classification import TargetClassificationInput
from bioetl.domain.types import JsonDict

_PIPELINE_COMPOSITE_TARGET = "composite_target"


@dataclass(frozen=True, slots=True)
class CompositeTargetReplaySnapshot:
    """In-memory observations from one completed target merge."""

    run_id: str
    started_at: str
    pre_classification: pl.DataFrame
    sealed_before_hash: pl.DataFrame
    classifier_inputs: tuple[TargetClassificationInput, ...]


class CompositeTargetReplayRecorder:
    """Collect one merge's observations, without proving their origin.

    This opt-in diagnostic is not an authenticated or persisted replay bundle,
    a candidate admission, or proof of a live run. The caller must separately
    bind the input snapshot, profile, implementation and persisted outputs.
    """

    def __init__(self, *, max_rows: int) -> None:
        if type(max_rows) is not int or max_rows < 1:
            raise ValueError("target replay capture requires a positive row limit")
        self._max_rows = max_rows
        self._begun = False
        self._committed = False
        self._deferred = False
        self._run_id = ""
        self._started_at = ""
        self._before: pl.DataFrame | None = None
        self._sealed: pl.DataFrame | None = None
        self._inputs: list[TargetClassificationInput] = []

    def _begin(self, frame: pl.DataFrame, run_id: str, started_at: str) -> None:
        if self._begun:
            raise ValueError("target replay capture is single-use")
        self._begun = True
        if len(frame) > self._max_rows:
            raise ValueError("target replay capture exceeds its row limit")
        self._run_id = run_id
        self._started_at = started_at
        self._before = frame.clone()

    def _record_input(self, row_id: str, business: JsonDict) -> None:
        self._inputs.append(TargetClassificationInput(row_id, business))

    def _record_sealed(self, frame: pl.DataFrame) -> None:
        if self._sealed is not None:
            raise ValueError("target replay capture already has a sealed frame")
        self._sealed = frame.clone()

    def _finish(self, run_id: str) -> None:
        self._committed = (
            run_id == self._run_id
            and self._before is not None
            and self._sealed is not None
            and bool(self._inputs)
        )

    def _abort(self) -> None:
        self._committed = False
        self._before = None
        self._sealed = None
        self._inputs.clear()

    def defer_snapshot(self) -> None:
        """Hold observations until an enclosing replay finishes its checks."""
        if self._begun or self._deferred:
            raise ValueError("target replay capture is single-use")
        self._deferred = True

    def release_snapshot(self) -> None:
        """Release a committed capture after the enclosing replay succeeds."""
        if not self._deferred or not self._committed:
            raise ValueError("target replay capture is incomplete")
        self._deferred = False

    def discard(self) -> None:
        """Permanently discard observations after an unsuccessful replay."""
        self._begun = True
        self._abort()

    def snapshot(self) -> CompositeTargetReplaySnapshot:
        """Return observations only after commit and any deferred release."""
        if (
            self._deferred
            or not self._committed
            or self._before is None
            or self._sealed is None
        ):
            raise ValueError("target replay capture is incomplete")
        return CompositeTargetReplaySnapshot(
            run_id=self._run_id,
            started_at=self._started_at,
            pre_classification=self._before.clone(),
            sealed_before_hash=self._sealed.clone(),
            classifier_inputs=tuple(self._inputs),
        )


@contextmanager
def capture_scope(
    capture: CompositeTargetReplayRecorder | None,
) -> Iterator[None]:
    """Defer/release/discard an optional capture around one replay attempt."""
    if capture is not None:
        capture.defer_snapshot()
    try:
        yield
        if capture is not None:
            capture.release_snapshot()
    except BaseException:
        if capture is not None:
            capture.discard()
        raise


def validate_capture_envelope(envelope: JsonDict, *, capture_enabled: bool) -> None:
    if capture_enabled and envelope["pipeline"] != _PIPELINE_COMPOSITE_TARGET:
        raise ValueError("target replay capture requires composite_target")


__all__ = [
    "CompositeTargetReplayRecorder",
    "CompositeTargetReplaySnapshot",
    "capture_scope",
    "validate_capture_envelope",
]
