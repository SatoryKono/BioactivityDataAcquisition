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

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

Mechanism = Literal[
    "targets",
    "currentView.queries",
    "replayVerdict.requestHref",
    "dashboard_donor",
]

ALLOWED_DATASOURCE_STRINGS = frozenset(
    {"Prometheus", "BioETL Ops HTTP", "-- Grafana --", "Grafana", "prometheus"}
)
ALLOWED_DATASOURCE_TYPES = frozenset(
    {"prometheus", "grafana", "datasource", "yesoreyeram-infinity-datasource"}
)
ALLOWED_DATASOURCE_UIDS = frozenset(
    {
        "prometheus",
        "bioetl-ops-http",
        "-- Grafana --",
        "-- Dashboard --",
        "grafana",
    }
)

_OPS_HTTP_PROXY_PREFIX = "/api/datasources/proxy/uid/bioetl-ops-http/"
_LIVE_QUERY_KEYS = ("expr", "url", "rawSql")


@dataclass(frozen=True)
class QueryBinding:
    """One enabled query binding extracted from a panel surface."""

    mechanism: Mechanism
    valid: bool
    reason: str | None = None
    ref_id: str | None = None
    donor_panel_id: int | None = None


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
        if isinstance(panel_id, int):
            indexed[panel_id] = panel
    return indexed


def _datasource_is_allowed(datasource: Any) -> bool:
    if datasource is None:
        # Grafana falls back to the panel/dashboard default; callers that need a
        # concrete identity still validate live query payload separately.
        return True
    if isinstance(datasource, str):
        return datasource in ALLOWED_DATASOURCE_STRINGS
    if not isinstance(datasource, dict):
        return False
    ds_type = str(datasource.get("type") or "")
    ds_uid = str(datasource.get("uid") or "")
    if ds_type and ds_type not in ALLOWED_DATASOURCE_TYPES:
        return False
    if ds_uid and ds_uid not in ALLOWED_DATASOURCE_UIDS:
        return False
    if not ds_type and not ds_uid:
        return False
    return True


def _target_has_live_payload(target: Mapping[str, Any]) -> bool:
    for key in _LIVE_QUERY_KEYS:
        value = target.get(key)
        if isinstance(value, str) and value.strip():
            return True
    return isinstance(target.get("panelId"), int)


def _enabled_targets(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [
        target
        for target in raw
        if isinstance(target, dict) and target.get("hide") is not True
    ]


def _request_href_is_valid(href: Any) -> tuple[bool, str | None]:
    if not isinstance(href, str) or not href.strip():
        return False, "requestHref missing or empty"
    text = href.strip()
    parts = urlsplit(text)
    if parts.scheme or parts.netloc:
        return False, "requestHref must be a same-origin absolute path"
    if not text.startswith(_OPS_HTTP_PROXY_PREFIX):
        return False, "requestHref must proxy uid bioetl-ops-http"
    remainder = text[len(_OPS_HTTP_PROXY_PREFIX) :]
    if not remainder.startswith("ops/"):
        return False, "requestHref must target an /ops/ path"
    return True, None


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
    datasource = target.get("datasource", panel.get("datasource"))
    if not _datasource_is_allowed(datasource):
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason="unknown datasource",
            ref_id=ref,
        )

    donor_id = target.get("panelId")
    if isinstance(donor_id, int):
        return _resolve_donor_binding(
            donor_id,
            mechanism="dashboard_donor" if mechanism == "targets" else mechanism,
            panels_by_id=panels_by_id,
            stack=stack,
            ref_id=ref,
        )

    if not _target_has_live_payload(target):
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason="empty query payload",
            ref_id=ref,
        )
    return QueryBinding(mechanism=mechanism, valid=True, ref_id=ref)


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
            reason="donor index unavailable",
            ref_id=ref_id,
            donor_panel_id=donor_id,
        )
    if donor_id in stack:
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason="cyclic donor",
            ref_id=ref_id,
            donor_panel_id=donor_id,
        )
    donor = panels_by_id.get(donor_id)
    if donor is None:
        return QueryBinding(
            mechanism=mechanism,
            valid=False,
            reason="missing donor",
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
        )
    if any(binding.reason == "cyclic donor" for binding in donor_bindings):
        reason = "cyclic donor"
    elif not donor_bindings:
        reason = "donor has no valid query"
    else:
        reason = donor_bindings[0].reason or "donor has no valid query"
    return QueryBinding(
        mechanism=mechanism,
        valid=False,
        reason=reason,
        ref_id=ref_id,
        donor_panel_id=donor_id,
    )


