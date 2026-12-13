"""Effective configuration for parent-structure extraction (PARENT-06).

The execution config pairs the resolved policy with the pinned whitelist the
extraction may use. It exists only for an explicit opt-in, so a run without
the flag never loads the reference bundle and never imports a toolkit.
"""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog

__all__ = ["ParentExecutionConfig"]


@dataclass(frozen=True, slots=True)
class ParentExecutionConfig:
    """The effective parent policy with the pinned whitelist it may use."""

    policy: ParentStructurePolicy
    catalog: ParentFragmentCatalog
