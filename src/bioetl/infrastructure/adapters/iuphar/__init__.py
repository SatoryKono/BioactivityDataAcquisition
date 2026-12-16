"""Offline IUPHAR adapter; loading and artifact publication are explicit.

The adapter is offline by design (local snapshot classification, no HTTP),
so it needs no entry in `configs/providers/` transport configs and no VCR
cassette family. The reusable classification core lives in the standalone
`src/iuphar_target_class` package (see its `__init__` docstring, TC-14);
this package is the BioETL-side bridge (Gold contracts 3.7.0/4.0.0,
ADR-065/ADR-066). Closes #14474.
"""

from __future__ import annotations

from ._extended_candidate import (
    _validate_profile as validate_isolated_candidate_profile,
)
from ._extended_qualification import load_isolated_extended_qualification
from ._manifest import decode_json
from .acceptance_receipt import (
    load_profile,
    shadow_adapter_contract,
    validate_acceptance_receipt,
)
from .adapter import IupharTargetClassificationAdapter
from .evidence_store import (
    LocalTargetClassificationEvidenceStore,
    TargetClassificationEvidenceInspection,
)
from .isolated_candidate_bundle import (
    load_isolated_candidate_bundle,
    write_isolated_candidate_bundle,
)
from .snapshot_loader import (
    LoadedIupharCandidate,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
    load_extended_candidate,
    load_snapshot_manifest,
    parse_target_payloads,
)

__all__ = [
    "IupharTargetClassificationAdapter",
    "LoadedIupharCandidate",
    "LoadedIupharProfile",
    "LoadedIupharSnapshot",
    "LocalTargetClassificationEvidenceStore",
    "TargetClassificationEvidenceInspection",
    "decode_json",
    "load_extended_candidate",
    "load_isolated_candidate_bundle",
    "load_isolated_extended_qualification",
    "load_profile",
    "load_snapshot_manifest",
    "parse_target_payloads",
    "shadow_adapter_contract",
    "validate_acceptance_receipt",
    "validate_isolated_candidate_profile",
    "write_isolated_candidate_bundle",
]
