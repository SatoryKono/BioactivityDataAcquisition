"""Corpus provenance and gate tests, not invented performance evidence.

Synthetic Measurement values below exercise gate boundaries only. Real timing
and RSS results come exclusively from the isolated measurement command.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters import stereochemistry as adapter
from tests.benchmarks.stereochemistry_measurement import (
    FIXTURE,
    LIMITS_DECISION,
    PERFORMANCE_LIMITS,
    ROOT,
    SCENARIOS,
    Measurement,
    evaluate,
    load_corpus,
    main,
    measure,
)

pytestmark = pytest.mark.repo_backed


def test_pinned_public_corpus_provenance() -> None:
    rows = load_corpus()
    assert Counter(row["provider"] for row in rows) == {"chembl": 980, "pubchem": 20}
    assert len({row["sample_id"] for row in rows}) == 1000
    assert all(
        set(row) == {"sample_id", "provider", "source_id", "smiles"} for row in rows
    )
    metadata = json.loads(FIXTURE.read_bytes())
    assert len(metadata["sources"]) == 2
    for source in metadata["sources"]:
        assert source["url"].startswith("https://")
        assert len(source["response_sha256"]) == 64
        assert source["attribution"] and source["license"] and source["policy_url"]


def test_disabled_mode_does_not_call_toolkit(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden() -> None:
        raise AssertionError("Disabled calculation must not load RDKit")

    monkeypatch.setattr(adapter, "_load_rdkit", forbidden)
    result = measure("candidate_disabled", load_corpus())
    assert result.status_counts == {"disabled": 1000}
    assert result.count == 1000
    assert result.cache_hits == result.cache_misses == 0


def _passing_measurements() -> list[Measurement]:
    rows: list[Measurement] = []
    for name in SCENARIOS:
        count = 200 if "200" in name else 1000
        status_counts = (
            {"computed": count} if name.startswith("enabled") else {"disabled": count}
        )
        rows.append(
            Measurement(
                scenario=name,
                count=count,
                p50_ms=0.001,
                p95_ms=0.002,
                total_seconds=1.0,
                throughput_per_second=1000.0,
                sampled_peak_rss_delta_mb=1.0,
                rss_sample_interval_seconds=0.005,
                limit_exceeded_share=0,
                status_counts=status_counts,
                refusal_reasons={},
                cache_hits=0,
                cache_misses=0,
                rdkit_imported=name.startswith("enabled"),
            )
        )
    return rows


def test_gate_accepts_values_within_all_configured_limits() -> None:
    assert evaluate(_passing_measurements()) == []
    assert PERFORMANCE_LIMITS["limit_exceeded_share"] == 0.05
    assert PERFORMANCE_LIMITS["cold_p95_ms"] == 300.0
    assert PERFORMANCE_LIMITS["cold_p50_ms"] == 45.0
    assert PERFORMANCE_LIMITS["cold_min_structures_per_second"] == 7.0
    assert PERFORMANCE_LIMITS["warm_p50_ms"] == 50.0
    assert PERFORMANCE_LIMITS["warm_min_structures_per_second"] == 6.0
    assert PERFORMANCE_LIMITS["refusal_share_limit"] == 0.15
    assert LIMITS_DECISION.startswith("Issue #13955 maintainer decision")


@pytest.mark.parametrize(
    ("index", "field", "value", "failure"),
    [
        (1, "p50_ms", 0.06, "disabled_p50"),
        (1, "p95_ms", 0.06, "disabled_p95"),
        (1, "sampled_peak_rss_delta_mb", 12.0, "disabled_rss"),
        (2, "p50_ms", 45.1, "cold_p50"),
        (2, "p95_ms", 300.1, "cold_p95"),
        (2, "throughput_per_second", 6.9, "cold_throughput"),
        (3, "p50_ms", 50.1, "warm_p50"),
        (3, "throughput_per_second", 5.9, "warm_throughput"),
        (2, "sampled_peak_rss_delta_mb", 151.0, "enabled_cold:rss"),
        (2, "limit_exceeded_share", 0.051, "enabled_cold:limits"),
    ],
)
def test_gate_rejects_every_exceeded_budget(
    index: int, field: str, value: float, failure: str
) -> None:
    rows = _passing_measurements()
    rows[index] = replace(rows[index], **{field: value})
    assert failure in evaluate(rows)


def test_disabled_timing_budget_ignores_timer_noise_below_the_floor() -> None:
    """A sub-millisecond baseline cannot satisfy a relative tolerance at all."""
    rows = _passing_measurements()
    rows[0] = replace(rows[0], p50_ms=0.0006, p95_ms=0.0006)
    rows[1] = replace(rows[1], p50_ms=0.001, p95_ms=0.001)
    assert evaluate(rows) == []


def test_disabled_timing_budget_still_fails_a_real_absolute_regression() -> None:
    rows = _passing_measurements()
    rows[0] = replace(rows[0], p50_ms=0.0006, p95_ms=0.0006)
    rows[1] = replace(rows[1], p50_ms=0.2, p95_ms=0.2)
    failures = evaluate(rows)
    assert "disabled_p50" in failures
    assert "disabled_p95" in failures


def test_disabled_timing_budget_keeps_the_relative_rule_above_the_floor() -> None:
    rows = _passing_measurements()
    rows[0] = replace(rows[0], p50_ms=10.0, p95_ms=10.0)
    rows[1] = replace(rows[1], p50_ms=10.6, p95_ms=11.5)
    failures = evaluate(rows)
    assert "disabled_p50" in failures
    assert "disabled_p95" in failures


def test_missing_toolkit_cannot_look_like_fast_success() -> None:
    rows = _passing_measurements()
    rows[2] = replace(rows[2], status_counts={"toolkit_unavailable": 1000})
    assert "enabled_cold:toolkit_unavailable" in evaluate(rows)
    assert "enabled_cold:no_successful_computation" in evaluate(rows)
    assert "enabled_cold:disallowed_status" in evaluate(rows)


def test_invalid_smiles_only_cannot_look_like_fast_success() -> None:
    rows = _passing_measurements()
    for index, row in enumerate(rows):
        if row.scenario.startswith("enabled"):
            rows[index] = replace(row, status_counts={"invalid_smiles": row.count})
    failures = evaluate(rows)
    assert "enabled_cold:no_successful_computation" in failures
    assert "enabled_cold:refusal_share" in failures
    assert "enabled_warm_1000:no_successful_computation" in failures
    assert "enabled_resident_warm_200:refusal_share" in failures


def test_documented_refusals_are_allowed_within_the_bounded_share() -> None:
    """The pinned corpus keeps documented refusals; they must not fail the gate."""
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={
            "computed": 800,
            "achiral": 100,
            "invalid_smiles": 90,
            "limit_exceeded": 10,
        },
        limit_exceeded_share=0.01,
    )
    assert evaluate(rows) == []


def test_refusal_share_above_the_ceiling_fails_the_gate() -> None:
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={"computed": 800, "invalid_smiles": 200},
    )
    assert "enabled_cold:refusal_share" in evaluate(rows)


def test_undocumented_status_still_fails_the_gate() -> None:
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={"computed": 900, "unexpected_status": 100},
    )
    assert "enabled_cold:disallowed_status" in evaluate(rows)


def test_enabled_gate_allows_bounded_limit_exceeded_with_success() -> None:
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={"computed": 900, "achiral": 60, "limit_exceeded": 40},
        limit_exceeded_share=0.04,
    )
    assert evaluate(rows) == []


def test_documented_corpus_refusals_stay_inside_the_bounded_share() -> None:
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={"computed": 910, "invalid_smiles": 90},
        refusal_reasons={"multicomponent_input": 90},
    )
    assert evaluate(rows) == []


def test_toolkit_calculation_error_is_rejected_outside_the_refusal_share() -> None:
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={"computed": 999, "invalid_smiles": 1},
        refusal_reasons={"toolkit_calculation_error": 1},
    )
    failures = evaluate(rows)
    assert "enabled_cold:calculation_error" in failures
    assert "enabled_cold:undocumented_refusal_reason" not in failures


def test_undocumented_refusal_reason_is_rejected() -> None:
    rows = _passing_measurements()
    rows[2] = replace(
        rows[2],
        status_counts={"computed": 999, "invalid_smiles": 1},
        refusal_reasons={"mirror_inconclusive": 1},
    )
    failures = evaluate(rows)
    assert "enabled_cold:undocumented_refusal_reason" in failures
    assert "enabled_cold:calculation_error" not in failures


def test_disabled_import_gate_and_worker_output_contract() -> None:
    rows = _passing_measurements()
    rows[1] = replace(rows[1], rdkit_imported=True)
    assert "disabled_no_rdkit_import" in evaluate(rows)
    environment = dict(
        os.environ, PYTHONPATH=str(ROOT / "src") + os.pathsep + str(ROOT)
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.benchmarks.stereochemistry_measurement",
            "--scenario",
            "candidate_disabled",
            "--approval-reference",
            "synthetic-worker-contract-reference",
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = json.loads(result.stdout)
    assert output["rdkit_imported"] is False
    assert output["status_counts"] == {"disabled": 1000}
    assert "processed=0 total=1000" in result.stderr
    assert "candidate_disabled_completed processed=1000 total=1000" in result.stderr


def test_acceptance_requires_a_recorded_approval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["stereochemistry_measurement", "--output", str(tmp_path / "performance.json")],
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "--approval-reference" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
