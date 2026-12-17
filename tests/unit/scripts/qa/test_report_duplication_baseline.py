# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
from __future__ import annotations

from pathlib import Path

import pytest

import re

from scripts.engineering.qa import report_duplication_baseline as report
from scripts.engineering.qa.report_duplication_baseline import _build_payload
from scripts.engineering.qa.report_duplication_baseline import (
    _build_reduction_leverage_ranking,
)
from scripts.engineering.qa.report_duplication_baseline import _build_trend_summary
from scripts.engineering.qa.report_duplication_baseline import (
    _filter_clusters_by_module_patterns,
)
from scripts.engineering.qa.report_duplication_baseline import (
    _parse_pylint_duplicate_output,
)
from scripts.engineering.qa.report_duplication_baseline import _render_markdown
from scripts.engineering.qa.report_duplication_baseline import _top_duplicate_pairs
from scripts.engineering.qa.report_duplication_baseline import DuplicateCluster
from scripts.engineering.qa.report_duplication_baseline import DuplicateModuleRef
from scripts.engineering.qa.report_duplication_baseline import TargetDuplicationReport


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "src/bioetl/application/services/workflow/__init__.py",
        "src/bioetl/application/services/workflow/__init__",
        "bioetl.application.services.workflow.__init__",
    ],
)
def test_package_entry_noise_supports_pylint_path_variants(path: str) -> None:
    """Pylint's platform-specific report path must not hide real module pairs."""
    cluster = DuplicateCluster(
        path=path,
        line=1,
        modules=(
            DuplicateModuleRef(
                module="bioetl.application.alpha", start_line=1, end_line=5
            ),
            DuplicateModuleRef(
                module="bioetl.application.beta", start_line=6, end_line=10
            ),
        ),
    )

    assert not report._is_package_entry_report_noise(cluster)


def test_package_entry_noise_keeps_real_package_export_comparisons() -> None:
    """A compared package entry remains actionable even if it owns the report."""
    cluster = DuplicateCluster(
        path="bioetl.application.services.workflow.__init__",
        line=1,
        modules=(
            DuplicateModuleRef(
                module="bioetl.application.services.workflow.__init__",
                start_line=1,
                end_line=5,
            ),
            DuplicateModuleRef(
                module="bioetl.application.beta", start_line=6, end_line=10
            ),
        ),
    )

    assert not report._is_package_entry_report_noise(cluster)


@pytest.mark.parametrize(
    "path",
    [
        r"src\bioetl\infrastructure\adapters\uniprot\__init__.py",
        "src/bioetl/infrastructure/adapters/decorators/circuit_breaker.py",
    ],
)
@pytest.mark.parametrize(
    ("left_module", "expected_category", "retained"),
    [
        (
            "bioetl.infrastructure.adapters.decorators.circuit_breaker",
            "behavior_bearing_candidate",
            True,
        ),
        (
            "bioetl.infrastructure.adapters.decorators.__init__",
            "export_facade_or_package_barrel",
            False,
        ),
    ],
)
def test_facade_category_filter_depends_on_compared_modules(
    path: str,
    left_module: str,
    expected_category: str,
    retained: bool,
) -> None:
    cluster = DuplicateCluster(
        path=path,
        line=1,
        modules=(
            DuplicateModuleRef(module=left_module, start_line=78, end_line=111),
            DuplicateModuleRef(
                module="bioetl.infrastructure.adapters.decorators.retry",
                start_line=81,
                end_line=118,
            ),
        ),
    )

    assert report._cluster_actionability_category(cluster) == expected_category
    clusters = [cluster]
    assert report._filter_clusters_by_actionability_categories(
        clusters,
        exclude_actionability_categories=frozenset({"export_facade_or_package_barrel"}),
    ) == (clusters if retained else [])


