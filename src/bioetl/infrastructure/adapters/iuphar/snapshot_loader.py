"""Load pinned IUPHAR snapshots and offline candidates."""

from __future__ import annotations

from ._snapshot_payloads import parse_target_payloads as parse_target_payloads
from .snapshot_candidate_base_loader import (
    attach_official_hgnc as attach_official_hgnc,
)
from .snapshot_candidate_base_loader import (
    load_snapshot_manifest as load_snapshot_manifest,
)
from .snapshot_candidate_loader import (
    LoadedIupharCandidate as LoadedIupharCandidate,
)
from .snapshot_candidate_loader import (
    load_extended_candidate as load_extended_candidate,
)
from .snapshot_models import (
    OUTPUT_NAMES as OUTPUT_NAMES,
)
from .snapshot_models import (
    REQUIRED_ACCEPTANCE_CHECKS as REQUIRED_ACCEPTANCE_CHECKS,
)
from .snapshot_models import (
    LoadedIupharProfile as LoadedIupharProfile,
)
from .snapshot_models import (
    LoadedIupharSnapshot as LoadedIupharSnapshot,
)

__all__ = [
    "OUTPUT_NAMES",
    "REQUIRED_ACCEPTANCE_CHECKS",
    "LoadedIupharCandidate",
    "LoadedIupharProfile",
    "LoadedIupharSnapshot",
    "load_extended_candidate",
    "load_snapshot_manifest",
    "parse_target_payloads",
]
