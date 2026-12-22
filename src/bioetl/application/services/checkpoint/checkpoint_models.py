"""Checkpoint evidence and replay cursor models for application services."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

__all__ = ["CheckpointInfo", "FilteredResumeState", "filtered_checkpoint_digest"]


@dataclass(frozen=True, slots=True)
class CheckpointInfo:
    """Bounded checkpoint evidence exposed by application services."""

    pipeline_name: str
    run_id: str | None
    metadata: JsonDict


def filtered_checkpoint_digest(value: object) -> str:
    """Preserve the canonical encoding used by filtered checkpoints."""
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FilteredResumeState:
    """Verify the ordered prefix before continuing a ChEMBL ID stream.

    Keep only digests after the last checkpoint. The batch writer can confirm
    fewer rows than the adapter has yielded when extraction is interrupted.
    """

    def __init__(self, identity: str, offset: int, expected: str | None) -> None:
        self._identity = identity
        self._offset = offset
        self._prefix = identity
        self._position = 0
        self._digests: dict[int, str] = {}
        self._expected = expected
        if expected is not None:
            self._digests[offset] = expected

    @classmethod
    def restore(cls, identity: str, offset: int, saved: object) -> FilteredResumeState:
        """Validate checkpoint ownership before creating the per-run state."""
        if offset < 0:
            raise ValueError("Filtered checkpoint position must be non-negative")
        expected = None
        if offset:
            if (
                not isinstance(saved, dict)
                or saved.get("input_sha256") != identity
                or saved.get("confirmed") != offset
                or not isinstance(saved.get("prefix_sha256"), str)
            ):
                raise ValueError(
                    "Missing or incompatible filtered ID checkpoint. "
                    "Manual offsets cannot resume a filtered ID stream."
                )
            expected = saved["prefix_sha256"]
        return cls(identity, offset, expected)

    def checkpoint(self, confirmed: int) -> JsonDict:
        """Bind exactly the Bronze watermark, even during a failed replay."""
        prefix = self._digests[confirmed] if confirmed else self._identity
        self._digests = {
            n: value for n, value in self._digests.items() if n >= confirmed
        }
        return {
            "input_sha256": self._identity,
            "confirmed": confirmed,
            "prefix_sha256": prefix,
        }

    async def replay(
        self, records: AsyncIterator[JsonDict], offset: int
    ) -> AsyncIterator[JsonDict]:
        """Skip only verified output rows, preserving the adapter's total limit."""
        if offset != self._offset or self._position:
            raise ValueError("Filtered checkpoint does not match this extraction")
        async for record in records:
            self._prefix = filtered_checkpoint_digest((self._prefix, record))
            self._position += 1
            if self._position <= self._offset:
                if self._position == self._offset and self._prefix != self._expected:
                    raise ValueError("Filtered checkpoint prefix changed during replay")
                continue
            self._digests[self._position] = self._prefix
            yield record
        if self._position < self._offset:
            raise ValueError("Filtered checkpoint prefix is shorter than expected")