@pytest.mark.parametrize(
    ("suffix", "package_scanned", "excluded"),
    [("", True, True), (".__init__", True, True), ("", False, False)],
)
def test_facade_filter_resolves_a_compared_package_initializer_in_scan_scope(
    tmp_path: Path, suffix: str, package_scanned: bool, excluded: bool
) -> None:
    source_root = tmp_path / "src"
    services = source_root / "bioetl" / "application" / "services"
    lineage = services / "lineage"
    lineage.mkdir(parents=True)
    (lineage / "__init__.py").touch()
    other = services / "other"
    other.mkdir()
    compared_package = "bioetl.application.services.lineage"
    stdout = "\n".join(
        (
            f"{lineage / '_metadata_coordinator_helpers.py'}:1:0: "
            "R0801: Similar lines in 2 files",
            f"=={compared_package}.lineage_inspection_service:[23:29]",
            f"=={compared_package}{suffix}:[14:20]",
        )
    )

    clusters = report._parse_pylint_duplicate_output(
        stdout, source_root=source_root, scan_root=lineage if package_scanned else other
    )

    assert len(clusters) == 1
    assert clusters[0].modules[1].module == f"{compared_package}{suffix}"
    assert report._filter_clusters_by_actionability_categories(
        clusters,
        exclude_actionability_categories=frozenset({"export_facade_or_package_barrel"}),
    ) == ([] if excluded else clusters)


def test_report_duplication_baseline_main_accepts_dispatcher_argv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanned_targets: list[str] = []

    def _scan_target(
        target: str,
        **_kwargs: object,
    ) -> TargetDuplicationReport:
        scanned_targets.append(target)
        return TargetDuplicationReport(
            target=target,
            returncode=0,
            duplicate_count=0,
            clusters=(),
            raw_duplicate_count=0,
        )

    written_paths: list[str] = []
    monkeypatch.setattr(report, "_scan_target", _scan_target)
    monkeypatch.setattr(
        report,
        "_write_text",
        lambda path, _content, *, root: written_paths.append(Path(path).as_posix()),
    )

    result = report.main(
        [
            "--targets",
            "src/bioetl/domain",
            "--json-out",
            "reports/quality/test-duplication.json",
            "--md-out",
            "reports/quality/test-duplication.md",
            "--max-duplicate-clusters",
            "0",
        ]
    )

    assert result == 0
    assert scanned_targets == ["src/bioetl/domain"]
    assert written_paths == [
        "reports/quality/test-duplication.json",
        "reports/quality/test-duplication.md",
    ]


def test_parallel_scans_preserve_reports_and_zero_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from threading import Event

    second_started = Event()
    written: dict[str, str] = {}

    def scan(target: str, **kwargs: object) -> TargetDuplicationReport:
        assert kwargs["timeout_seconds"] == 120
        if target == "first":
            assert second_started.wait(timeout=5)
        else:
            second_started.set()
        count = int(target == "second")
        return TargetDuplicationReport(target, 8 if count else 0, count, ())

    def capture(path: Path, content: str, *, root: Path) -> None:
        written[path.suffix] = content

    monkeypatch.setattr(report, "_scan_target", scan)
    monkeypatch.setattr(report, "_write_text", capture)
    args = [
        "--targets",
        "first",
        "second",
        "--timeout-seconds",
        "120",
        "--max-duplicate-clusters",
        "0",
    ]
    assert report.main([*args, "--jobs", "2"]) == 1
    parallel = written.copy()
    assert set(parallel) == {".json", ".md"}
    written.clear()
    assert report.main(args) == 1
    assert written == parallel


def test_parallel_scan_failure_does_not_publish_partial_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def scan(target: str, **kwargs: object) -> TargetDuplicationReport:
        if target == "broken":
            raise RuntimeError("scan failed")
        return TargetDuplicationReport(target, 0, 0, ())

    monkeypatch.setattr(report, "_scan_target", scan)
    monkeypatch.setattr(report, "_write_text", lambda *a, **kw: pytest.fail("write"))
    with pytest.raises(RuntimeError, match="scan failed"):
        report.main(["--targets", "clean", "broken", "--jobs", "2"])