def extract_query_bindings(
    panel: Mapping[str, Any],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
    stack: tuple[int, ...] = (),
) -> list[QueryBinding]:
    """Extract enabled query bindings from every supported panel surface."""
    panel_id = panel.get("id")
    local_stack = stack
    if isinstance(panel_id, int):
        if panel_id in stack:
            return [
                QueryBinding(
                    mechanism="targets",
                    valid=False,
                    reason="cyclic donor",
                    donor_panel_id=panel_id,
                )
            ]
        local_stack = (*stack, panel_id)

    bindings: list[QueryBinding] = []

    for target in _enabled_targets(panel.get("targets")):
        bindings.append(
            _binding_from_target(
                target,
                mechanism="targets",
                panel=panel,
                panels_by_id=panels_by_id,
                stack=local_stack,
            )
        )

    options = panel.get("options")
    if isinstance(options, dict):
        current_view = options.get("currentView")
        if isinstance(current_view, dict):
            for target in _enabled_targets(current_view.get("queries")):
                bindings.append(
                    _binding_from_target(
                        target,
                        mechanism="currentView.queries",
                        panel=panel,
                        panels_by_id=panels_by_id,
                        stack=local_stack,
                    )
                )

        replay = options.get("replayVerdict")
        if isinstance(replay, dict) and "requestHref" in replay:
            ok, reason = _request_href_is_valid(replay.get("requestHref"))
            bindings.append(
                QueryBinding(
                    mechanism="replayVerdict.requestHref",
                    valid=ok,
                    reason=None if ok else reason,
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
    for mechanism, target in iter_enabled_target_dicts(panel):
        if mechanism == "replayVerdict.requestHref":
            continue
        if not isinstance(target, dict) or target.get("hide") is True:
            continue
        donor_id = target.get("panelId")
        if isinstance(donor_id, int) and panels_by_id is not None:
            donor = panels_by_id.get(donor_id)
            if donor is not None:
                yield from iter_promql_expressions(donor, panels_by_id=panels_by_id)
            continue
        expr = target.get("expr")
        if isinstance(expr, str) and expr.strip():
            yield mechanism, expr


def iter_enabled_target_dicts(
    panel: Mapping[str, Any],
) -> Iterator[tuple[Mechanism, dict[str, Any] | None]]:
    """Yield raw enabled target dicts (and a sentinel for requestHref)."""
    for target in _enabled_targets(panel.get("targets")):
        yield "targets", target
    options = panel.get("options")
    if not isinstance(options, dict):
        return
    current_view = options.get("currentView")
    if isinstance(current_view, dict):
        for target in _enabled_targets(current_view.get("queries")):
            yield "currentView.queries", target
    replay = options.get("replayVerdict")
    if isinstance(replay, dict) and "requestHref" in replay:
        yield "replayVerdict.requestHref", None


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


def nonstandard_mechanisms(
    panels: Iterable[Mapping[str, Any]],
    *,
    panels_by_id: Mapping[int, dict[str, Any]] | None = None,
) -> list[tuple[Mapping[str, Any], tuple[Mechanism, ...]]]:
    """Return data-bearing panels whose only effective sources are Adaptive."""
    rows: list[tuple[Mapping[str, Any], tuple[Mechanism, ...]]] = []
    for panel in panels:
        verdict = classify_data_bearing(panel, panels_by_id=panels_by_id)
        if not verdict.data_bearing:
            continue
        if "targets" in verdict.mechanisms or "dashboard_donor" in verdict.mechanisms:
            continue
        rows.append((panel, verdict.mechanisms))
    return rows
