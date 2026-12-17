"""Profile-aware data-bearing source extraction for shipped Grafana models.

Implements the effective-source contract for ``DASH-DENSITY-001`` /
``DASHBOARD_REQUIREMENTS.md`` §2 / §5.1 across canonical ``targets[]`` and the
Adaptive SelectorShell surfaces (``currentView.queries``,
``replayVerdict.requestHref``).

A panel is data-bearing only when at least one enabled, valid query binding is
present. Custom panel types alone never count. Donor (``panelId``) bindings
must resolve to a live donor without cycles.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import parse_qs

MECHANISM_TARGETS: Literal["targets"] = "targets"
MECHANISM_CURRENT_VIEW_QUERIES: Literal["currentView.queries"] = "currentView.queries"
MECHANISM_REPLAY_REQUEST_HREF: Literal["replayVerdict.requestHref"] = (
    "replayVerdict.requestHref"
)
MECHANISM_DASHBOARD_DONOR: Literal["dashboard_donor"] = "dashboard_donor"

Mechanism = Literal[
    "targets",
    "currentView.queries",
    "replayVerdict.requestHref",
    "dashboard_donor",
]

REASON_CYCLIC_DONOR = "cyclic donor"
REASON_MISSING_DONOR = "missing donor"
REASON_EMPTY_QUERY = "empty query payload"
REASON_UNKNOWN_DATASOURCE = "unknown datasource"
REASON_DONOR_INDEX_UNAVAILABLE = "donor index unavailable"
REASON_DONOR_NO_VALID_QUERY = "donor has no valid query"

_SOURCE_TYPES = {
    "prometheus": "prometheus",
    "bioetl-ops-http": "yesoreyeram-infinity-datasource",
    "-- Dashboard --": "datasource",
    "-- Grafana --": "grafana",
    "grafana": "grafana",
}
_SOURCE_NAMES = {
    "Prometheus": "prometheus",
    "BioETL Ops HTTP": "bioetl-ops-http",
    "Grafana": "grafana",
}
_SELECTOR = "bioetl-selectorshell-panel"
_PROXY_PATH = (
    "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/selected-run-status"
)


@dataclass(frozen=True)
class QueryBinding:
    """One enabled query binding extracted from a panel surface."""

    mechanism: Mechanism
    valid: bool
    reason: str | None = None
    ref_id: str | None = None
    donor_panel_id: int | None = None
    ops_http: bool = False
    expressions: tuple[str, ...] = ()


@dataclass(frozen=True)
class DataBearingVerdict:
    """Classification of whether a panel carries an effective data source."""

    data_bearing: bool
    mechanisms: tuple[Mechanism, ...]
    bindings: tuple[QueryBinding, ...]

    @property
    def primary_mechanism(self) -> Mechanism | None:
        return self.mechanisms[0] if self.mechanisms else None


def iter_panels(panels: Sequence[Any] | None) -> Iterator[dict[str, Any]]:
    """Yield every panel dict in Grafana root/row nesting order."""
    for panel in panels or []:
        if not isinstance(panel, dict):
            continue
        yield panel
        nested = panel.get("panels")
        if isinstance(nested, list):
            yield from iter_panels(nested)


def index_panels_by_id(
    panels: Sequence[Any] | None,
) -> dict[int, dict[str, Any]]:
    """Build a stable id→panel map for donor resolution."""
    indexed: dict[int, dict[str, Any]] = {}
    for panel in iter_panels(panels):
        panel_id = panel.get("id")
        if type(panel_id) is int:
            if panel_id in indexed:
                raise ValueError(f"duplicate panel id: {panel_id}")
            indexed[panel_id] = panel
    return indexed


def datasource_uid(datasource: Any) -> str | None:
    """Resolve a shipped name or a consistent UID/type pair, never a type alone."""
    if isinstance(datasource, str):
        uid = _SOURCE_NAMES.get(datasource, datasource)
        return uid if uid in _SOURCE_TYPES else None
    if isinstance(datasource, dict):
        uid = datasource.get("uid")
        if isinstance(uid, str) and uid in _SOURCE_TYPES:
            expected = _SOURCE_TYPES[uid]
            if datasource.get("type", expected) == expected:
                return uid
    return None


def _enabled_targets(raw: Any) -> Iterator[dict[str, Any]]:
    if isinstance(raw, list):
        for target in raw:
            if isinstance(target, dict) and target.get("hide", False) is False:
                yield target


def _replay_error(href: Any) -> str | None:
    """Validate the actual SelectorShell proxy route and exact-run binding."""
    if not isinstance(href, str) or not href.strip():
        return "requestHref missing or empty"
    if any(c.isspace() for c in href) or "#" in href:
        return "malformed requestHref"
    path, _, query = href.partition("?")
    if not path.startswith("/") or path.startswith("//"):
        return "requestHref must be a same-origin absolute path"
    if path != _PROXY_PATH:
        return "requestHref must use the Ops HTTP selected-run-status proxy"
    params = parse_qs(query, keep_blank_values=True)
    # Grafana interpolates the raw template before the browser decodes it.
    if not any(part.startswith("run_id=$") for part in query.split("&")):
        return "requestHref missing Run ID template"
    if params.get("require_exact_run") != ["1"] or params.get("run_id") not in (
        ["${run_id:percentencode}"],
        ["${run_id}"],
        ["$run_id"],
    ):
        return "requestHref must select the exact Run ID"
    return None


def _has_payload(target: Mapping[str, Any], uid: str) -> bool:
    if uid == "prometheus":
        expr = target.get("expr")
        return isinstance(expr, str) and bool(expr.strip())
    if uid == "bioetl-ops-http":
        url = target.get("url")
        return (
            isinstance(url, str) and url.startswith("/ops/") and bool(url[5:].strip())
        )
    return False


def _binding_from_target(
    target: Mapping[str, Any],
    *,
    mechanism: Mechanism,
    panel: Mapping[str, Any],
    panels_by_id: Mapping[int, dict[str, Any]] | None,
    stack: tuple[int, ...],
) -> QueryBinding:
    ref_id = target.get("refId")
    ref = str(ref_id) if isinstance(ref_id, str) else None
    # The provisioned default for a target without an explicit source is Prometheus.
    # CurrentPanel uses its own Prometheus QueryRunner, even on a host
    # that originally reused a -- Dashboard -- result.
    inherited = (
        "prometheus"
        if mechanism == MECHANISM_CURRENT_VIEW_QUERIES
        else panel.get("datasource", "prometheus")
    )
    datasource = target.get("datasource", inherited)
    uid = datasource_uid(datasource)
    if uid is None or (
        mechanism == MECHANISM_CURRENT_VIEW_QUERIES and uid != "prometheus"
    ):
        return QueryBinding(mechanism, False, REASON_UNKNOWN_DATASOURCE, ref)
    if uid == "-- Dashboard --":
        donor_id = target.get("panelId")
        if type(donor_id) is not int:
            return QueryBinding(
                MECHANISM_DASHBOARD_DONOR, False, REASON_MISSING_DONOR, ref
            )
        return _resolve_donor_binding(
            donor_id,
            mechanism=MECHANISM_DASHBOARD_DONOR,
            panels_by_id=panels_by_id,
            stack=stack,
            ref_id=ref,
        )
    if "panelId" in target or not _has_payload(target, uid):
        return QueryBinding(mechanism, False, REASON_EMPTY_QUERY, ref)
    return QueryBinding(
        mechanism,
        True,
        ref_id=ref,
        ops_http=uid == "bioetl-ops-http",
        expressions=(target["expr"],) if uid == "prometheus" else (),
    )


def _resolve_donor_binding(
    donor_id: int,
    *,
    mechanism: Mechanism,
    panels_by_id: Mapping[int, dict[str, Any]] | None,
    stack: tuple[int, ...],
    ref_id: str | None,
) -> QueryBinding:
    if panels_by_id is None:
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason=REASON_DONOR_INDEX_UNAVAILABLE,
            ref_id=ref_id,
            donor_panel_id=donor_id,
        )
    if donor_id in stack:
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason=REASON_CYCLIC_DONOR,
            ref_id=ref_id,
            donor_panel_id=donor_id,
        )
    donor = panels_by_id.get(donor_id)
    if donor is None:
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason=REASON_MISSING_DONOR,
            ref_id=ref_id,
            donor_panel_id=donor_id,
        )
    # ``extract_query_bindings`` adds the donor id to ``stack`` itself; passing
    # ``donor_id`` here would false-positive as a self-cycle.
    donor_bindings = tuple(
        extract_query_bindings(
            donor,
            panels_by_id=panels_by_id,
            stack=stack,
        )
    )
    if any(binding.valid for binding in donor_bindings):
        return QueryBinding(
            mechanism=mechanism,
            valid=True,
            ref_id=ref_id,
            donor_panel_id=donor_id,
            expressions=tuple(
                expr for b in donor_bindings if b.valid for expr in b.expressions
            ),
        )
    return QueryBinding(
        mechanism=mechanism,
        valid=False,
        reason=_donor_failure_reason(donor_bindings),
        ref_id=ref_id,
        donor_panel_id=donor_id,
    )


def _donor_failure_reason(donor_bindings: Sequence[QueryBinding]) -> str:
    if any(binding.reason == REASON_CYCLIC_DONOR for binding in donor_bindings):
        return REASON_CYCLIC_DONOR
    if not donor_bindings:
        return REASON_DONOR_NO_VALID_QUERY
    return donor_bindings[0].reason or REASON_DONOR_NO_VALID_QUERY


_CURRENT_VIEW_PLUGIN_IDS = frozenset({"stat", "table", "timeseries"})
_CURRENT_VIEW_CLOCK_SCOPES = frozenset({"selected", "global"})
_SELECTOR_HOST_TARGET_MODES = frozenset({"runs", "record", "rows"})


def _current_view_is_supported(view: Mapping[str, Any]) -> bool:
    return (
        view.get("pluginId") in _CURRENT_VIEW_PLUGIN_IDS
        and view.get("clockScope", "selected") in _CURRENT_VIEW_CLOCK_SCOPES
    )


def _iter_current_view_targets(
    options: Mapping[str, Any],
) -> Iterator[tuple[Mechanism, dict[str, Any]]]:
    view = options.get("currentView")
    if isinstance(view, dict) and _current_view_is_supported(view):
        for target in _enabled_targets(view.get("queries")):
            yield MECHANISM_CURRENT_VIEW_QUERIES, target


def iter_enabled_target_dicts(
    panel: Mapping[str, Any],
) -> Iterator[tuple[Mechanism, dict[str, Any] | None]]:
    """Select the active query surface before checking individual bindings."""
    panel_type = panel.get("type")
    if panel_type in ("row", "text"):
        return

    if panel_type == _SELECTOR:
        options = panel.get("options")
        if not isinstance(options, dict):
            return
        mode = options.get("viewMode")
        if mode == "current":
            yield from _iter_current_view_targets(options)
            return
        if mode == "replay-verdict":
            yield MECHANISM_REPLAY_REQUEST_HREF, None
            return
        if mode not in _SELECTOR_HOST_TARGET_MODES:
            return

    for target in _enabled_targets(panel.get("targets")):
        yield MECHANISM_TARGETS, target


def extract_query_bindings(
    panel: Mapping[str, Any],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
    stack: tuple[int, ...] = (),
) -> list[QueryBinding]:
    """Resolve enabled sources once, keeping errors for diagnostics."""
    panel_id = panel.get("id")
    if type(panel_id) is int:
        if panel_id in stack:
            return [QueryBinding(MECHANISM_DASHBOARD_DONOR, False, REASON_CYCLIC_DONOR)]
        stack = (*stack, panel_id)

    bindings: list[QueryBinding] = []
    for mechanism, target in iter_enabled_target_dicts(panel):
        if target is None:
            replay = panel["options"].get("replayVerdict")
            error = _replay_error(
                replay.get("requestHref") if isinstance(replay, dict) else None
            )
            bindings.append(
                QueryBinding(mechanism, error is None, error, ops_http=error is None)
            )
        else:
            bindings.append(
                _binding_from_target(
                    target,
                    mechanism=mechanism,
                    panel=panel,
                    panels_by_id=panels_by_id,
                    stack=stack,
                )
            )
    return bindings


def classify_data_bearing(
    panel: Mapping[str, Any],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
) -> DataBearingVerdict:
    """Classify a panel using the shared effective-source rules."""
    if panel.get("type") == "row":
        return DataBearingVerdict(False, (), ())
    bindings = tuple(extract_query_bindings(panel, panels_by_id=panels_by_id))
    valid = tuple(binding for binding in bindings if binding.valid)
    mechanisms = tuple(dict.fromkeys(binding.mechanism for binding in valid))
    return DataBearingVerdict(
        data_bearing=bool(valid),
        mechanisms=mechanisms,
        bindings=bindings,
    )


def is_data_bearing(
    panel: Mapping[str, Any],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
) -> bool:
    """Return True when the panel has at least one valid effective source."""
    return classify_data_bearing(panel, panels_by_id=panels_by_id).data_bearing


def iter_promql_expressions(
    panel: Mapping[str, Any],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
) -> Iterator[tuple[str, str]]:
    """Yield ``(mechanism, expr)`` for enabled PromQL bindings."""
    for binding in extract_query_bindings(panel, panels_by_id=panels_by_id):
        for expr in binding.expressions:
            yield binding.mechanism, expr


def enabled_query_count(
    panel: Mapping[str, Any],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
) -> int:
    """Count valid enabled query bindings (for scalar multi-value panels)."""
    return sum(
        1
        for binding in extract_query_bindings(panel, panels_by_id=panels_by_id)
        if binding.valid
    )