def test_parse_pylint_duplicate_output_extracts_clusters() -> None:
    stdout = """
************* Module bioetl.application.foo
src\\bioetl\\application\\foo.py:10:0: R0801: Similar lines in 2 files
==bioetl.application.foo:[10:20]
==bioetl.application.bar:[30:40]
some duplicate text
src\\bioetl\\application\\baz.py:21:0: R0801: Similar lines in 2 files
==bioetl.application.baz:[21:28]
==bioetl.application.qux:[50:57]
""".strip()

    clusters = _parse_pylint_duplicate_output(stdout)

    assert len(clusters) == 2
    assert clusters[0].path.replace("\\", "/") == "src/bioetl/application/foo.py"
    assert clusters[0].line == 10
    assert [m.module for m in clusters[0].modules] == [
        "bioetl.application.foo",
        "bioetl.application.bar",
    ]
    assert clusters[1].path.replace("\\", "/") == "src/bioetl/application/baz.py"
    assert clusters[1].line == 21


def test_render_markdown_includes_targets_and_interpretation_note() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/application",
        returncode=8,
        duplicate_count=1,
        clusters=(
            DuplicateCluster(
                path="src/bioetl/application/foo.py",
                line=10,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.application.foo",
                        start_line=10,
                        end_line=20,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.application.bar",
                        start_line=30,
                        end_line=40,
                    ),
                ),
            ),
        ),
    )

    markdown = _render_markdown([report])

    assert "# Duplication Baseline Report" in markdown
    assert "mode: report-only" in markdown
    assert "facades, export barrels, and compatibility shims" in markdown
    assert "`src/bioetl/application`" in markdown
    assert "`src/bioetl/application/foo.py:10`" in markdown


def test_render_markdown_includes_fail_fast_budget_when_requested() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/application/services/control_plane",
        returncode=0,
        duplicate_count=0,
        clusters=(),
        raw_duplicate_count=0,
    )

    markdown = _render_markdown([report], max_duplicate_clusters=0)

    assert "mode: fail-fast" in markdown
    assert "max_duplicate_clusters: 0" in markdown


def test_filter_clusters_by_module_patterns_excludes_normalized_modules() -> None:
    clusters = [
        DuplicateCluster(
            path="src/bioetl/application/core/transformer_runtime/__init__.py",
            line=1,
            modules=(
                DuplicateModuleRef(
                    module="bioetl.application.core.transformer_runtime.__init__",
                    start_line=1,
                    end_line=10,
                ),
                DuplicateModuleRef(
                    module="bioetl.application.core.transformer_runtime.state",
                    start_line=10,
                    end_line=20,
                ),
            ),
        ),
        DuplicateCluster(
            path="src/bioetl/application/core/base_transformer.py",
            line=20,
            modules=(
                DuplicateModuleRef(
                    module="bioetl.application.core.base_transformer",
                    start_line=20,
                    end_line=30,
                ),
                DuplicateModuleRef(
                    module="bioetl.application.core.batch_transformer_state",
                    start_line=40,
                    end_line=50,
                ),
            ),
        ),
    ]

    filtered = _filter_clusters_by_module_patterns(
        clusters,
        exclude_module_patterns=(re.compile(r"\.__init__$"),),
    )

    assert len(filtered) == 1
    assert filtered[0].path == "src/bioetl/application/core/base_transformer.py"


def test_render_markdown_surfaces_raw_counts_when_normalized() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/application/core",
        returncode=8,
        duplicate_count=1,
        clusters=(
            DuplicateCluster(
                path="src/bioetl/application/core/foo.py",
                line=10,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.application.core.foo",
                        start_line=10,
                        end_line=20,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.application.core.bar",
                        start_line=30,
                        end_line=40,
                    ),
                ),
            ),
        ),
        raw_duplicate_count=2,
    )

    markdown = _render_markdown(
        [report],
        exclude_module_patterns=(r"\.__init__$",),
    )

    assert "normalized_view: enabled" in markdown
    assert "total_raw_duplicate_clusters: 2" in markdown
    assert "excluded duplicate clusters: 1" in markdown


