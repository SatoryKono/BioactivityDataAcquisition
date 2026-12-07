"""Portable/physical input contract for the frozen Gold v21 research cohort."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iuphar_target_class import gold_cohort as cohort
from iuphar_target_class.gold_cohort_source import (
    ACTIVE,
    CLOSED,
    PROFILE_SHA,
    project_row,
    verify_ids,
    verify_population,
)

pytestmark = pytest.mark.unit


def test_projection_uses_only_go_functions_and_single_component_gene_symbols() -> None:
    component = {
        "accession": "P12345",
        "target_component_synonyms": [
            {"syn_type": "GENE_SYMBOL", "component_synonym": "Slc12a1"},
            {"syn_type": "UNIPROT", "component_synonym": "alternative"},
        ],
    }
    raw = {
        "target_id": "a",
        "target_components": json.dumps(component),
        "cross_references": json.dumps(
            [
                {
                    "xref_src_db": "GoFunction",
                    "xref_id": "GO:0003697",
                    "xref_name": "single-stranded DNA binding",
                },
                {
                    "xref_src_db": "GoProcess",
                    "xref_id": "GO:0003697",
                    "xref_name": "wrong source",
                },
            ]
        ),
        "target_xref_go_component": "nuclear pore|nuclear pore",
    }
    row = project_row(raw)
    assert row["go_functions"] == [["GO:0003697", "single-stranded DNA binding"]]
    assert row["go_components"] == ["nuclear pore"]
    assert row["gene_symbols"] == ["SLC12A1"]
    assert row["accession"] == "P12345"

    row = project_row({**raw, "target_components": [component, component]})
    assert row["gene_symbols"] == []
    assert row["accession"] is None


def test_missing_evidence_and_malformed_records() -> None:
    empty = project_row({"target_id": "a"})
    assert (
        not empty["go_functions"]
        and not empty["go_components"]
        and not empty["gene_symbols"]
    )
    with pytest.raises(ValueError):
        project_row({"target_id": "a", "cross_references": "[}"})


def test_duplicate_ids_rejected_even_if_expected_count_matches() -> None:
    with pytest.raises(ValueError, match="unique target_id"):
        verify_ids([{"target_id": "A"}] * 2, 2, "unused")


def test_population_requires_closed_rows_unique_active_ids_and_exact_active_profile() -> (
    None
):
    rows = [
        {
            "target_id": str(i),
            "_is_current": True,
            "target_class_profile_sha256": PROFILE_SHA,
        }
        for i in range(ACTIVE)
    ]
    rows.extend(
        {
            "target_id": str(i),
            "_is_current": False,
            "target_class_profile_sha256": "old",
        }
        for i in range(CLOSED)
    )
    verify_population(rows)
    with pytest.raises(ValueError, match="closed"):
        verify_population(rows[:-1])
    rows[0]["target_class_profile_sha256"] = "other"
    with pytest.raises(ValueError, match="profile"):
        verify_population(rows)
    rows[0] = rows[1]
    with pytest.raises(ValueError, match="duplicate"):
        verify_population(rows)


def test_portable_rebuild_matches_all_committed_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert cohort.main([]) == 0
    exported = tmp_path / "fresh"
    assert cohort.main(["--output-dir", str(exported)]) == 0
    assert {p.name for p in exported.iterdir()} == {
        "source.jsonl",
        "candidates.jsonl",
        "manifest.json",
    }
    for path in exported.iterdir():
        assert path.read_bytes() == (cohort.DEFAULT_BUNDLE / path.name).read_bytes()
        assert b"\r" not in path.read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        cohort.main(["--output-dir", str(exported)])


def test_tampered_registry_and_source_are_rejected_separately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    cohort.main(["--output-dir", str(bundle)])
    (bundle / "candidates.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ValueError, match="candidates.jsonl"):
        cohort.main(["--bundle", str(bundle)])
    source = bundle / "source.jsonl"
    source.write_bytes(source.read_bytes().replace(b"GO:", b"XX:", 1))
    with pytest.raises(ValueError, match="source.jsonl SHA-256 mismatch"):
        cohort.main(["--bundle", str(bundle)])


def test_export_refuses_a_destination_outside_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    outside = tmp_path / "outside"

    with pytest.raises(ValueError, match="inside the working directory"):
        cohort._export({cohort.SOURCE_FILENAME: b""}, outside)

    assert not outside.exists()
