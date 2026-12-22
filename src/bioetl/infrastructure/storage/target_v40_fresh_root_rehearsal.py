"""Source-bound readback for a qualification-only V37 → V40 recovery drill."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import combinations
from pathlib import Path

from bioetl.domain.normalization.json import CanonicalJsonProfile, stable_json_hash
from bioetl.domain.normalization.target_candidate_policy import (
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_baseline import (
    _candidate_profile,
    _file_sha256,
    capture_baseline,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    COMPOSITE_GOLD_CONTRACT,
    REQUIRED_MARKER,
    STANDALONE_CONTRACT,
    V40_REHEARSAL_ARTIFACT,
    FreshRootBaseline,
)


def validate_v40_roots(
    workspace: Path, occurrence: Path, roots: tuple[Path, ...]
) -> None:
    """Keep every V40 rehearsal resource inside a dedicated local occurrence."""
    validate_rehearsal_paths(
        {str(index): path for index, path in enumerate(roots)},
        workspace=workspace,
        rehearsal_root=occurrence,
    )
    if any(
        not path.is_absolute() or ".." in path.parts or path != path.resolve()
        for path in roots
    ):
        raise ValueError("V40 rehearsal roots must be absolute and unredirected")
    if any(
        left.is_relative_to(right) or right.is_relative_to(left)
        for left, right in combinations(roots, 2)
    ):
        raise ValueError("V40 rehearsal roots must be disjoint")


def _candidate_admission(config_root: Path, baseline: FreshRootBaseline) -> str:
    admission = config_root / "reference/iuphar/candidate-v4/admission-v1.json"
    payload: list[bytes] = []
    _file_sha256(admission, payload_out=payload)
    policy = CandidatePolicy(payload[0])
    pins = baseline["release_pins"]
    if (
        policy.profile_sha256 != pins["profile_sha256"]
        or policy.snapshot_sha256 != pins["snapshot_manifest_sha256"]
        or policy.acceptance_sha256 != pins["acceptance_sha256"]
    ):
        raise ValueError("V40 qualification admission differs from the input profile")
    return CANDIDATE_SHA256


def _seal_tables(baseline: FreshRootBaseline, marker: str) -> None:
    for table in baseline["tables"]:
        if (
            not table["exists"]
            or not table.get("delta_table_id")
            or table["delta_version"] is None
            or table["delta_version"] < 0
            or not table.get("key_set_sha256")
            or not table["row_count"]
            or table["marker"] != marker
        ):
            raise ValueError(f"V40 rehearsal table not ready: {table['path']}")
        files = _tree_hashes(Path(table["path"]))
        table["content_sha256"] = stable_json_hash(
            files, profile=CanonicalJsonProfile.DOMAIN_STDLIB_V1
        )


def capture_v40_baseline(
    *, release_id: str, config_root: Path, data_root: Path, candidate: bool
) -> FreshRootBaseline:
    """Pin every legacy/candidate table and config without granting publication."""
    baseline = capture_baseline(
        release_id=release_id, config_root=config_root, data_root=data_root
    )
    standalone = "4.0.0" if candidate else STANDALONE_CONTRACT
    composite = "2.0.0" if candidate else COMPOSITE_GOLD_CONTRACT
    marker = EFFECTIVE_SUBCLASS_V4_VERSION if candidate else REQUIRED_MARKER
    profile, pins = _candidate_profile(
        config_root, standalone_contract=standalone, composite_contract=composite
    )
    baseline["artifact"] = V40_REHEARSAL_ARTIFACT
    baseline["standalone_contract"] = standalone
    baseline["composite_gold_contract"] = composite
    baseline["required_marker"] = marker
    baseline["legacy_marker"] = REQUIRED_MARKER
    baseline["profile_sha256"] = profile
    baseline["release_pins"] = pins
    if candidate:
        baseline["qualification_admission_sha256"] = _candidate_admission(
            config_root, baseline
        )
    _seal_tables(baseline, marker)
    return baseline


def require_v40_same_cohort(
    legacy: FreshRootBaseline, candidate: FreshRootBaseline
) -> None:
    """Require the same physical table key sets before testing pointer recovery."""
    for before, after in zip(legacy["tables"], candidate["tables"], strict=True):
        if (
            before["owner"],
            before["layer"],
            before["row_count"],
            before["key_set_sha256"],
        ) != (
            after["owner"],
            after["layer"],
            after["row_count"],
            after["key_set_sha256"],
        ):
            raise ValueError(
                "V40 recovery rehearsal requires the same four table cohorts"
            )


def require_v40_binding(
    binding: Mapping[str, object], expected: FreshRootBaseline
) -> None:
    """Check that a published pointer selects precisely the verified local root."""
    if (
        binding.get("artifact") != V40_REHEARSAL_ARTIFACT
        or binding.get("production_cutover") is not False
        or binding.get("config_root") != expected["config_root"]
        or binding.get("data_root") != expected["data_root"]
    ):
        raise ValueError("V40 rehearsal deployment binding differs from its baseline")
