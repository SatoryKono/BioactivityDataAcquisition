"""Regression coverage for two-hour Prometheus window qualification."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.ops.observability import check_prometheus_rules_health as window
from scripts.ops.observability import validate_live_observability as live

pytestmark = pytest.mark.unit

END = 10_000


def _data(query, *, drop=None):
    metric = query.split("{")[0]
    name = next(
        (
            k
            for k, v in {
                **window._RULE_OBSERVATIONS,
                **window._NOTIFIER_OBSERVATIONS,
            }.items()
            if v == metric
        ),
        "up",
    )
    values = []
    for i in range(-1, 481):
        t = END - window.STABILITY_SECONDS + 15 * i - 2
        evaluation = (i + 2) // 2
        value = {
            "up": 1,
            "iterations": evaluation,
            "duration": 1 if i < 460 else 8,
            "failures": 0,
            "missed": 0,
            "evaluation": t - i % 2 * 15,
            "interval": 30,
            "sent": evaluation,
            "dropped": 0,
            "errors": 0,
            "queue": 0,
            "capacity": 100,
            "discovered": 1,
            "started": 100,
            "reloaded": 110,
        }[name]
        if drop and drop[0] == name:
            if drop[1] == "missing" and i == 200:
                continue
            if drop[1] == "reset" and i >= 200:
                value -= 100
            if drop[1] in ("prior", "increment"):
                value = 5 if drop[1] == "increment" and i == 480 else 4
            elif i == 200 and drop[1] not in {"missing", "reset"}:
                value = drop[1]
        values.append([t, str(value)])
    return {
        "metric": {
            "job": "prometheus",
            "rule_group": "/etc/prometheus/rules/test.yml;test",
        },
        "values": values,
    }


def _replay(monkeypatch, drop=None):
    monkeypatch.setattr(
        window, "_expected", lambda root: ({"prometheus": 15}, {"test.yml;test": 30})
    )

    def fetch(url, timeout):
        args = parse_qs(urlsplit(url).query)
        assert args["time"] == [str(END)]
        assert args["query"][0].endswith("[7230s]")
        return {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [_data(args["query"][0], drop=drop)],
            },
        }

    return window.observe_stability(live.REPO_ROOT, fetch, "http://test", 3, END)


def test_distinct_evaluations_and_raw_coverage(monkeypatch):
    report = _replay(monkeypatch)
    assert report["ok"] is True
    assert report["targets"]["prometheus"] == {"observed": 480, "up": 480}
    g = report["groups"]["test.yml;test"]
    assert g["expected"] == g["attempts"] == g["observed"] == 240
    assert g["max_s"] == 8 and g["p95_s"] == 1 and g["p95_under_30_percent"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("up", 0),
        ("duration", 32),
        ("queue", 100),
        ("discovered", 0),
        ("reloaded", 220),
        ("started", 200),
    ],
)
def test_window_rejects_failure_even_after_recovery(monkeypatch, name, value):
    assert not _replay(monkeypatch, (name, value))["ok"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("up", "missing"),
        ("evaluation", "missing"),
        ("duration", "NaN"),
        ("sent", "reset"),
        ("iterations", "reset"),
        ("interval", 60),
        ("missed", "missing"),
    ],
)
def test_unobservable_window_is_not_healthy(monkeypatch, name, value):
    with pytest.raises(ValueError):
        _replay(monkeypatch, (name, value))


@pytest.mark.parametrize("metric", ["errors", "dropped", "missed", "failures"])
def test_window_detects_increments_without_penalizing_prior_history(
    monkeypatch, metric
):
    assert _replay(monkeypatch, (metric, "prior"))["ok"]
    assert not _replay(monkeypatch, (metric, "increment"))["ok"]


@pytest.mark.parametrize("rows", [[], [{"metric": {"job": "test"}, "values": []}] * 2])
def test_missing_or_duplicate_series_fail_closed(monkeypatch, rows):
    monkeypatch.setattr(
        live,
        "_fetch_json",
        lambda *args: {
            "status": "success",
            "data": {"resultType": "matrix", "result": rows},
        },
    )
    result = live.check_stability_window("http://test", 5)
    assert result.status == "fail"
    assert result.details["reason"]


def test_default_validation_is_separate_from_long_window(monkeypatch):
    def passed(*args, **kwargs):
        return live.ValidationResult("health", "pass", "ready")

    for step in (
        "prometheus_health",
        "prometheus_targets",
        "prometheus_metrics",
        "prometheus_query",
        "prometheus_rules_health",
        "grafana_health",
        "grafana_datasources",
        "grafana_dashboards",
    ):
        monkeypatch.setattr(live, "check_" + step, passed)
    monkeypatch.setattr(live, "_fetch_json", lambda *args: {"status": "error"})
    params = ("http://p", "http://g", "u", "p", 1)
    assert live.run_validation(*params).summary["passed"] == 8
    report = live.run_validation(*params, stability_2h=True)
    assert report.summary["total_checks"] == 9
    assert report.summary["failed"] == 1
    assert report.results[-1].check_name == "prometheus_stability_2h"
