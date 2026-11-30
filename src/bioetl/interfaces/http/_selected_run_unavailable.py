"""Unavailable / gap payloads for selected-run-status (SELECT RUN, empty catalog)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import cast

from bioetl.application.observability.reason_aliases import display_reason
from bioetl.application.services.control_plane.manifest.diagnostics.selected_run_replay_readiness import (
    INSUFFICIENT,
    empty_replay_readiness,
)
from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
    EvidenceLocationResolveResult,
)
from bioetl.composition.composite_catalog import attach_contract_fields
from bioetl.domain.control_plane.run_evidence_location import EvidenceLocationKind
from bioetl.domain.run_reports.selected_status import DOMAINS, RULES_VERSION
from bioetl.domain.run_reports.stage_diagnostics import project_stage_diagnostics
from bioetl.interfaces.http._health_server_observability_protocols import (
    _HealthObservabilityRoutingHost,
)
from bioetl.interfaces.http._reconciliation_display import unavailable_reconciliation
from bioetl.interfaces.http._selected_run_a2_resolve import (
    CATALOG_UNAVAILABLE_REASON,
    NO_RUNS_REASON,
    NO_RUNS_STATUS,
    is_unresolved_run_id,
    list_a2_catalog,
    resolve_a2_latest_run_id,
)
from bioetl.interfaces.http._selected_run_presentation import (
    _readiness_fields,
    presentation_rows,
)
from bioetl.interfaces.http._selected_run_source_ui import (
    SOURCE_ERROR,
    SOURCE_QUEUE,
    SOURCE_TIMEOUT,
    http_disposition_for_reason,
    is_source_failure_reason,
    source_ui_status,
)
from bioetl.interfaces.http._selector_catalog import SelectorCatalogSnapshot

_NOT_EVALUATED = "NOT EVALUATED"
_QUERY_ERROR = "QUERY ERROR"
_SELECT_RUN = "SELECT RUN"
_NO_RUNS = NO_RUNS_STATUS
_GAP_STATES = frozenset({_SELECT_RUN, _NO_RUNS})
_EVIDENCE_UNAVAILABLE = "UNAVAILABLE"

# Re-export F-03 labels for existing importers.
__all__ = (
    "SOURCE_ERROR",
    "SOURCE_QUEUE",
    "SOURCE_TIMEOUT",
    "http_disposition_for_reason",
    "is_source_failure_reason",
    "source_ui_status",
)


async def respond_exact_selection(
    sender: Callable[[asyncio.StreamWriter, int, dict[str, object]], Awaitable[None]],
    writer: asyncio.StreamWriter,
    query: Mapping[str, str],
    pipeline: str,
    run_id: str,
) -> bool:
    """Return the exact-selection gap before touching AUTO cache or storage."""
    if query.get("require_exact_run") != "1" or not is_unresolved_run_id(run_id):
        return False
    await sender(
        writer,
        200,
        unavailable_status(pipeline, "-", _SELECT_RUN, "exact_run_required"),
    )
    return True


def _resolve_a2_run_id(
    host: _HealthObservabilityRoutingHost,
    *,
    pipeline: str,
    query: dict[str, str],
    catalog: SelectorCatalogSnapshot | None = None,
) -> str | dict[str, object]:
    """Return concrete run_id or an unavailable payload for A2 auto-select."""
    if host._run_manifest_port is None:
        return unavailable_status(
            pipeline, "-", _QUERY_ERROR, CATALOG_UNAVAILABLE_REASON
        )
    manifests, workflow_manifests = (
        catalog
        if catalog is not None
        else list_a2_catalog(
            host._run_manifest_port,
            getattr(host, "_workflow_manifest_port", None),
        )
    )
    latest = resolve_a2_latest_run_id(
        manifests=manifests,
        ledger_port=host._run_ledger_port,
        workflow_manifests=workflow_manifests,
        pipeline=pipeline,
        query=query,
        report_store=getattr(host, "_run_report_store", None),
    )
    if latest is None:
        return unavailable_status(pipeline, "-", _NO_RUNS, NO_RUNS_REASON)
    return latest


def readiness_state_for_unavailable(state: str) -> str:
    """Map gap/query states onto replay-readiness vocabulary."""
    if state in _GAP_STATES:
        return state
    if state == _QUERY_ERROR:
        return _QUERY_ERROR
    return INSUFFICIENT


def evidence_availability_for_unavailable(state: str, reason: str) -> str:
    """Gap/source frames always lack readable evidence (``UNAVAILABLE``)."""
    _ = (state, reason)
    return _EVIDENCE_UNAVAILABLE


def _unavailable_domain_rows(
    pipeline: str,
    run_id: str,
    state: str,
    reason: str,
    availability: str,
    ui_status: str,
) -> list[dict[str, object]]:
    action = (
        "No runs in current scope"
        if state == _NO_RUNS
        else "Select run or inspect evidence"
    )
    return [
        {
            "domain": domain,
            "verdict": state,
            "display_verdict": ui_status,
            "status_display": ui_status,
            "reason": reason,
            "reason_display": display_reason(reason),
            "run_id": run_id,
            "pipeline": pipeline,
            "evidence_availability": availability,
            "action": action,
        }
        for domain in DOMAINS
    ]


def unavailable_status(
    pipeline: str, run_id: str, state: str, reason: str
) -> dict[str, object]:
    """Emit explicit state rows so unavailable evidence never becomes a green zero."""
    availability = evidence_availability_for_unavailable(state, reason)
    ui_status = source_ui_status(state, reason)
    rows = _unavailable_domain_rows(
        pipeline, run_id, state, reason, availability, ui_status
    )
    summary: dict[str, object] = {
        "pipeline": pipeline,
        "run_id": run_id,
        "verdict": state,
        "display_verdict": ui_status,
        "status_display": ui_status,
        "reason": reason,
        "evidence_availability": availability,
        "rules_version": RULES_VERSION,
        "execution_state": "UNKNOWN",
        "checks_verdict": "UNKNOWN",
        "evidence_completeness": "INCOMPLETE",
        "replay_readiness_now": readiness_state_for_unavailable(state),
        "heartbeat_now": _NOT_EVALUATED,
    }
    if is_source_failure_reason(reason):
        summary["http_disposition"] = http_disposition_for_reason(reason)
    for row in rows:
        row.update({**summary, **row, "run_verdict": state})
    trust = {
        "processing_status": "UNKNOWN",
        "trust_status": ui_status if state == _QUERY_ERROR else state,
        "reasons_text": reason,
        "reasons_display": display_reason(reason),
        "reasons_count": None,
        "trust_reasons_action": "Not assessed",
        "evidence_observed_at": None,
    }
    presentation_summary, presentation_trust = _gap_presentation(
        state, summary, trust, pipeline
    )
    return attach_contract_fields(
        {
            **summary,
            "summary": [summary],
            "presentation_summary": [presentation_summary],
            "presentation_trust": [presentation_trust],
            "domains": rows,
            "reconciliation_display": unavailable_reconciliation(reason),
            "presentation_domains": presentation_rows(
                rows,
                selection=state == _SELECT_RUN,
                empty_catalog=state == _NO_RUNS,
            ),
            "provider_checks": [
                {
                    "provider": "—",
                    "check_result": state,
                    "check_result_display": ui_status,
                    "evidence": reason,
                    "observed_at": None,
                }
            ],
            "provider_options": [],
            "quality_evidence": {"pipeline": pipeline, "funnel": None},
            "rows": rows,
            "trust": [trust],
            **_readiness_fields(
                empty_replay_readiness(
                    pipeline=pipeline,
                    run_id=run_id,
                    verdict=readiness_state_for_unavailable(state),
                    reason=reason,
                )
            ),
            **project_stage_diagnostics(
                None, request_state=state, request_reason=reason
            ),
        }
    )


def _gap_presentation(
    state: str,
    summary: Mapping[str, object],
    trust: Mapping[str, object],
    pipeline: str,
) -> tuple[dict[str, object], dict[str, object]]:
    if state == _SELECT_RUN:
        return (
            {
                **summary,
                "pipeline": "No run selected",
                "run_id": "—",
                "execution_state": _SELECT_RUN,
                "evidence_completeness": _SELECT_RUN,
            },
            {
                **trust,
                "processing_status": _SELECT_RUN,
                "reasons_display": "Choose a run",
            },
        )
    if state == _NO_RUNS:
        return (
            {
                **summary,
                "pipeline": pipeline if pipeline not in {"", ".*"} else "—",
                "run_id": "—",
                "execution_state": _NO_RUNS,
                "evidence_completeness": _NO_RUNS,
                "verdict": _NO_RUNS,
            },
            {
                **trust,
                "processing_status": _NO_RUNS,
                "reasons_display": "No runs in the selected scope",
            },
        )
    return dict(summary), dict(trust)


@dataclass(frozen=True, slots=True)
class RuntimeSourceResolver(EvidenceLocationResolver):
    """Fill in the server source id when a caller does not pass one."""

    bound_runtime_source_id: str | None = None

    def resolve(
        self,
        *,
        kind: EvidenceLocationKind | str,
        owner: str,
        run_id: str,
        expected_runtime_source_id: str | None = None,
    ) -> EvidenceLocationResolveResult:
        # slots=True rebuilds the class; zero-arg super() is a TypeError on 3.12.
        return EvidenceLocationResolver.resolve(
            self,
            kind=kind,
            owner=owner,
            run_id=run_id,
            expected_runtime_source_id=(
                self.bound_runtime_source_id
                if expected_runtime_source_id is None
                else expected_runtime_source_id
            ),
        )


def bind_runtime_source_id(
    resolver: EvidenceLocationResolver | None,
    source_id: str | None,
) -> EvidenceLocationResolver | None:
    """Return a resolver that checks ``source_id`` when the call omits one."""
    if not isinstance(resolver, EvidenceLocationResolver):
        return None
    if not isinstance(source_id, str) or not source_id.strip():
        return resolver
    return RuntimeSourceResolver(
        locations=resolver.locations,
        aliases=resolver.aliases,
        opener=resolver.opener,
        legacy_root_policy=resolver.legacy_root_policy,
        bound_runtime_source_id=source_id,
    )


_ManifestGetter = Callable[[object], object]
_ReplayVerifier = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class _ContextManifestPort:
    """Adapt an open read context to the manifest-port snapshot shape."""

    _get_manifest_by_run_id: _ManifestGetter
    _verify_replay_objects: _ReplayVerifier | None

    def get_by_run_id(self, run_id: object) -> object | None:
        return self._get_manifest_by_run_id(run_id)

    def verify_replay_objects(self, manifest: object) -> object:
        verifier = self._verify_replay_objects
        if verifier is None:
            return None
        return verifier(manifest)


def resolve_selected_run(
    resolver: EvidenceLocationResolver | None,
    *,
    pipeline: str,
    run_id: str,
    expected_runtime_source_id: str | None = None,
) -> tuple[dict[str, object] | None, object | None]:
    """Return a refusal payload, or an open read context.

    ``(None, None)`` means no resolver is configured. A refusal is an error
    payload and must not fall through to the caller's report root. An open
    context is for manifest and replay only; the saved report stays on the
    caller's report root. Allowed legacy fallback already happens inside the
    resolver and arrives here with a context.
    """
    if resolver is None:
        return None, None
    try:
        resolved = resolver.resolve(
            kind="pipeline",
            owner=pipeline,
            run_id=run_id,
            expected_runtime_source_id=expected_runtime_source_id,
        )
    except (OSError, TypeError, ValueError) as exc:
        return unavailable_status(pipeline, run_id, "ERROR", str(exc)), None

    code = resolved.code.value
    context = resolved.context
    if context is None or code in {"identity_conflict", "location_invalid"}:
        return unavailable_status(pipeline, run_id, "ERROR", code), None
    return None, context


def manifest_port_for_context(
    context: object | None,
    fallback: object | None,
) -> object | None:
    """Use the resolved context's manifest when it can load one."""
    if context is None:
        return fallback
    getter = getattr(context, "get_manifest_by_run_id", None)
    if not callable(getter):
        return fallback
    verifier = getattr(context, "verify_replay_objects", None)
    return _ContextManifestPort(
        _get_manifest_by_run_id=cast(_ManifestGetter, getter),
        _verify_replay_objects=(
            cast(_ReplayVerifier, verifier) if callable(verifier) else None
        ),
    )