def test_build_trend_summary_compares_against_previous_snapshot() -> None:
    history_records = [
        {
            "snapshot_date": "2026-03-23",
            "summary": {"total_duplicate_clusters": 5},
            "targets": [
                {"target": "src/bioetl/application/core", "duplicate_count": 3},
                {
                    "target": "src/bioetl/composition/factories/pipeline",
                    "duplicate_count": 2,
                },
            ],
        }
    ]

    trend = _build_trend_summary(
        history_records=history_records,
        current_targets=[
            {"target": "src/bioetl/application/core", "duplicate_count": 4},
            {
                "target": "src/bioetl/composition/factories/pipeline",
                "duplicate_count": 1,
            },
        ],
        snapshot_date="2026-03-24",
        total_duplicate_clusters=5,
    )

    assert trend["status"] == "compared_to_previous"
    assert trend["previous_snapshot_date"] == "2026-03-23"
    assert trend["total_duplicate_cluster_delta"] == 0
    rows = trend["targets"]
    assert rows[0]["delta_duplicate_count"] == 1
    assert rows[1]["delta_duplicate_count"] == -1


def test_build_trend_summary_ignores_same_day_rerun_entries() -> None:
    history_records = [
        {
            "snapshot_date": "2026-03-23",
            "summary": {"total_duplicate_clusters": 5},
            "targets": [
                {"target": "src/bioetl/application/core", "duplicate_count": 3},
            ],
        },
        {
            "snapshot_date": "2026-03-24",
            "summary": {"total_duplicate_clusters": 4},
            "targets": [
                {"target": "src/bioetl/application/core", "duplicate_count": 4},
            ],
        },
    ]

    trend = _build_trend_summary(
        history_records=history_records,
        current_targets=[
            {"target": "src/bioetl/application/core", "duplicate_count": 4},
        ],
        snapshot_date="2026-03-24",
        total_duplicate_clusters=4,
    )

    assert trend["status"] == "compared_to_previous"
    assert trend["previous_snapshot_date"] == "2026-03-23"
    assert trend["total_duplicate_cluster_delta"] == -1


def test_render_markdown_includes_trend_section_when_available() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/application/core",
        returncode=8,
        duplicate_count=1,
        clusters=(),
        raw_duplicate_count=1,
    )

    markdown = _render_markdown(
        [report],
        trend_summary={
            "status": "compared_to_previous",
            "previous_snapshot_date": "2026-03-23",
            "total_duplicate_cluster_delta": 0,
            "targets": [
                {
                    "target": "src/bioetl/application/core",
                    "current_duplicate_count": 1,
                    "previous_duplicate_count": 1,
                    "delta_duplicate_count": 0,
                }
            ],
        },
    )

    assert "## Trend vs Previous Snapshot" in markdown
    assert "previous snapshot: `2026-03-23`" in markdown
    assert "| `src/bioetl/application/core` | 1 | 1 | +0 |" in markdown


def test_render_markdown_handles_missing_total_delta_in_trend_summary() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/application/services/control_plane",
        returncode=8,
        duplicate_count=12,
        clusters=(),
        raw_duplicate_count=12,
    )

    markdown = _render_markdown(
        [report],
        trend_summary={
            "status": "compared_to_previous",
            "previous_snapshot_date": "2026-03-24",
            "total_duplicate_cluster_delta": None,
            "targets": [
                {
                    "target": "src/bioetl/application/services/control_plane",
                    "current_duplicate_count": 12,
                    "previous_duplicate_count": None,
                    "delta_duplicate_count": None,
                }
            ],
        },
    )

    assert "total_duplicate_cluster_delta_vs_previous: n/a" in markdown
    assert (
        "| `src/bioetl/application/services/control_plane` | 12 | n/a | n/a |"
        in markdown
    )


def test_top_duplicate_pairs_ranks_repeated_pairs() -> None:
    clusters = (
        DuplicateCluster(
            path="a.py",
            line=1,
            modules=(
                DuplicateModuleRef(module="pkg.alpha", start_line=1, end_line=5),
                DuplicateModuleRef(module="pkg.beta", start_line=1, end_line=5),
            ),
        ),
        DuplicateCluster(
            path="b.py",
            line=2,
            modules=(
                DuplicateModuleRef(module="pkg.beta", start_line=10, end_line=15),
                DuplicateModuleRef(module="pkg.alpha", start_line=20, end_line=25),
            ),
        ),
        DuplicateCluster(
            path="c.py",
            line=3,
            modules=(
                DuplicateModuleRef(module="pkg.gamma", start_line=1, end_line=5),
                DuplicateModuleRef(module="pkg.delta", start_line=1, end_line=5),
            ),
        ),
    )

    ranked = _top_duplicate_pairs(clusters)

    assert ranked[0]["modules"] == ["pkg.alpha", "pkg.beta"]
    assert ranked[0]["duplicate_clusters"] == 2
    assert ranked[1]["modules"] == ["pkg.delta", "pkg.gamma"]
    assert ranked[1]["duplicate_clusters"] == 1


