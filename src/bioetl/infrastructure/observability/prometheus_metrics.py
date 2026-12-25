"""Prometheus Metrics adapter implementing MetricsPort.

Provides concrete implementation of the MetricsPort interface using
Prometheus client library.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, override

from bioetl.domain.ports import MetricLabels, MetricsPort, resolve_metric_labels
from bioetl.infrastructure.observability._metrics_defs_pipeline_memory import (
    set_memory_pressure_state,
)
from bioetl.infrastructure.observability.prometheus_metric_label_dispatch import (
    normalize_metric_dispatch_labels,
)
from bioetl.infrastructure.observability.prometheus_metric_registries import (
    COUNTERS,
    GAUGES,
    HISTOGRAMS,
)

__all__ = ["COUNTERS", "GAUGES", "HISTOGRAMS", "PrometheusMetrics"]

# Compatibility aliases kept at the adapter boundary while callers migrate to
# the exposition-contract `_total` suffix used by the registered Counter.
_COUNTER_ALIASES = {
    "bioetl_dq_anomaly_detected": "bioetl_dq_anomaly_detected_total",
    "bioetl_dq_soft_threshold_exceeded": "bioetl_dq_soft_threshold_exceeded_total",
    "bioetl_dq_baseline_updated": "bioetl_dq_baseline_updated_total",
    "bioetl_shutdown_initiated": "bioetl_shutdown_initiated_total",
    "bioetl_shutdown_completed": "bioetl_shutdown_completed_total",
}


def _forward_live_counter_if_needed(
    name: str,
    labels: MetricLabels,
    child: object,
) -> None:
    from bioetl.infrastructure.observability.live_counter_forward import (
        forward_live_counter_cumulative,
    )

    raw = getattr(child, "_value", None)
    getter = getattr(raw, "get", None)
    if not callable(getter):
        return
    try:
        cumulative = int(getter())
    except (TypeError, ValueError):
        return
    forward_live_counter_cumulative(name, labels, cumulative)


# Materialize bounded alternative outcomes only after an actual observation.
_OBSERVED_COUNTER_OUTCOMES = {
    "bioetl_control_plane_reads_total": ("success", "failed"),
    "bioetl_checkpoint_load_events_total": (
        "loaded",
        "missing",
        "skipped",
        "blocked",
        "failed",
    ),
    "bioetl_checkpoint_save_events_total": ("succeeded", "skipped", "failed"),
    "bioetl_replay_reconstructability_events_total": (
        "reconstructable",
        "not_reconstructable",
    ),
}


class _HistogramObserver(Protocol):
    def observe(self, amount: float) -> None:
        del amount


class _CounterObserver(Protocol):
    def inc(self, amount: float = 1) -> None:
        del amount


class _GaugeObserver(Protocol):
    def set(self, value: float) -> None: ...


class _HistogramMetric(Protocol):
    def labels(self, **labels: str) -> _HistogramObserver: ...

    def observe(self, amount: float) -> None:
        del amount


class _CounterMetric(Protocol):
    def labels(self, **labels: str) -> _CounterObserver: ...

    def inc(self, amount: float = 1) -> None:
        del amount


class _GaugeMetric(Protocol):
    def labels(self, **labels: str) -> _GaugeObserver: ...

    def set(self, value: float) -> None: ...


def _has_declared_labels(metric: object) -> bool | None:
    labelnames = getattr(metric, "_labelnames", None)
    if isinstance(labelnames, tuple | list):
        return bool(labelnames)
    return None


def _reject_unexpected_labels(name: str, labels: MetricLabels) -> None:
    if labels:
        formatted = ", ".join(sorted(labels))
        raise ValueError(
            f"Prometheus metric {name} does not accept labels: {formatted}"
        )


def _require_registered_metric[MetricT](
    *,
    name: str,
    registry: Mapping[str, MetricT],
    metric_kind: str,
) -> MetricT:
    """Return a registered metric or fail loudly on contract drift."""
    metric = registry.get(name)
    if metric is None:
        raise ValueError(
            f"Unknown Prometheus {metric_kind} metric: {name}. "
            f"Register it before emitting runtime observability signals."
        )
    return metric


class PrometheusMetrics(MetricsPort):
    """Prometheus implementation of MetricsPort.

    Uses the generic MetricsPort API with standardized metric names that map
    into ``HISTOGRAMS``, ``COUNTERS``, and ``GAUGES`` registries.

    Extension rule: add new metric definitions in
    ``infrastructure/observability/metrics.py`` and register them in this
    module, rather than creating duplicate domain-level metrics interfaces.
    """

    def __init__(self) -> None:
        self._closed = False

    @override
    def observe_histogram(
        self,
        name: str,
        value: float,
        labels: MetricLabels | None = None,
    ) -> None:
        """Record a histogram observation for the named metric.

        Args:
            name: Identifier name.
            value: Input value.
            labels: Canonical labels dict.
        """
        histogram: _HistogramMetric = _require_registered_metric(
            name=name,
            registry=HISTOGRAMS,
            metric_kind="histogram",
        )
        resolved_labels = resolve_metric_labels(
            normalize_metric_dispatch_labels(name, labels or {})
        )
        if _has_declared_labels(histogram) is False:
            _reject_unexpected_labels(name, resolved_labels)
            histogram.observe(value)
            return
        histogram.labels(**resolved_labels).observe(value)

    @override
    def increment_counter(
        self,
        name: str,
        value: int,
        labels: MetricLabels | None = None,
    ) -> None:
        """Increment a counter metric by the given value.

        Args:
            name: Identifier name.
            value: Input value.
            labels: Canonical labels dict.
        """
        name = _COUNTER_ALIASES.get(name, name)
        counter: _CounterMetric = _require_registered_metric(
            name=name,
            registry=COUNTERS,
            metric_kind="counter",
        )
        resolved_labels = resolve_metric_labels(
            normalize_metric_dispatch_labels(name, labels or {})
        )
        if _has_declared_labels(counter) is False:
            _reject_unexpected_labels(name, resolved_labels)
            counter.inc(value)
            _forward_live_counter_if_needed(name, resolved_labels, counter)
            return
        labeled = counter.labels(**resolved_labels)
        labeled.inc(value)
        _forward_live_counter_if_needed(name, resolved_labels, labeled)
        if value > 0 and resolved_labels.get(
            "status"
        ) in _OBSERVED_COUNTER_OUTCOMES.get(name, ()):
            for status in _OBSERVED_COUNTER_OUTCOMES[name]:
                sibling = dict(resolved_labels, status=status)
                counter.labels(**normalize_metric_dispatch_labels(name, sibling)).inc(0)

    @override
    def set_gauge(
        self,
        name: str,
        value: float,
        labels: MetricLabels | None = None,
    ) -> None:
        """Set a gauge metric to the given value.

        Args:
            name: Identifier name.
            value: Input value.
            labels: Canonical labels dict.
        """
        gauge: _GaugeMetric = _require_registered_metric(
            name=name,
            registry=GAUGES,
            metric_kind="gauge",
        )
        resolved_labels = resolve_metric_labels(
            normalize_metric_dispatch_labels(name, labels or {})
        )
        if name == "bioetl_memory_pressure_state":
            set_memory_pressure_state(value, resolved_labels)
            return
        if _has_declared_labels(gauge) is False:
            _reject_unexpected_labels(name, resolved_labels)
            gauge.set(value)
            return
        gauge.labels(**resolved_labels).set(value)

    @override
    def close(self) -> None:
        """Mark the metrics adapter as closed (idempotent)."""
        if self._closed:
            return
        self._closed = True
