"""Pinned ChEMBL release expectations for BioETL extractions.

BioETL extractions are qualified against ChEMBL 37. When the live
ChEMBL API moves to a newer release, the mismatch must be visible in
logs and extraction metadata before the data is accepted, instead of
silently changing data provenance.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from bioetl.infrastructure.adapters.chembl.constants import (
    CHEMBL_EXPECTED_RELEASE,
    CHEMBL_RELEASE_DOI,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bioetl.domain.ports import LoggerPort

__all__ = [
    "chembl_release_metadata",
    "log_chembl_release_mismatch",
    "normalize_chembl_release",
]

_RELEASE_NUMBER = re.compile(r"(?:chembl[ _]?)?([0-9]+)", re.IGNORECASE | re.ASCII)


def normalize_chembl_release(value: object) -> str | None:
    """Normalize a ChEMBL release label to the ``ChEMBL_NN`` form.

    Accepts ``"37"``, ``"ChEMBL 37"`` and ``"ChEMBL_37"``; returns None
    for unrelated text or a malformed release number.
    """
    if value is None:
        return None
    match = _RELEASE_NUMBER.fullmatch(str(value).strip())
    if match is None:
        return None
    return f"ChEMBL_{match.group(1)}"


def chembl_release_metadata(actual_release: object) -> dict[str, object]:
    """Build provenance fields comparing the observed release to the pin."""
    normalized = normalize_chembl_release(actual_release)
    return {
        "expected_chembl_release": CHEMBL_EXPECTED_RELEASE,
        "chembl_release_doi": CHEMBL_RELEASE_DOI,
        "actual_chembl_release": normalized,
        "chembl_release_mismatch": (
            normalized is not None and normalized != CHEMBL_EXPECTED_RELEASE
        ),
    }


def log_chembl_release_mismatch(
    *,
    status_payload: Mapping[str, object],
    provider_name: str,
    logger: LoggerPort,
) -> dict[str, object]:
    """Log a warning when the /status release differs from the pinned one."""
    metadata = chembl_release_metadata(status_payload.get("chembl_db_version"))
    if metadata["chembl_release_mismatch"]:
        logger.warning(
            "chembl_release_mismatch",
            provider=provider_name,
            expected_release=CHEMBL_EXPECTED_RELEASE,
            actual_release=metadata["actual_chembl_release"],
            release_doi=CHEMBL_RELEASE_DOI,
        )
    return metadata