def test_build_payload_includes_actionability_classification() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/infrastructure/adapters",
        returncode=8,
        duplicate_count=2,
        raw_duplicate_count=2,
        clusters=(
            DuplicateCluster(
                path="src/bioetl/infrastructure/adapters/uniprot/__init__.py",
                line=1,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.infrastructure.adapters.chembl.__init__",
                        start_line=1,
                        end_line=5,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.infrastructure.adapters.chembl.models",
                        start_line=10,
                        end_line=15,
                    ),
                ),
            ),
            DuplicateCluster(
                path="src/bioetl/infrastructure/adapters/chembl/fallback.py",
                line=20,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.infrastructure.adapters.chembl.fetch_resilience_mixin",
                        start_line=20,
                        end_line=25,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.infrastructure.adapters.common.fetch_resilience_template",
                        start_line=30,
                        end_line=35,
                    ),
                ),
            ),
        ),
    )

    payload = _build_payload(
        [report],
        snapshot_date="2026-06-19",
        exclude_module_patterns=[],
        exclude_actionability_categories=[],
        trend_summary={"status": "no_prior_snapshot"},
    )

    row = payload["targets"][0]
    assert row["actionability"] == [
        {
            "category": "adapter_resilience_or_contract_template",
            "duplicate_clusters": 1,
        },
        {"category": "export_facade_or_package_barrel", "duplicate_clusters": 1},
    ]
    assert row["clusters"][0]["actionability_category"] == (
        "export_facade_or_package_barrel"
    )


def test_build_payload_keeps_reviewed_cli_zero_actionability_category() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/interfaces/cli",
        returncode=0,
        duplicate_count=0,
        raw_duplicate_count=0,
        clusters=(),
    )

    payload = _build_payload(
        [report],
        snapshot_date="2026-06-30",
        exclude_module_patterns=[],
        exclude_actionability_categories=[],
        trend_summary={"status": "no_prior_snapshot"},
    )

    row = payload["targets"][0]
    assert row["actionability"] == [
        {
            "category": "cli_command_contract_shell",
            "duplicate_clusters": 0,
        }
    ]
    ranking = payload["reduction_leverage_ranking"]
    assert ranking[0]["target"] == "src/bioetl/interfaces/cli"
    assert ranking[0]["dominant_actionability_category"] == (
        "cli_command_contract_shell"
    )
    assert ranking[0]["dominant_actionability_cluster_count"] == 0
    assert ranking[0]["recommended_first_wave"] is False


def test_render_markdown_includes_actionability_table() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/interfaces/cli",
        returncode=8,
        duplicate_count=1,
        raw_duplicate_count=1,
        clusters=(
            DuplicateCluster(
                path="src/bioetl/interfaces/cli/commands/workflow.py",
                line=100,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.interfaces.cli.commands.workflow",
                        start_line=100,
                        end_line=110,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.interfaces.cli.commands._workflow_support",
                        start_line=120,
                        end_line=130,
                    ),
                ),
            ),
        ),
    )

    markdown = _render_markdown([report])

    assert "| Actionability category | Duplicate clusters |" in markdown
    assert "| `cli_command_contract_shell` | 1 |" in markdown


