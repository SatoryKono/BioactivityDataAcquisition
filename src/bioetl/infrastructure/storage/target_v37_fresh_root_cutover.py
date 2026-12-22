"""Journalled fresh-root cutover and rollback for Target V37 (#14011)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import meteorjson as orjson

from bioetl.infrastructure.storage.atomic import atomic_write_bytes
from bioetl.infrastructure.storage.target_v37_fresh_root_baseline import (
    capture_baseline,
    require_candidate_matches_qualified_baseline,
    require_candidate_ready,
    require_disjoint_destinations,
    require_historical_rollback_matches_baseline,
    require_legacy_rollback_ready,
    require_release_pins,
    require_rollback_matches_baseline,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    ARTIFACT,
    INSTRUCTION_VERSION,
    SCHEMA_VERSION,
    V40_REHEARSAL_ARTIFACT,
    CutoverJournal,
    CutoverPhase,
    FreshRootBaseline,
)
from bioetl.infrastructure.storage.target_v40_fresh_root_rehearsal import (
    capture_v40_baseline,
    require_v40_binding,
    require_v40_same_cohort,
    validate_v40_roots,
)


def _journal_path(occurrence_root: Path) -> Path:
    return occurrence_root / "cutover-journal.json"


def _active_binding_path(occurrence_root: Path) -> Path:
    return occurrence_root / "active-deployment.json"


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    atomic_write_bytes(path, orjson.dumps(dict(payload), option=orjson.OPT_SORT_KEYS))


def _read_journal(occurrence_root: Path) -> CutoverJournal:
    path = _journal_path(occurrence_root)
    if not path.is_file():
        raise ValueError("cutover journal is missing")
    document = orjson.loads(path.read_bytes())
    if (
        not isinstance(document, dict)
        or document.get("artifact") not in {ARTIFACT, V40_REHEARSAL_ARTIFACT}
        or document.get("schema_version") not in (1, SCHEMA_VERSION)
    ):
        raise ValueError("cutover journal artifact mismatch")
    journal = cast(CutoverJournal, document)
    if journal["artifact"] == V40_REHEARSAL_ARTIFACT:
        _validate_v40_journal(journal, occurrence_root)
    return journal


def _validate_v40_journal(journal: CutoverJournal, occurrence: Path) -> None:
    if (
        journal.get("production_cutover") is not False
        or journal["schema_version"] != SCHEMA_VERSION
        or Path(journal["occurrence_root"]) != occurrence.resolve()
        or "rehearsal_workspace" not in journal
    ):
        raise ValueError("V40 recovery requires a qualification-only rehearsal journal")
    validate_v40_roots(
        Path(journal["rehearsal_workspace"]),
        occurrence,
        (
            Path(journal["legacy_config_root"]),
            Path(journal["legacy_data_root"]),
            Path(journal["candidate_config_root"]),
            Path(journal["candidate_data_root"]),
        ),
    )


def _publish_active(
    occurrence_root: Path,
    *,
    config_root: Path,
    data_root: Path,
    release_id: str,
    artifact: str = ARTIFACT,
) -> None:
    payload: dict[str, object] = {
        "artifact": artifact,
        "schema_version": SCHEMA_VERSION,
        "instruction_version": INSTRUCTION_VERSION,
        "release_id": release_id,
        "config_root": str(config_root.resolve()),
        "data_root": str(data_root.resolve()),
    }
    if artifact == V40_REHEARSAL_ARTIFACT:
        payload["production_cutover"] = False
    _write_json(_active_binding_path(occurrence_root), payload)


def _capture_mode_baseline(
    *,
    artifact: str,
    release_id: str,
    config_root: Path,
    data_root: Path,
    candidate: bool,
) -> FreshRootBaseline:
    if artifact == V40_REHEARSAL_ARTIFACT:
        return capture_v40_baseline(
            release_id=release_id,
            config_root=config_root,
            data_root=data_root,
            candidate=candidate,
        )
    return capture_baseline(
        release_id=release_id,
        config_root=config_root,
        data_root=data_root,
        candidate=candidate,
    )


def begin_cutover(
    *,
    occurrence_root: Path,
    release_id: str,
    legacy_config_root: Path,
    legacy_data_root: Path,
    candidate_config_root: Path,
    candidate_data_root: Path,
    qualified_candidate: Mapping[str, object],
    v40_rehearsal_workspace: Path | None = None,
) -> CutoverJournal:
    """Start a journalled fresh-root cutover rehearsal under one occurrence."""
    artifact = ARTIFACT
    if v40_rehearsal_workspace is not None:
        validate_v40_roots(
            v40_rehearsal_workspace,
            occurrence_root,
            (
                legacy_config_root,
                legacy_data_root,
                candidate_config_root,
                candidate_data_root,
            ),
        )
        artifact = V40_REHEARSAL_ARTIFACT
    for left, right in (
        (legacy_config_root, candidate_config_root),
        (legacy_data_root, candidate_data_root),
    ):
        if left.resolve().is_relative_to(
            right.resolve()
        ) or right.resolve().is_relative_to(left.resolve()):
            raise ValueError(
                "legacy and candidate configuration and data roots must be disjoint"
            )
    occurrence_root = occurrence_root.resolve()
    if any(
        occurrence_root.is_relative_to(root.resolve())
        for root in (legacy_config_root, candidate_config_root)
    ):
        raise ValueError("cutover occurrence must be outside both configuration roots")
    if _journal_path(occurrence_root).exists():
        raise ValueError("cutover occurrence already has a journal")
    legacy = _capture_mode_baseline(
        artifact=artifact,
        release_id=release_id,
        config_root=legacy_config_root,
        data_root=legacy_data_root,
        candidate=False,
    )
    candidate = _capture_mode_baseline(
        artifact=artifact,
        release_id=release_id,
        config_root=candidate_config_root,
        data_root=candidate_data_root,
        candidate=True,
    )
    require_legacy_rollback_ready(legacy)
    if artifact == ARTIFACT:
        require_candidate_ready(candidate)
    else:
        require_v40_same_cohort(legacy, candidate)
    require_release_pins(candidate)
    require_disjoint_destinations(legacy, candidate)
    require_candidate_matches_qualified_baseline(qualified_candidate, candidate)
    occurrence_root.mkdir(parents=True, exist_ok=True)
    journal: CutoverJournal = {
        "artifact": artifact,
        "schema_version": SCHEMA_VERSION,
        "instruction_version": INSTRUCTION_VERSION,
        "phase": "baseline",
        "release_id": release_id,
        "occurrence_root": str(occurrence_root),
        "legacy_config_root": str(legacy_config_root.resolve()),
        "legacy_data_root": str(legacy_data_root.resolve()),
        "candidate_config_root": str(candidate_config_root.resolve()),
        "candidate_data_root": str(candidate_data_root.resolve()),
        "active_config_root": str(legacy_config_root.resolve()),
        "active_data_root": str(legacy_data_root.resolve()),
        "legacy_baseline": legacy,
        "candidate_baseline": candidate,
        "writers_stopped": False,
    }
    if v40_rehearsal_workspace is not None:
        journal["rehearsal_workspace"] = str(v40_rehearsal_workspace.resolve())
        journal["production_cutover"] = False
    _write_json(_journal_path(occurrence_root), journal)
    _publish_active(
        occurrence_root,
        config_root=legacy_config_root,
        data_root=legacy_data_root,
        release_id=release_id,
        artifact=artifact,
    )
    return journal


def _capture_legacy_baseline(journal: CutoverJournal) -> FreshRootBaseline:
    return _capture_mode_baseline(
        artifact=journal["artifact"],
        release_id=journal["release_id"],
        config_root=Path(journal["legacy_config_root"]),
        data_root=Path(journal["legacy_data_root"]),
        candidate=False,
    )


def _capture_candidate_baseline(journal: CutoverJournal) -> FreshRootBaseline:
    baseline = _capture_mode_baseline(
        artifact=journal["artifact"],
        release_id=journal["release_id"],
        config_root=Path(journal["candidate_config_root"]),
        data_root=Path(journal["candidate_data_root"]),
        candidate=True,
    )
    if journal["artifact"] == ARTIFACT:
        require_candidate_ready(baseline)
    return baseline


def mark_writers_stopped(occurrence_root: Path) -> CutoverJournal:
    """Record writer quiescence and pin the rollback baseline on first stop."""
    journal = _read_journal(occurrence_root)
    if journal["phase"] == "writers_stopped":
        return journal
    if journal["phase"] != "baseline":
        raise ValueError("writers_stopped applies only before pointer switches")
    if journal["schema_version"] == SCHEMA_VERSION:
        legacy = _capture_legacy_baseline(journal)
        require_legacy_rollback_ready(legacy)
        require_disjoint_destinations(legacy, journal["candidate_baseline"])
        journal["legacy_baseline"] = legacy
    journal["writers_stopped"] = True
    journal["phase"] = "writers_stopped"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def switch_configuration(occurrence_root: Path) -> CutoverJournal:
    """Stage the configuration switch in the rehearsal journal."""
    journal = _read_journal(occurrence_root)
    if not journal["writers_stopped"]:
        raise ValueError("stop writers before switching configuration")
    if journal["phase"] not in {"writers_stopped", "switching_config"}:
        raise ValueError("configuration switch is out of order")
    if journal["schema_version"] != SCHEMA_VERSION:
        raise ValueError("start a new rehearsal with a qualified candidate baseline")
    journal["phase"] = "switching_config"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def switch_tables(occurrence_root: Path) -> CutoverJournal:
    """Publish both candidate roots together after verification, including on retry."""
    journal = _read_journal(occurrence_root)
    if journal["phase"] == "active":
        current = _capture_candidate_baseline(journal)
        require_candidate_matches_qualified_baseline(
            journal["candidate_baseline"], current
        )
        require_rollback_matches_baseline(
            journal["legacy_baseline"], _capture_legacy_baseline(journal)
        )
        binding = read_active_binding(occurrence_root)
        if journal["artifact"] == V40_REHEARSAL_ARTIFACT:
            require_v40_binding(binding, current)
        if (
            Path(str(binding["config_root"])).resolve()
            != Path(journal["candidate_config_root"]).resolve()
            or Path(str(binding["data_root"])).resolve()
            != Path(journal["candidate_data_root"]).resolve()
        ):
            raise ValueError("active table switch binding does not match the candidate")
        return journal
    if journal["phase"] not in {"switching_config", "switching_tables"}:
        raise ValueError("table switch requires the configuration switch first")
    if journal["schema_version"] != SCHEMA_VERSION:
        raise ValueError("start a new rehearsal with a qualified candidate baseline")
    current = _capture_candidate_baseline(journal)
    require_candidate_matches_qualified_baseline(journal["candidate_baseline"], current)
    require_rollback_matches_baseline(
        journal["legacy_baseline"], _capture_legacy_baseline(journal)
    )
    journal["phase"] = "switching_tables"
    journal["active_config_root"] = journal["candidate_config_root"]
    journal["active_data_root"] = journal["candidate_data_root"]
    _write_json(_journal_path(occurrence_root), journal)
    journal = _read_journal(occurrence_root)
    if journal["phase"] != "switching_tables":
        raise ValueError("table switch aborted before publish")
    _publish_active(
        occurrence_root,
        config_root=Path(journal["active_config_root"]),
        data_root=Path(journal["active_data_root"]),
        release_id=journal["release_id"],
        artifact=journal["artifact"],
    )
    journal = _read_journal(occurrence_root)
    if journal["phase"] != "switching_tables":
        raise ValueError("table switch interrupted before activation")
    journal["phase"] = "active"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def interrupt_cutover(occurrence_root: Path, *, after: CutoverPhase) -> CutoverJournal:
    """Record an operator interrupt between cutover steps for recovery drills."""
    journal = _read_journal(occurrence_root)
    if after not in {
        "switching_config",
        "switching_tables",
        "active",
        "rolling_back",
    }:
        raise ValueError("interrupt is only meaningful after a pointer step")
    if journal["phase"] != after:
        raise ValueError("interrupt after must match the current journal phase")
    journal["interrupted_after"] = after
    _write_json(_journal_path(occurrence_root), journal)
    return journal


_WRITE_ALLOWED_PHASES = frozenset({"baseline", "active", "rolled_back"})


def require_cutover_writes_aligned(occurrence_root: Path) -> dict[str, object]:
    """Block ordinary writes until the journal phase and active roots agree."""
    journal = _read_journal(occurrence_root)
    if journal["artifact"] == V40_REHEARSAL_ARTIFACT:
        raise ValueError("V40 rehearsal does not authorize ordinary writes")
    binding = read_active_binding(occurrence_root)
    journal_config = str(Path(journal["active_config_root"]).resolve())
    journal_data = str(Path(journal["active_data_root"]).resolve())
    binding_config = str(Path(str(binding["config_root"])).resolve())
    binding_data = str(Path(str(binding["data_root"])).resolve())
    aligned = journal_config == binding_config and journal_data == binding_data
    if journal["phase"] not in _WRITE_ALLOWED_PHASES or not aligned:
        raise ValueError(
            "ordinary writes blocked until cutover journal and active roots agree"
        )
    return {
        "aligned": True,
        "config_root": binding_config,
        "data_root": binding_data,
        "phase": journal["phase"],
    }


def rollback_cutover(occurrence_root: Path) -> CutoverJournal:
    """Restore legacy config and data roots from the journal without manual edits."""
    journal = _read_journal(occurrence_root)
    if not journal["writers_stopped"]:
        raise ValueError("stop writers before rollback")
    if journal["phase"] == "rolled_back":
        if journal["artifact"] == V40_REHEARSAL_ARTIFACT:
            require_rollback_matches_baseline(
                journal["legacy_baseline"], _capture_legacy_baseline(journal)
            )
            require_v40_binding(
                read_active_binding(occurrence_root), journal["legacy_baseline"]
            )
        return journal
    if journal["schema_version"] == 1:
        require_historical_rollback_matches_baseline(
            journal["legacy_baseline"], data_root=Path(journal["legacy_data_root"])
        )
    else:
        require_rollback_matches_baseline(
            journal["legacy_baseline"], _capture_legacy_baseline(journal)
        )
    journal["phase"] = "rolling_back"
    journal["active_config_root"] = journal["legacy_config_root"]
    journal["active_data_root"] = journal["legacy_data_root"]
    journal.pop("interrupted_after", None)
    _write_json(_journal_path(occurrence_root), journal)
    journal = _read_journal(occurrence_root)
    if journal["phase"] != "rolling_back":
        raise ValueError("rollback aborted before publish")
    _publish_active(
        occurrence_root,
        config_root=Path(journal["active_config_root"]),
        data_root=Path(journal["active_data_root"]),
        release_id=journal["release_id"],
        artifact=journal["artifact"],
    )
    journal = _read_journal(occurrence_root)
    if journal["phase"] != "rolling_back":
        raise ValueError("rollback interrupted before completion")
    if journal["artifact"] == V40_REHEARSAL_ARTIFACT:
        require_v40_binding(
            read_active_binding(occurrence_root), journal["legacy_baseline"]
        )
    journal["phase"] = "rolled_back"
    _write_json(_journal_path(occurrence_root), journal)
    return journal


def read_active_binding(occurrence_root: Path) -> dict[str, object]:
    """Return the published active deployment binding."""
    path = _active_binding_path(occurrence_root)
    if not path.is_file():
        raise ValueError("active deployment binding is missing")
    document = orjson.loads(path.read_bytes())
    if not isinstance(document, dict):
        raise ValueError("active deployment binding must be an object")
    return cast(dict[str, object], document)
