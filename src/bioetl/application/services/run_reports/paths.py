"""Report-root path helpers (no process env maps, no direct filesystem I/O).

Application code resolves an explicit ``root`` or the mutable
:data:`DEFAULT_REPORT_ROOT` default. Marker bytes go through
``RunReportStorePort``. Process environment bridging
(``BIOETL_REPORT_ROOT``) lives in the interfaces layer so this module stays
free of infrastructure/Settings imports.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

from bioetl.application.services.run_reports.source_identity import (
    IDENTITY_STATE_ALIGNED,
    IDENTITY_STATE_FOREIGN,
    IDENTITY_STATE_INVALID,
    IDENTITY_STATE_MISSING,
    compare_runtime_source_identity,
    normalize_source_id,
)
from bioetl.domain.ports import RunReportStorePort
from bioetl.domain.types import JsonDict

# Relative default under the process CWD. In the main Docker service this is
# ``/app/reports/run-reports`` when CWD is ``/app`` and the host ``reports/``
# tree is bind-mounted at ``/app/reports``.
DEFAULT_REPORT_ROOT = Path("reports") / "run-reports"

# Identity marker on the dashboard reports bind mount (parent of run-reports).
# Stale Docker Desktop bind caches that point at an empty tree fail this check.
REPORT_ROOT_MARKER_NAME = ".bioetl-report-root"
REPORT_ROOT_MARKER_VALUE = "bioetl-report-root-v1"
_REPORT_ROOT_MARKER_READ_LIMIT = 4096

# Machine-local source attestation written by the supported Docker runtime
# manager. Unlike the tracked layout marker above, this value is bound to the
# selected repository root and contracted bind mounts.
REPORT_ROOT_SOURCE_IDENTITY_NAME = ".bioetl-report-source.json"
REPORT_ROOT_SOURCE_IDENTITY_SCHEMA = "bioetl-report-source-v1"


def resolve_report_root(*, root: Path | None = None) -> Path:
    """Return the effective run-reports root.

    Explicit ``root`` wins. Otherwise use :data:`DEFAULT_REPORT_ROOT`, which
    tests may rebind for isolation (see ``tests/conftest.py``).
    """
    if root is not None:
        return Path(root)
    return DEFAULT_REPORT_ROOT


def report_root_marker_path(*, report_root: Path | None = None) -> Path:
    """Path of the bind-identity marker for one run-reports root.

    Layout contract:

    - default root ``reports/run-reports`` → marker ``reports/.bioetl-report-root``
    - container root ``/app/reports/run-reports`` → ``/app/reports/.bioetl-report-root``
    - isolated test roots not named ``run-reports`` → ``<root>/.bioetl-report-root``
    """
    base = resolve_report_root(root=report_root)
    if base.name == "run-reports":
        return base.parent / REPORT_ROOT_MARKER_NAME
    return base / REPORT_ROOT_MARKER_NAME


def report_root_source_identity_path(*, report_root: Path | None = None) -> Path:
    """Path of the machine-local source attestation for one report root."""
    base = resolve_report_root(root=report_root)
    if base.name == "run-reports":
        return base.parent / REPORT_ROOT_SOURCE_IDENTITY_NAME
    return base / REPORT_ROOT_SOURCE_IDENTITY_NAME


def write_report_root_source_identity(
    *,
    report_root: Path,
    source_id: str,
    store: RunReportStorePort,
) -> Path:
    """Write a versioned machine-local report source attestation via ``store``."""
    valid_source_id = normalize_source_id(source_id)
    if valid_source_id is None:
        raise ValueError("source_id must be a 64-character lowercase hex digest")
    target = report_root_source_identity_path(report_root=report_root)
    payload = {
        "schema_version": REPORT_ROOT_SOURCE_IDENTITY_SCHEMA,
        "runtime_source_id": valid_source_id,
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
    store.write_synced_text(str(target), serialized)
    return target


def _source_identity_failure(
    payload: JsonDict,
    *,
    reason: str,
    state: str,
    message: str,
) -> JsonDict:
    payload.update(
        {
            "source_identity_status": "unhealthy",
            "source_identity": reason,
            "source_identity_state": state,
            "source_identity_message": message,
        }
    )
    return payload


def _read_source_identity_payload(
    marker: Path,
    *,
    store: RunReportStorePort,
) -> tuple[JsonDict | None, tuple[str, str] | None]:
    marker_key = str(marker)
    if not store.is_file(marker_key):
        return None, (
            "missing",
            "Report-root source attestation is missing; start or recover "
            "the main stack from the intended checkout.",
        )
    try:
        raw = json.loads(store.read_text(marker_key))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        return None, (
            "unreadable",
            f"Report-root source attestation unreadable: {exc}",
        )
    return (raw if isinstance(raw, dict) else {}), None


def _evaluate_source_identity_payload(
    payload: JsonDict,
    *,
    raw: JsonDict,
    expected: str,
) -> JsonDict:
    actual_schema = str(raw.get("schema_version") or "")[:120]
    actual_raw = str(raw.get("runtime_source_id") or "")
    actual = normalize_source_id(actual_raw)
    payload["source_identity_schema_actual"] = actual_schema or None
    payload["source_identity_actual"] = actual
    if actual_schema != REPORT_ROOT_SOURCE_IDENTITY_SCHEMA:
        return _source_identity_failure(
            payload,
            reason="schema_mismatch",
            state=IDENTITY_STATE_INVALID,
            message="Report-root source attestation schema mismatch.",
        )
    if actual is None:
        return _source_identity_failure(
            payload,
            reason="invalid",
            state=IDENTITY_STATE_INVALID,
            message="Report-root source attestation digest is invalid.",
        )
    comparison = compare_runtime_source_identity(expected=expected, actual=actual)
    if comparison.state != IDENTITY_STATE_ALIGNED:
        return _source_identity_failure(
            payload,
            reason="mismatch",
            state=IDENTITY_STATE_FOREIGN,
            message="Report-root source identity belongs to another runtime root.",
        )
    payload.update(
        {
            "source_identity_status": "healthy",
            "source_identity": "ok",
            "source_identity_state": IDENTITY_STATE_ALIGNED,
            "source_identity_message": "Report-root source identity matches runtime.",
        }
    )
    return payload


def inspect_report_root_source_identity(
    *,
    report_root: Path | None = None,
    expected_source_id: str | None,
    store: RunReportStorePort,
) -> JsonDict:
    """Inspect source attestation and compare it with the managed runtime ID."""
    resolved = resolve_report_root(root=report_root)
    marker = report_root_source_identity_path(report_root=resolved)
    expected = normalize_source_id(expected_source_id)
    payload: JsonDict = {
        "source_identity_path": str(marker.as_posix()),
        "source_identity_schema_expected": REPORT_ROOT_SOURCE_IDENTITY_SCHEMA,
        "source_identity_expected": expected,
    }
    if expected is None:
        return _source_identity_failure(
            payload,
            reason="expected_missing",
            state=IDENTITY_STATE_MISSING,
            message=(
                "Managed runtime source identity is missing or invalid; "
                "start the stack through runtime_manager."
            ),
        )
    raw, failure = _read_source_identity_payload(marker, store=store)
    if failure is not None:
        return _source_identity_failure(
            payload,
            reason=failure[0],
            state=(
                IDENTITY_STATE_MISSING
                if failure[0] == "missing"
                else IDENTITY_STATE_INVALID
            ),
            message=failure[1],
        )
    return _evaluate_source_identity_payload(
        payload,
        raw=raw or {},
        expected=expected,
    )


def inspect_report_root_marker(
    *,
    report_root: Path | None = None,
    store: RunReportStorePort,
) -> JsonDict:
    """Inspect the bind-identity marker without raising.

    Returns a JSON-friendly diagnostic payload suitable for ``/health/ready``
    and operator verify scripts.
    """
    resolved = resolve_report_root(root=report_root)
    marker = report_root_marker_path(report_root=resolved)
    payload: JsonDict = {
        "report_root": str(resolved.as_posix()),
        "marker_path": str(marker.as_posix()),
        "marker_token_expected": REPORT_ROOT_MARKER_VALUE,
    }
    marker_key = str(marker)
    if not store.is_file(marker_key):
        payload["status"] = "unhealthy"
        payload["marker"] = "missing"
        payload["layout_marker_state"] = "missing"
        payload["message"] = (
            "Report-root marker missing — host writes and Docker bind may "
            "point at different trees. Recreate the bioetl container from the "
            "canonical checkout and run scripts/ops/runtime/docker/verify_report_bind.py."
        )
        return payload
    try:
        marker_prefix = store.read_text_prefix(
            marker_key,
            limit=_REPORT_ROOT_MARKER_READ_LIMIT + 1,
        )
        oversized = len(marker_prefix) > _REPORT_ROOT_MARKER_READ_LIMIT
        token = marker_prefix[:_REPORT_ROOT_MARKER_READ_LIMIT].strip()
    except (OSError, UnicodeDecodeError) as exc:
        payload["status"] = "unhealthy"
        payload["marker"] = "unreadable"
        payload["layout_marker_state"] = "invalid"
        payload["message"] = f"Report-root marker unreadable: {exc}"
        return payload
    if oversized or token != REPORT_ROOT_MARKER_VALUE:
        payload["status"] = "unhealthy"
        payload["marker"] = "mismatch"
        payload["layout_marker_state"] = "invalid"
        payload["marker_token_actual"] = token[:120]
        payload["message"] = (
            "Report-root marker token mismatch — bind mount is not the "
            "canonical BioETL reports tree."
        )
        return payload
    payload["status"] = "healthy"
    payload["marker"] = "ok"
    payload["layout_marker_state"] = "aligned"
    payload["message"] = "Report-root marker present"
    return payload


def report_root_marker_is_healthy(
    *,
    report_root: Path | None = None,
    store: RunReportStorePort,
) -> bool:
    """Return True when the bind-identity marker is present and valid."""
    return (
        inspect_report_root_marker(report_root=report_root, store=store).get("status")
        == "healthy"
    )


PIPELINE_REPORT_SCHEMAS = frozenset(
    {"pipeline_run_report_v1", "pipeline_run_report_v2"}
)


class IdentityIndexPreview(NamedTuple):
    """Bounded identity peek for run-report index rows."""

    status: str | None
    started_at: str | None
    completed_at: str | None
    workflow_id: str | None
    workflow_run_id: str | None
    run_type: str | None


def pipeline_report_identity_check(
    *,
    owner: str,
    run_id: str,
    identity: dict[str, object] | None,
    schema_version: str | None,
) -> str:
    """Classify a pipeline report against its catalog path before borrowing fields.

    Schema is checked first, matching the exact-report loader. A missing or
    foreign ``run_id`` / ``pipeline_name`` is an identity mismatch. Callers
    MUST NOT copy status, time, or workflow from a report that is not ``ok``.
    """
    if schema_version not in PIPELINE_REPORT_SCHEMAS:
        return "unsupported_schema"
    if not isinstance(identity, dict):
        return "unreadable"
    if identity.get("run_id") != run_id or identity.get("pipeline_name") != owner:
        return "identity_mismatch"
    return "ok"


def pipeline_index_identity_check(
    kind: str,
    owner: str,
    run_id: str,
    identity: dict[str, object] | None,
    schema_version: str | None,
) -> str:
    """Record the pipeline path check; other report kinds stay unverified-ok."""
    if kind != "pipeline":
        return "ok"
    return pipeline_report_identity_check(
        owner=owner,
        run_id=run_id,
        identity=identity,
        schema_version=schema_version,
    )


def _optional_identity_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def read_identity_preview(
    path: Path, *, store: RunReportStorePort
) -> IdentityIndexPreview:
    """Read identity fields from a run-report JSON file."""
    return read_identity_snapshot(path, store=store)[0]


def read_identity_snapshot(
    path: Path, *, store: RunReportStorePort
) -> tuple[IdentityIndexPreview, dict[str, object] | None, str | None]:
    """Keep the identity from this read for request-local validation reuse."""
    empty = IdentityIndexPreview(None, None, None, None, None, None)
    try:
        payload = json.loads(store.read_identity_text(str(path)))
    except (OSError, json.JSONDecodeError):
        return empty, None, None
    identity = payload.get("identity") if isinstance(payload, dict) else None
    if not isinstance(identity, dict):
        return empty, None, None
    preview = IdentityIndexPreview(
        status=_optional_identity_text(identity.get("status")),
        started_at=_optional_identity_text(identity.get("started_at")),
        completed_at=_optional_identity_text(identity.get("completed_at")),
        workflow_id=_optional_identity_text(identity.get("workflow_id")),
        workflow_run_id=_optional_identity_text(identity.get("workflow_run_id")),
        run_type=_optional_identity_text(identity.get("run_type")),
    )
    schema = payload.get("schema_version")
    return preview, identity, schema if isinstance(schema, str) else None


def mtime_report_candidate(
    run_dir: Path,
    report_name: str,
    lookup_run_id: str | None,
    store: RunReportStorePort,
    *,
    strict_mtime: bool = False,
) -> tuple[float, Path] | None:
    """Check a single directory and obtain its report ordering key."""
    if run_dir.name.startswith(".") or (
        lookup_run_id is not None and run_dir.name != lookup_run_id
    ):
        return None
    json_path = run_dir / report_name
    if not store.is_dir(str(run_dir)) or not store.is_file(str(json_path)):
        return None
    try:
        return store.mtime(str(json_path)), json_path
    except FileNotFoundError:
        return None
    except OSError as exc:
        if strict_mtime:
            raise RuntimeError("Run report index metadata could not be read") from exc
        return None
