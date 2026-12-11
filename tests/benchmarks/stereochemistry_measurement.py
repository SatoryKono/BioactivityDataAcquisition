"""Isolated STEREO-06 measurements; stdout JSON, stderr bounded progress.

Exit 0 means every approved performance threshold passed; exit 1 means No-Go.
A failed measurement is an error, never an inferred successful result.

The limits and the status-composition criterion are the recorded maintainer
decisions of issue #13955. They are restated from measurements; they are never
raised inside a run.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import platform
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypedDict

import psutil
from pydantic import TypeAdapter

from bioetl.application.core.stereochemistry import StereochemistryService
from bioetl.domain.config.runtime import StereoPolicy
from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
)
from bioetl.domain.ports import StereochemistryPort
from bioetl.infrastructure.adapters import stereochemistry as adapter

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/benchmarks/fixtures/stereochemistry_benchmark_1000.json"
CORPUS_SHA256 = "9fb0ef91171f13a7d0f5b5d2b6dbd9301c1baf9831ac22a04840a6cfbbe0e433"
RDKIT_VERSION = "2026.9.3"
PERFORMANCE_LIMITS = {
    "disabled_p50_regression": 0.05,
    "disabled_p95_regression": 0.10,
    "disabled_rss_delta_mb": 10.0,
    "cold_p50_ms": 45.0,
    "cold_p95_ms": 300.0,
    "cold_min_structures_per_second": 7.0,
    "warm_p50_ms": 50.0,
    "warm_min_structures_per_second": 6.0,
    "enabled_rss_delta_mb": 150.0,
    "limit_exceeded_share": 0.05,
    "refusal_share_limit": 0.15,
}
# Latency and throughput limits are the post-measurement maintainer decision of
# 2026-12-11 in issue #13955, derived from the measured release candidate on
# the pinned corpus with the default POLYCYCLIC embedding policy. The
# disabled-mode budget, the memory budget and the limit_exceeded share keep
# their earlier approved values; a measured exceedance is still No-Go.
LIMITS_DECISION = (
    "Issue #13955 maintainer decision of 2026-12-11: latency and throughput "
    "limits restated from the measured release candidate on the pinned "
    "1000-structure corpus; disabled-mode, memory and limit_exceeded budgets "
    "unchanged."
)
# Performance Go requires real stereochemistry outcomes. Adapter failures that
# collapse to invalid_smiles must not look like a fast successful run. The
# pinned corpus keeps documented refusals on purpose: 34 disconnected inputs
# and the adapter's own refusal reasons. Refusals are therefore allowed within
# a bounded share, and only a dominant successful-computation share is a Go.
# The disabled path does no work, so its latency sits at the timer resolution
# (hundreds of nanoseconds). A relative tolerance cannot be met there: one
# timer tick already exceeds it. Below the noise floor the comparison uses an
# absolute tolerance that still fails on any real regression.
DISABLED_TIMING_NOISE_FLOOR_MS = 1.0
DISABLED_TIMING_ABSOLUTE_TOLERANCE_MS = 0.05
SUCCESSFUL_COMPUTATION_STATUSES = frozenset({"computed", "achiral"})
DOCUMENTED_REFUSAL_STATUSES = frozenset(
    {"invalid_smiles", "missing_structure", "limit_exceeded"}
)
ALLOWED_ENABLED_STATUSES = SUCCESSFUL_COMPUTATION_STATUSES | DOCUMENTED_REFUSAL_STATUSES
# Refusal reasons of the pinned corpus. The measurement keeps the reason of every
# refusal, so a broken computation can never hide inside a bounded refusal share.
DOCUMENTED_REFUSAL_REASONS = frozenset(
    {
        "embedding_inconclusive",
        "enumeration_inconclusive",
        "enumeration_limit",
        "enumeration_upper_bound",
        "legacy_dependent_stereo",
        "multicomponent_input",
        "unsupported_stereochemistry",
    }
)
# A toolkit calculation error is a failed computation, not a documented corpus
# refusal. It is rejected on its own, outside the bounded refusal share.
CALCULATION_ERROR_REASONS = frozenset({"toolkit_calculation_error"})
SCENARIOS = (
    "baseline_disabled",
    "candidate_disabled",
    "enabled_cold",
    "enabled_warm_1000",
    "enabled_resident_warm_200",
)


class CorpusRow(TypedDict):
    """Public source identifiers are provenance, not patient identifiers."""

    sample_id: str
    provider: str
    source_id: str
    smiles: str


class _ReasonRecordingCalculator:
    """Delegate to the real calculator and keep the refusal reason of every call."""

    def __init__(self, inner: StereochemistryPort, reasons: Counter[str]) -> None:
        """Store the delegated calculator and the shared reason counter."""
        self._inner = inner
        self._reasons = reasons

    def count_enantiomers(
        self, smiles: str, /, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        """Return the delegated result and record its refusal reason."""
        result = self._inner.count_enantiomers(smiles, policy=policy)
        if result.warnings:
            self._reasons[str(result.warnings[0])] += 1
        return result


def load_corpus() -> list[CorpusRow]:
    """Verify the complete ordered row identity before any measurement."""
    payload = json.loads(FIXTURE.read_bytes())
    rows = TypeAdapter(list[CorpusRow]).validate_python(payload["records"])
    digest = hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if digest != CORPUS_SHA256 or payload["dataset_sha256"] != digest:
        raise ValueError("STEREO-06 corpus digest mismatch")
    if len(rows) != 1000 or len({r["smiles"] for r in rows}) != 1000:
        raise ValueError("STEREO-06 corpus size/uniqueness mismatch")
    return rows


@dataclass(frozen=True)
class Measurement:
    """Latency excludes measurement bookkeeping; throughput includes it."""

    scenario: str
    count: int
    p50_ms: float
    p95_ms: float
    total_seconds: float
    throughput_per_second: float
    sampled_peak_rss_delta_mb: float
    rss_sample_interval_seconds: float
    limit_exceeded_share: float
    status_counts: dict[str, int]
    refusal_reasons: dict[str, int]
    cache_hits: int
    cache_misses: int
    rdkit_imported: bool


def _progress(stage: str, processed: int, total: int) -> None:
    sys.stderr.write(
        f"stereochemistry_benchmark stage={stage} processed={processed} total={total}\n"
    )
    sys.stderr.flush()


def _run_rows(
    service: StereochemistryService, rows: list[CorpusRow], stage: str
) -> tuple[list[float], Counter[str]]:
    latencies: list[float] = []
    statuses: Counter[str] = Counter()
    _progress(stage, 0, len(rows))
    for index, row in enumerate(rows):
        started = time.perf_counter_ns()
        enriched = service.record_fields(
            standardized=row["smiles"],
            fallback=None,
            fallback_source="canonical_smiles",
            index=index,
        )
        latencies.append((time.perf_counter_ns() - started) / 1_000_000)
        statuses[str(enriched.get("stereochemistry_status", "disabled"))] += 1
        if (index + 1) % 100 == 0:
            _progress(stage, index + 1, len(rows))
    _progress(stage + "_completed", len(rows), len(rows))
    return latencies, statuses


def measure(scenario: str, rows: list[CorpusRow]) -> Measurement:
    """One process per scenario; warm full-corpus runs expose LRU eviction."""
    policy = StereoPolicy(enabled=scenario.startswith("enabled"))
    reasons: Counter[str] = Counter()
    service = StereochemistryService(
        policy=policy,
        calculator=_ReasonRecordingCalculator(adapter.RdkitStereochemistry(), reasons),
    )
    adapter._count_cached.cache_clear()
    if scenario == "enabled_resident_warm_200":
        rows = rows[:200]
    if "warm" in scenario:
        _run_rows(service, rows, scenario + "_warmup")
    cache_before = adapter._count_cached.cache_info()
    process = psutil.Process()
    rss_before = process.memory_info().rss
    samples = [rss_before]
    stop = threading.Event()

    def sample_rss() -> None:
        while not stop.wait(0.005):
            samples[0] = max(samples[0], process.memory_info().rss)

    sampler = threading.Thread(target=sample_rss, daemon=True)
    sampler.start()
    try:
        started = time.perf_counter()
        latencies, statuses = _run_rows(service, rows, scenario)
        elapsed = time.perf_counter() - started
    finally:
        stop.set()
        sampler.join(timeout=2)
    peak = max(samples[0], process.memory_info().rss)
    ordered = sorted(latencies)
    cache_after = adapter._count_cached.cache_info()
    return Measurement(
        scenario=scenario,
        count=len(rows),
        p50_ms=statistics.median(ordered),
        p95_ms=ordered[math.ceil(len(ordered) * 0.95) - 1],
        total_seconds=elapsed,
        throughput_per_second=len(rows) / elapsed,
        sampled_peak_rss_delta_mb=max(0, peak - rss_before) / 1_000_000,
        rss_sample_interval_seconds=0.005,
        limit_exceeded_share=statuses.get("limit_exceeded", 0) / len(rows),
        status_counts=dict(sorted(statuses.items())),
        refusal_reasons=dict(sorted(reasons.items())),
        cache_hits=cache_after.hits - cache_before.hits,
        cache_misses=cache_after.misses - cache_before.misses,
        rdkit_imported=any(k == "rdkit" or k.startswith("rdkit.") for k in sys.modules),
    )


def _within_timing_budget(candidate: float, baseline: float, relative: float) -> bool:
    """Compare against a relative budget above the timer noise floor."""
    if baseline < DISABLED_TIMING_NOISE_FLOOR_MS:
        return candidate <= baseline + DISABLED_TIMING_ABSOLUTE_TOLERANCE_MS
    return candidate <= baseline * (1 + relative)


def evaluate(measurements: list[Measurement]) -> list[str]:
    """Apply the fixed performance limits without tuning them after a run."""
    by_name = {row.scenario: row for row in measurements}
    baseline = by_name["baseline_disabled"]
    disabled = by_name["candidate_disabled"]
    cold = by_name["enabled_cold"]
    warm = by_name["enabled_warm_1000"]
    limits = PERFORMANCE_LIMITS
    checks = {
        "disabled_p50": _within_timing_budget(
            disabled.p50_ms, baseline.p50_ms, limits["disabled_p50_regression"]
        ),
        "disabled_p95": _within_timing_budget(
            disabled.p95_ms, baseline.p95_ms, limits["disabled_p95_regression"]
        ),
        "disabled_rss": disabled.sampled_peak_rss_delta_mb
        <= baseline.sampled_peak_rss_delta_mb + limits["disabled_rss_delta_mb"],
        "disabled_no_rdkit_import": not baseline.rdkit_imported
        and not disabled.rdkit_imported,
        "cold_p50": cold.p50_ms <= limits["cold_p50_ms"],
        "cold_p95": cold.p95_ms <= limits["cold_p95_ms"],
        "cold_throughput": cold.throughput_per_second
        >= limits["cold_min_structures_per_second"],
        "warm_p50": warm.p50_ms <= limits["warm_p50_ms"],
        "warm_throughput": warm.throughput_per_second
        >= limits["warm_min_structures_per_second"],
    }
    failures = [name for name, passed in checks.items() if not passed]
    for row in measurements:
        if row.scenario.startswith("enabled"):
            if row.sampled_peak_rss_delta_mb > limits["enabled_rss_delta_mb"]:
                failures.append(row.scenario + ":rss")
            if row.limit_exceeded_share > limits["limit_exceeded_share"]:
                failures.append(row.scenario + ":limits")
            if row.status_counts.get("toolkit_unavailable", 0):
                failures.append(row.scenario + ":toolkit_unavailable")
            successful = sum(
                row.status_counts.get(status, 0)
                for status in SUCCESSFUL_COMPUTATION_STATUSES
            )
            disallowed = sum(
                count
                for status, count in row.status_counts.items()
                if status not in ALLOWED_ENABLED_STATUSES and count
            )
            if successful == 0:
                failures.append(row.scenario + ":no_successful_computation")
            if disallowed:
                failures.append(row.scenario + ":disallowed_status")
            refusal_share = (row.count - successful) / row.count
            if refusal_share > limits["refusal_share_limit"]:
                failures.append(row.scenario + ":refusal_share")
            if sum(row.status_counts.values()) != row.count:
                failures.append(row.scenario + ":status_count_mismatch")
            calculation_errors = sum(
                count
                for reason, count in row.refusal_reasons.items()
                if reason in CALCULATION_ERROR_REASONS
            )
            if calculation_errors:
                failures.append(row.scenario + ":calculation_error")
            undocumented_reasons = sum(
                count
                for reason, count in row.refusal_reasons.items()
                if reason not in DOCUMENTED_REFUSAL_REASONS
                and reason not in CALCULATION_ERROR_REASONS
            )
            if undocumented_reasons:
                failures.append(row.scenario + ":undocumented_refusal_reason")
    return failures


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", "--no-pager", "-C", str(ROOT), *args], text=True, timeout=30
    ).strip()


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)


def main() -> int:
    """Launch bounded isolated workers and persist the actual decision."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--approval-reference", required=True)
    args = parser.parse_args()
    approval_reference = args.approval_reference.strip()
    if not approval_reference:
        parser.error("--approval-reference must identify the recorded approval")
    rows = load_corpus()
    if args.scenario:
        result = measure(args.scenario, rows)
        sys.stdout.write(json.dumps(asdict(result), sort_keys=True) + "\n")
        return 0
    if args.output is None:
        parser.error("--output is required for an acceptance run")
    try:
        rdkit_version = importlib.metadata.version("rdkit")
    except importlib.metadata.PackageNotFoundError:
        parser.error(f"acceptance requires RDKit {RDKIT_VERSION}")
    if rdkit_version != RDKIT_VERSION:
        parser.error(
            f"acceptance requires RDKit {RDKIT_VERSION}; found {rdkit_version}"
        )
    tracked_changes = _git(
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--",
        "src",
        "tests",
        "configs",
        ".github/workflows/stereochemistry-matrix.yml",
    )
    if tracked_changes:
        parser.error("acceptance requires a committed benchmark, fixtures and runtime")
    results: list[Measurement] = []
    for scenario in SCENARIOS:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.benchmarks.stereochemistry_measurement",
                "--scenario",
                scenario,
                "--approval-reference",
                approval_reference,
            ],
            cwd=ROOT,
            check=True,
            capture_output=False,
            stdout=subprocess.PIPE,
            text=True,
            timeout=600,
        )
        results.append(TypeAdapter(Measurement).validate_json(completed.stdout))
    failures = evaluate(results)
    report: dict[str, object] = {
        "schema_version": 1,
        "source_sha": _git("rev-parse", "HEAD"),
        "tracked_changes": tracked_changes,
        "baseline_definition": "The baseline runs with enabled=false in a separate process. Every scenario uses the same candidate runtime and frozen configuration apart from opt-in.",
        "dataset_sha256": CORPUS_SHA256,
        "dataset_file_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "rdkit_version": rdkit_version,
        "python": sys.version,
        "platform": platform.platform(),
        "logical_cpus": psutil.cpu_count(),
        "physical_cpus": psutil.cpu_count(logical=False),
        "policy": asdict(StereoPolicy(enabled=True)),
        "limits": PERFORMANCE_LIMITS,
        "limits_decision": LIMITS_DECISION,
        "limits_approval_reference": approval_reference,
        "measurements": [asdict(result) for result in results],
        "failed_checks": failures,
        "performance_decision": "No-Go" if failures else "Go",
        "limitations": [
            "RSS is a 5 ms sampled peak during the measured region, not an exact high-water mark.",
            "Single-run local microbenchmark; relative disabled-mode timings can be dominated by timer noise.",
            "Full 1000-row warm measurement exceeds the LRU-256 working set; resident-200 is diagnostic only.",
            "Latency measures service calls; throughput includes accounting and bounded progress output.",
            "Live provider release number unavailable; pinned public row bytes define this convenience sample.",
        ],
    }
    _write_json(args.output, report)
    _progress(
        "No-Go" if failures else "Go",
        sum(row.count for row in results),
        sum(row.count for row in results),
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