def test_build_payload_includes_top_pairs() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/composition/factories/pipeline",
        returncode=8,
        duplicate_count=2,
        raw_duplicate_count=2,
        clusters=(
            DuplicateCluster(
                path="x.py",
                line=1,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.composition.factories.pipeline.assembler",
                        start_line=1,
                        end_line=5,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.composition.factories.pipeline.factory_method_helpers",
                        start_line=10,
                        end_line=15,
                    ),
                ),
            ),
            DuplicateCluster(
                path="y.py",
                line=2,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.composition.factories.pipeline.factory_method_helpers",
                        start_line=20,
                        end_line=25,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.composition.factories.pipeline.assembler",
                        start_line=30,
                        end_line=35,
                    ),
                ),
            ),
        ),
    )

    payload = _build_payload(
        [report],
        snapshot_date="2026-03-24",
        exclude_module_patterns=[],
        exclude_actionability_categories=[],
        trend_summary={"status": "no_prior_snapshot"},
    )

    top_pairs = payload["targets"][0]["top_pairs"]
    assert top_pairs[0]["modules"] == [
        "bioetl.composition.factories.pipeline.assembler",
        "bioetl.composition.factories.pipeline.factory_method_helpers",
    ]
    assert top_pairs[0]["duplicate_clusters"] == 2


def test_build_reduction_leverage_ranking_prefers_low_risk_bounded_targets() -> None:
    reports = [
        TargetDuplicationReport(
            target="src/bioetl/interfaces/cli",
            returncode=8,
            duplicate_count=13,
            raw_duplicate_count=13,
            clusters=(
                DuplicateCluster(
                    path="cli.py",
                    line=1,
                    modules=(
                        DuplicateModuleRef(
                            module="bioetl.interfaces.cli.commands.workflow",
                            start_line=1,
                            end_line=5,
                        ),
                        DuplicateModuleRef(
                            module="bioetl.interfaces.cli.commands._workflow_support",
                            start_line=10,
                            end_line=15,
                        ),
                    ),
                ),
            )
            * 13,
        ),
        TargetDuplicationReport(
            target="src/bioetl/infrastructure/adapters",
            returncode=8,
            duplicate_count=72,
            raw_duplicate_count=72,
            clusters=(
                DuplicateCluster(
                    path="adapter.py",
                    line=1,
                    modules=(
                        DuplicateModuleRef(
                            module="bioetl.infrastructure.adapters.chembl.__init__",
                            start_line=1,
                            end_line=5,
                        ),
                        DuplicateModuleRef(
                            module="bioetl.infrastructure.adapters.chembl.models",
                            start_line=10,
                            end_line=15,
                        ),
                    ),
                ),
            )
            * 72,
        ),
    ]

    ranking = _build_reduction_leverage_ranking(reports)

    assert ranking[0]["target"] == "src/bioetl/interfaces/cli"
    assert ranking[0]["recommended_first_wave"] is True
    assert ranking[1]["recommended_first_wave"] is False


def test_render_markdown_includes_top_recurring_pairs_table() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/composition/factories/pipeline",
        returncode=8,
        duplicate_count=1,
        raw_duplicate_count=1,
        clusters=(
            DuplicateCluster(
                path="x.py",
                line=1,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.composition.factories.pipeline.assembler",
                        start_line=1,
                        end_line=5,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.composition.factories.pipeline.factory_method_helpers",
                        start_line=10,
                        end_line=15,
                    ),
                ),
            ),
        ),
    )

    markdown = _render_markdown([report])

    assert "| Top recurring module pairs | Duplicate clusters |" in markdown
    assert (
        "`bioetl.composition.factories.pipeline.assembler` <-> "
        "`bioetl.composition.factories.pipeline.factory_method_helpers`"
    ) in markdown


def test_render_markdown_includes_reduction_ranking_and_first_wave() -> None:
    report = TargetDuplicationReport(
        target="src/bioetl/interfaces/cli",
        returncode=8,
        duplicate_count=1,
        raw_duplicate_count=1,
        clusters=(
            DuplicateCluster(
                path="workflow.py",
                line=100,
                modules=(
                    DuplicateModuleRef(
                        module="bioetl.interfaces.cli.commands.workflow",
                        start_line=100,
                        end_line=110,
                    ),
                    DuplicateModuleRef(
                        module="bioetl.interfaces.cli.commands._workflow_support",
                        start_line=120,
                        end_line=130,
                    ),
                ),
            ),
        ),
    )

    markdown = _render_markdown([report])

    assert "## Reduction Leverage Ranking" in markdown
    assert "## First Wave Selection" in markdown
    assert "- target: `src/bioetl/interfaces/cli`" in markdown
