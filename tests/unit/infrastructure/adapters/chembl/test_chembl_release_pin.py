"""Pin ChEMBL 37: release metadata, mismatch flag and health-probe warning."""

from __future__ import annotations

from typing import Any

import pytest

from bioetl.domain.types import HealthStatus
from bioetl.infrastructure.adapters.chembl._health_probe import (
    handle_chembl_health_response,
)
from bioetl.infrastructure.adapters.chembl.protein_classification_source_manifest import (
    source_manifest,
)
from bioetl.infrastructure.adapters.chembl.release_pin import (
    chembl_release_metadata,
    normalize_chembl_release,
)

pytestmark = pytest.mark.unit


class _RecordingLogger:
    """Minimal LoggerPort stub recording warning events."""

    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kwargs: Any) -> None:
        self.warnings.append((event, kwargs))


class _StubResponse:
    """Minimal httpx.Response stub for the health probe."""

    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._payload


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ChEMBL_37", "ChEMBL_37"),
        ("ChEMBL 37", "ChEMBL_37"),
        ("37", "ChEMBL_37"),
        (" chembl_37 ", "ChEMBL_37"),
        ("unrelated37", None),
        ("37.0", None),
        ("unknown", None),
        (None, None),
    ],
)
def test_normalize_chembl_release(raw: object, expected: str | None) -> None:
    assert normalize_chembl_release(raw) == expected


def test_release_metadata_match() -> None:
    metadata = chembl_release_metadata("ChEMBL_37")
    assert metadata["expected_chembl_release"] == "ChEMBL_37"
    assert metadata["chembl_release_doi"] == "10.6019/CHEMBL.database.37"
    assert metadata["actual_chembl_release"] == "ChEMBL_37"
    assert metadata["chembl_release_mismatch"] is False


def test_release_metadata_mismatch() -> None:
    metadata = chembl_release_metadata("ChEMBL_38")
    assert metadata["actual_chembl_release"] == "ChEMBL_38"
    assert metadata["chembl_release_mismatch"] is True


def test_health_probe_warns_on_release_mismatch() -> None:
    logger = _RecordingLogger()
    status = handle_chembl_health_response(
        response=_StubResponse({"status": "UP", "chembl_db_version": "ChEMBL_38"}),  # type: ignore[arg-type]
        provider_name="chembl",
        logger=logger,  # type: ignore[arg-type]
    )
    assert status is HealthStatus.HEALTHY
    events = [event for event, _ in logger.warnings]
    assert "chembl_release_mismatch" in events


def test_health_probe_silent_on_release_match() -> None:
    logger = _RecordingLogger()
    status = handle_chembl_health_response(
        response=_StubResponse({"status": "UP", "chembl_db_version": "ChEMBL_37"}),  # type: ignore[arg-type]
        provider_name="chembl",
        logger=logger,  # type: ignore[arg-type]
    )
    assert status is HealthStatus.HEALTHY
    assert logger.warnings == []


def test_source_manifest_records_pin_on_match() -> None:
    manifest = source_manifest(
        target_rows=(),
        target_component_rows=(),
        protein_class_rows=(),
        status_receipt={
            "status": "UP",
            "chembl_db_version": "ChEMBL_37",
            "chembl_api_version": "2.7",
        },
    )
    assert manifest["chembl_release"] == "ChEMBL_37"
    assert manifest["expected_chembl_release"] == "ChEMBL_37"
    assert manifest["chembl_release_doi"] == "10.6019/CHEMBL.database.37"
    assert manifest["chembl_release_mismatch"] is False


def test_source_manifest_flags_mismatch() -> None:
    manifest = source_manifest(
        target_rows=(),
        target_component_rows=(),
        protein_class_rows=(
            {"chembl_release": "ChEMBL_38", "chembl_api_version": "2.7"},
        ),
    )
    assert manifest["chembl_release"] == "ChEMBL_38"
    assert manifest["expected_chembl_release"] == "ChEMBL_37"
    assert manifest["chembl_release_mismatch"] is True
