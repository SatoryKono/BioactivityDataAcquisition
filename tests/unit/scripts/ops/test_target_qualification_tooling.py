"""Unit tests for scripts.ops.target_qualification_tooling (D1-A, D2-B, D3-A)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pyarrow as pa
import pytest
from deltalake import write_deltalake

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_owner_review import owner_reviews
from bioetl.domain.normalization.target_owner_rf003 import qualify_owner_review
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from scripts.ops import __main__ as ops_main
from scripts.ops.target_qualification_tooling import (
    DEFAULT_CANDIDATE_ROOT,
    DEFAULT_SCENARIOS_PATH,
    ReadbackSpec,
    _is_legitimate_hold_or_unassigned,
    _parse_readback_arg,
    _validate_readback_row,
    export_d2b_diagnostics,
    load_table_rows,
    main,
    rebind_d1a_owner_decisions,
    validate_d3a_readbacks,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
OWNER_DECISIONS_PATH = DEFAULT_CANDIDATE_ROOT / "owner-decisions-v1.jsonl"
ADMISSION_PATH = DEFAULT_CANDIDATE_ROOT / "admission-v1.json"
IDENTITY_FORMS_PATH = REPO_ROOT / "reports/evidence/15158/identity-forms.jsonl"


def _load_identity_forms() -> dict[str, dict[str, object]]:
    return {
        str(row["target_id"]): row
        for line in IDENTITY_FORMS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
        for row in [json.loads(line)]
    }


def _build_pre_owner_rows_for_apply() -> list[dict[str, object]]:
    policy = CandidatePolicy(ADMISSION_PATH.read_bytes())
    raw = OWNER_DECISIONS_PATH.read_bytes().replace(b"\r\n", b"\n")
    reviews = owner_reviews(raw, policy, layer="target_gold")
    forms = _load_identity_forms()
    rows: list[dict[str, object]] = []
    for tid, review in sorted(reviews.items()):
        verdict, _ = qualify_owner_review(review)
        if verdict != "APPLY":
            continue
        req = review.request
        form = forms[tid]
        rows.append(
            {
                "target_id": tid,
                "entity_id": req.entity_id,
                "target_type": req.entity,
                "primary_component_id": req.component_id,
                "taxonomy_id": req.taxon,
                "component_accessions": json.dumps([req.accession]),
                "target_components": json.dumps(
                    {"component_id": req.component_id, "accession": req.accession}
                ),
                "component_descriptions": form["component_descriptions"],
                "effective_class": req.previous_class,
                "effective_subclasses": json.dumps(sorted(req.previous_subclasses)),
                "target_working_subclass": req.previous_working_subclass,
                "target_subclass_status": req.previous_status,
                "decision_status": req.previous_decision_status,
                "iuphar_class": req.iuphar_class,
            }
        )
    return rows


def test_rebind_d1a_full_848_apply_preserves_invariants_and_is_deterministic(
    tmp_path: Path,
) -> None:
    rows = _build_pre_owner_rows_for_apply()
    assert len(rows) == 848

    # Mutate pre-owner before-state on two SYNC/CORRECT rows to simulate Bronze drift.
    mutated_ids: list[str] = []
    for row in rows:
        if (
            row["target_working_subclass"] is None
            and row["target_subclass_status"] == "unassigned"
            and len(mutated_ids) < 2
        ):
            row["target_subclass_status"] = "fallback"
            row["target_working_subclass"] = "Other enzyme"
            row["effective_subclasses"] = json.dumps(["Other enzyme"])
            mutated_ids.append(str(row["target_id"]))
    assert len(mutated_ids) == 2

    res_a = rebind_d1a_owner_decisions(
        owner_decisions_path=OWNER_DECISIONS_PATH,
        admission_path=ADMISSION_PATH,
        pre_owner_rows=rows,
    )
    res_b = rebind_d1a_owner_decisions(
        owner_decisions_path=OWNER_DECISIONS_PATH,
        admission_path=ADMISSION_PATH,
        pre_owner_rows=rows,
    )

    assert res_a.report["passed"] is True
    assert res_a.rebound_jsonl == res_b.rebound_jsonl
    assert (
        res_a.report["rebound_registry_sha256"]
        == res_b.report["rebound_registry_sha256"]
    )

    counts = res_a.report["counts"]
    assert isinstance(counts, dict)
    assert counts["total_reviews"] == 979
    assert counts["apply_total"] == 848
    assert counts["rebound_changed"] == 2
    assert counts["rebound_unchanged"] == 846
    assert counts["preserved_hold_reject"] == 131
    assert counts["rf112_preserved"] == 10
    assert counts["multifunctional_total"] == 168
    assert counts["multifunctional_apply"] == 110
    assert counts["multifunctional_hold"] == 58
    assert counts["multifunctional_verified"] == 168
    assert counts["violations"] == 0
    assert res_a.report["changed_target_ids"] == sorted(mutated_ids)

    # Verify all 131 HOLD/REJECT lines are preserved byte-for-byte.
    orig_lines = {
        json.loads(line)["request"]["target_id"]: line
        for line in OWNER_DECISIONS_PATH.read_bytes()
        .replace(b"\r\n", b"\n")
        .splitlines()
        if line.strip()
    }
    new_lines = {
        json.loads(line)["request"]["target_id"]: line
        for line in res_a.rebound_jsonl.splitlines()
        if line.strip()
    }
    policy = CandidatePolicy(ADMISSION_PATH.read_bytes())
    reviews = owner_reviews(
        OWNER_DECISIONS_PATH.read_bytes().replace(b"\r\n", b"\n"),
        policy,
        layer="target_gold",
    )
    for tid, review in reviews.items():
        verdict, _ = qualify_owner_review(review)
        if verdict != "APPLY":
            assert new_lines[tid] == orig_lines[tid]

    # Exercise CLI end-to-end with atomic writes.
    snap_path = tmp_path / "pre_owner.jsonl"
    snap_path.write_text(
        "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n",
        encoding="utf-8",
    )
    out_jsonl = tmp_path / "rebound.jsonl"
    out_report = tmp_path / "rebound-report.json"
    rc = main(
        [
            "rebind-d1a",
            "--pre-owner-snapshot",
            str(snap_path),
            "--output-jsonl",
            str(out_jsonl),
            "--report",
            str(out_report),
        ]
    )
    assert rc == 0
    assert out_jsonl.read_bytes() == res_a.rebound_jsonl
    assert json.loads(out_report.read_text(encoding="utf-8"))["passed"] is True


def test_rebind_d1a_fails_closed_on_identity_parent_multifunctional_and_alias_drift(
    tmp_path: Path,
) -> None:
    rows = _build_pre_owner_rows_for_apply()

    # 1. form_sha256 mismatch
    rows[0]["component_descriptions"] = '["TAMPERED DESCRIPTION"]'
    # 2. accession mismatch
    rows[1]["component_accessions"] = '["P00000"]'
    # 3. parent class drift
    rows[2]["effective_class"] = (
        "Ion channel" if rows[2]["effective_class"] != "Ion channel" else "Enzyme"
    )
    # 4. alias mismatch between chembl.target.* and unprefixed
    rows[3]["chembl.target.effective_class"] = (
        "Transporter" if rows[3]["effective_class"] != "Transporter" else "Enzyme"
    )
    # 5. Multifunctional scalar drift on ANNOTATE_ACTIVITY
    mf_row = next(r for r in rows if r["target_working_subclass"] == "Multifunctional")
    mf_row["target_working_subclass"] = "Kinase"

    snap_path = tmp_path / "bad_snap.jsonl"
    snap_path.write_text(
        "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n",
        encoding="utf-8",
    )
    out_jsonl = tmp_path / "should_not_exist.jsonl"
    out_report = tmp_path / "bad-report.json"
    rc = main(
        [
            "rebind-d1a",
            "--pre-owner-snapshot",
            str(snap_path),
            "--output-jsonl",
            str(out_jsonl),
            "--report",
            str(out_report),
        ]
    )
    assert rc == 2
    assert not out_jsonl.exists()
    report = json.loads(out_report.read_text(encoding="utf-8"))
    assert report["passed"] is False
    error_tags = {
        err for violation in report["violations"] for err in violation["errors"]
    }
    assert "form_sha256_mismatch" in error_tags
    assert "accession_mismatch" in error_tags
    assert any(e.startswith("parent_class_drift:") for e in error_tags)
    assert "alias_mismatch:effective_class" in error_tags
    assert any(e.startswith("multifunctional_scalar_drift:") for e in error_tags)


def test_export_d2b_extracts_step7_and_review_required_from_delta_table(
    tmp_path: Path,
) -> None:
    delta_dir = tmp_path / "candidate_gold"
    records = [
        # Historical non-current row must be ignored.
        {
            "_is_current": False,
            "target_id": "CHEMBL1",
            "effective_class": "Enzyme",
            "target_working_subclass": "Other enzyme",
            "effective_subclasses": '["Other enzyme"]',
            "target_subclass_status": "fallback",
            "decision_status": "resolved",
            "iuphar_class": None,
            "iuphar_match_status": "unmatched",
            "pref_name": "Stale enzyme",
            "taxonomy_id": 9606,
            "primary_component_id": 10,
            "component_accessions": '["P11111"]',
            "component_descriptions": '["Stale"]',
            "target_ec_numbers": None,
            "target_xref_go_function": None,
            "target_gene_synonyms": None,
            "uniprot.protein.pfam_xrefs": '["PF00001"]',
            "uniprot.protein.interpro_xrefs": '["IPR000001"]',
            "uniprot.protein.keywords": '["StaleKey"]',
            "uniprot.protein.similarity_comment": "",
            "protein_class_l1": "Enzyme",
            "protein_class_l2": "Hydrolase",
            "target_subclass_evidence": json.dumps(
                {
                    "reason": "candidate_step_7",
                    "candidate_cascade": {"step": 7, "basis": "frozen_parent_mode"},
                }
            ),
        },
        # Pre-step-8 assigned row (counts toward threshold, not exported).
        {
            "_is_current": True,
            "target_id": "CHEMBL2",
            "effective_class": "Enzyme",
            "target_working_subclass": "Kinase",
            "effective_subclasses": '["Kinase"]',
            "target_subclass_status": "fallback",
            "decision_status": "resolved",
            "iuphar_class": None,
            "iuphar_match_status": "unmatched",
            "pref_name": "Protein kinase",
            "taxonomy_id": 9606,
            "primary_component_id": 20,
            "component_accessions": '["P22222"]',
            "component_descriptions": '["Kinase"]',
            "target_ec_numbers": '["2.7.11.1"]',
            "target_xref_go_function": '["GO:0004672"]',
            "target_gene_synonyms": '["KIN1"]',
            "uniprot.protein.pfam_xrefs": '["PF00069"]',
            "uniprot.protein.interpro_xrefs": '["IPR000719"]',
            "uniprot.protein.keywords": '["Kinase"]',
            "uniprot.protein.similarity_comment": "Belongs to the protein kinase superfamily.",
            "protein_class_l1": "Enzyme",
            "protein_class_l2": "Kinase",
            "target_subclass_evidence": json.dumps(
                {"candidate_cascade": {"step": 2, "basis": "ec_exact"}}
            ),
        },
        # Step 7 fallback row (must be exported).
        {
            "_is_current": True,
            "target_id": "CHEMBL3",
            "effective_class": "Enzyme",
            "target_working_subclass": "Other enzyme",
            "effective_subclasses": '["Other enzyme"]',
            "target_subclass_status": "fallback",
            "decision_status": "resolved",
            "iuphar_class": None,
            "iuphar_match_status": "unmatched",
            "pref_name": "Putative peptidase",
            "taxonomy_id": 9606,
            "primary_component_id": 30,
            "component_accessions": '["P33333"]',
            "component_descriptions": '["Putative peptidase"]',
            "target_ec_numbers": None,
            "target_xref_go_function": '["GO:0008233"]',
            "target_gene_synonyms": '["PEP1"]',
            "uniprot.protein.pfam_xrefs": '["PF00089"]',
            "uniprot.protein.interpro_xrefs": '["IPR001254"]',
            "uniprot.protein.keywords": '["Protease"]',
            "uniprot.protein.similarity_comment": "Belongs to the peptidase S1 family.",
            "protein_class_l1": "Enzyme",
            "protein_class_l2": "Protease",
            "target_subclass_evidence": json.dumps(
                {
                    "reason": "candidate_step_7",
                    "candidate_cascade": {"step": 7, "basis": "frozen_parent_mode"},
                }
            ),
        },
        # SUBCLASS_REVIEW_REQUIRED row (must be exported).
        {
            "_is_current": True,
            "target_id": "CHEMBL4",
            "effective_class": "Enzyme",
            "target_working_subclass": None,
            "effective_subclasses": None,
            "target_subclass_status": "unassigned",
            "decision_status": "resolved",
            "iuphar_class": None,
            "iuphar_match_status": "unmatched",
            "pref_name": "Ambiguous oxidoreductase",
            "taxonomy_id": 9606,
            "primary_component_id": 40,
            "component_accessions": '["P44444"]',
            "component_descriptions": '["Ambiguous"]',
            "target_ec_numbers": None,
            "target_xref_go_function": None,
            "target_gene_synonyms": None,
            "uniprot.protein.pfam_xrefs": None,
            "uniprot.protein.interpro_xrefs": None,
            "uniprot.protein.keywords": None,
            "uniprot.protein.similarity_comment": None,
            "protein_class_l1": "Enzyme",
            "protein_class_l2": None,
            "target_subclass_evidence": json.dumps(
                {
                    "candidate_step8": {
                        "step": 8,
                        "reason": "SUBCLASS_REVIEW_REQUIRED",
                    }
                }
            ),
        },
    ]
    # Delta 0.25 rejects the Arrow null type inferred for an entirely empty column.
    table = pa.Table.from_pylist(records)
    table = table.set_column(
        table.schema.get_field_index("iuphar_class"),
        "iuphar_class",
        table.column("iuphar_class").cast(pa.string()),
    )
    write_deltalake(str(delta_dir), table)

    out_jsonl = tmp_path / "d2b.jsonl"
    out_csv = tmp_path / "d2b.csv"
    out_summary = tmp_path / "d2b-summary.json"
    rc = main(
        [
            "export-d2b",
            "--input-table",
            str(delta_dir),
            "--label",
            "composite_gold_test",
            "--output-jsonl",
            str(out_jsonl),
            "--output-csv",
            str(out_csv),
            "--output-summary",
            str(out_summary),
        ]
    )
    assert rc == 0

    summary = json.loads(out_summary.read_text(encoding="utf-8"))
    assert summary["total_rows"] == 3
    assert summary["pre_step8_assigned_count"] == 1
    assert summary["step_7_fallback_count"] == 1
    assert summary["subclass_review_required_count"] == 1
    assert summary["top_step_7_pfam"] == {"PF00089": 1}
    assert summary["top_step_7_interpro"] == {"IPR001254": 1}
    assert summary["top_step_7_protein_class_paths"] == {"Enzyme > Protease": 1}

    jsonl_rows = [
        json.loads(line)
        for line in out_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [(r["bucket"], r["target_id"]) for r in jsonl_rows] == [
        ("step_7_fallback", "CHEMBL3"),
        ("subclass_review_required", "CHEMBL4"),
    ]
    with out_csv.open(encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert len(csv_rows) == 2
    assert csv_rows[0]["pfam_xrefs"] == "PF00089"


def _make_v4_rows_for_scenarios(
    cases: list[dict[str, str]],
) -> tuple[list[dict[str, object]], int, int]:
    """Produce genuine V4 adapter rows covering both ADMITTED and VALID_SEALED_HOLD classes."""
    profile = load_review_profile()
    cascade = load_candidate_cascade(REPO_ROOT / "configs/reference/iuphar", profile)
    adapter = IupharTargetClassificationAdapter(
        profile, table_contract="4.0.0", candidate_cascade=cascade
    )
    policy = CandidatePolicy(ADMISSION_PATH.read_bytes())
    raw_owner = OWNER_DECISIONS_PATH.read_bytes().replace(b"\r\n", b"\n")
    reviews = owner_reviews(raw_owner, policy, layer="target_gold")
    forms = _load_identity_forms()

    raws: list[dict[str, object]] = []
    items: list[TargetClassificationInput] = []
    admitted_expected = 0
    hold_expected = 0
    out_of_scope_budget = 10

    for idx, case in enumerate(cases):
        tid = case["target_id"]
        if tid in reviews:
            # Use the target's real ChEMBL identity from owner-decisions + identity-forms.
            req = reviews[tid].request
            form = forms[tid]
            raw: dict[str, object] = {
                "target_id": tid,
                "entity_id": req.entity_id,
                "target_type": req.entity,
                "pref_name": "Epidermal growth factor receptor",
                "taxonomy_id": int(req.taxon),
                "primary_component_id": int(req.component_id),
                "uniprot_accession": req.accession,
                "component_accessions": json.dumps([req.accession]),
                "target_components": json.dumps(
                    {
                        "component_id": int(req.component_id),
                        "accession": req.accession,
                        "component_type": "PROTEIN",
                        "relationship": "SINGLE PROTEIN",
                    }
                ),
                "component_descriptions": form["component_descriptions"],
            }
        elif out_of_scope_budget > 0:
            # Legitimate OUT_OF_SCOPE (PROTEIN COMPLEX) -> step-8 unassigned original.
            out_of_scope_budget -= 1
            raw = {
                "target_id": tid,
                "entity_id": f"chembl:{tid}",
                "target_type": "PROTEIN COMPLEX",
                "pref_name": "Test complex",
                "taxonomy_id": 9606,
                "primary_component_id": None,
                "component_accessions": "[]",
                "target_components": None,
                "component_descriptions": "[]",
            }
        else:
            # Legitimate SINGLE PROTEIN with official IUPHAR support -> ADMITTED V4 row.
            raw = {
                "target_id": tid,
                "entity_id": f"chembl:{tid}",
                "target_type": "SINGLE PROTEIN",
                "pref_name": "Epidermal growth factor receptor",
                "taxonomy_id": 9606,
                "primary_component_id": 100 + idx,
                "uniprot_accession": "P00533",
                "component_accessions": json.dumps(["P00533"]),
                "target_components": json.dumps(
                    {
                        "component_id": 100 + idx,
                        "accession": "P00533",
                        "component_type": "PROTEIN",
                        "relationship": "SINGLE PROTEIN",
                    }
                ),
                "component_descriptions": json.dumps(
                    ["Epidermal growth factor receptor"]
                ),
            }
        raws.append(raw)
        items.append(TargetClassificationInput(input_row_id=tid, business_data=raw))

    batch = adapter.classify_batch(
        tuple(items),
        run_id="test-d3a",
        run_started_at="2026-12-25T00:00:00+00:00",
    )
    rows = [
        {**raw, **res.projection} for raw, res in zip(raws, batch.results, strict=True)
    ]
    for row in rows:
        if row.get("target_working_subclass") is not None:
            admitted_expected += 1
        else:
            hold_expected += 1
    assert admitted_expected > 0
    assert hold_expected >= 10
    return rows, admitted_expected, hold_expected


def test_validate_d3a_two_class_positive_control_and_fail_closed_unexplained_hold() -> (
    None
):
    with DEFAULT_SCENARIOS_PATH.open(encoding="utf-8-sig", newline="") as handle:
        cases = [
            row
            for row in csv.DictReader(handle)
            if row.get("group") in {"LABEL_BYPASS", "RECONSTRUCTED_103"}
        ]
    assert len(cases) == 193

    rows, admitted_expected, hold_expected = _make_v4_rows_for_scenarios(cases)

    report = validate_d3a_readbacks(
        scenarios_path=DEFAULT_SCENARIOS_PATH,
        readbacks=[
            ReadbackSpec(name="target_run_1", owner_layer="target_gold", rows=rows)
        ],
        owner_decisions_path=OWNER_DECISIONS_PATH,
        admission_path=ADMISSION_PATH,
    )
    assert report["passed"] is True, report["failures"]
    totals = report["totals"]
    assert isinstance(totals, dict)
    assert totals["admitted"] == admitted_expected
    assert totals["valid_sealed_hold_or_unassigned"] == hold_expected
    assert totals["original_invalid"] == 0
    assert totals["false_admits"] == 0

    # Tamper one legitimate hold to remove its step-8 / hold evidence -> MUST fail closed.
    bad_rows = [dict(r) for r in rows]
    hold_idx = next(
        i for i, r in enumerate(bad_rows) if r.get("target_working_subclass") is None
    )
    bad_rows[hold_idx]["target_subclass_evidence"] = json.dumps(
        {"status": "unassigned"}
    )
    bad_report = validate_d3a_readbacks(
        scenarios_path=DEFAULT_SCENARIOS_PATH,
        readbacks=[
            ReadbackSpec(name="target_run_1", owner_layer="target_gold", rows=bad_rows)
        ],
        owner_decisions_path=OWNER_DECISIONS_PATH,
        admission_path=ADMISSION_PATH,
    )
    assert bad_report["passed"] is False
    bad_totals = bad_report["totals"]
    assert isinstance(bad_totals, dict)
    assert bad_totals["original_invalid"] >= 1
    assert bad_totals["false_admits"] == 0


def test_subclass_review_required_is_legitimate_hold_not_unexplained() -> None:
    """ADR-065/ADR-068 keep SUBCLASS_REVIEW_REQUIRED as a nullable HOLD reason."""
    hold_row = {
        "target_id": "CHEMBL1250412",
        "target_working_subclass": None,
        "target_subclass_evidence": json.dumps(
            {
                "candidate_step8": {
                    "decision": "preserve_nullable",
                    "reason": "SUBCLASS_REVIEW_REQUIRED",
                }
            }
        ),
    }
    ok, basis = _is_legitimate_hold_or_unassigned(hold_row, None)
    assert ok is True
    assert basis == "step8:SUBCLASS_REVIEW_REQUIRED"

    unexplained = {
        "target_id": "CHEMBL1250412",
        "target_working_subclass": None,
        "target_subclass_evidence": json.dumps({"status": "unassigned"}),
    }
    ok, basis = _is_legitimate_hold_or_unassigned(unexplained, None)
    assert ok is False
    assert basis == "unexplained_unassigned"


def test_d3a_native_composite_gold_recovers_bound_channel_scope() -> None:
    """Gold omits seed component columns but retains the bound EC observation."""
    target_id = "CHEMBL3085616"
    name = "Voltage-gated inwardly rectifying potassium channel KCNH2"
    raw = {
        "target_id": target_id,
        "entity_id": f"chembl:{target_id}",
        "target_type": "SINGLE PROTEIN",
        "pref_name": name,
        "taxonomy_id": 9615,
        "primary_component_id": 8250,
        "component_accessions": '["Q9TSZ3"]',
        "component_descriptions": json.dumps([name]),
        "target_components": json.dumps(
            {
                "component_id": 8250,
                "accession": "Q9TSZ3",
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
            }
        ),
    }
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="4.0.0"
    )
    result = adapter.classify_batch(
        (TargetClassificationInput(input_row_id=target_id, business_data=raw),),
        run_id="test-d3a-gold",
        run_started_at="2026-12-25T00:00:00+00:00",
    )
    gold = {"target_id": target_id, "taxonomy_id": 9615, **result.results[0].projection}
    assert gold["effective_subclasses"] == '["Voltage-gated ion channels"]'

    def valid(layer: str, **changes: object) -> bool:
        return _validate_readback_row(
            {**gold, **changes}, owner_layer=layer, compact_composite_gold=False
        )

    for layer in ("composite_gold", "composite_gold_classification_projection"):
        assert valid(layer)
        assert not valid(layer, ec_evidence=None)
        assert not valid(layer, uniprot_accession="P00533")
        assert not valid(layer, effective_subclasses="[]")
    for layer in ("target_gold", "target_silver", "composite_silver"):
        assert not valid(layer)


def test_parse_readback_arg_handles_windows_drive_letter_and_compact_flag() -> None:
    name, layer, path, compact = _parse_readback_arg(
        r"composite_run_1=composite_gold:D:\github\run1\composite_gold:compact"
    )
    assert name == "composite_run_1"
    assert layer == "composite_gold"
    assert str(path) == r"D:\github\run1\composite_gold"
    assert compact is True


def test_cli_dispatch_via_scripts_ops_help(capsys: pytest.CaptureFixture[str]) -> None:
    rc = ops_main.main(["target-qualification-tooling", "--help"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "rebind-d1a" in out
    assert "export-d2b" in out
    assert "validate-d3a" in out


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"protein_class_l1": "Enzyme", "protein_class_l3": "Kinase"},
            "Enzyme > Kinase",
        ),
        ({"chembl.target_protein_classification.l1": "Receptor"}, "Receptor"),
        (
            {f"target_protein_class_name_L{i}": f"level {i}" for i in range(5, 0, -1)},
            "level 1 > level 2 > level 3 > level 4 > level 5",
        ),
        (
            {
                "target_protein_class_name_L1": " Enzyme ",
                "protein_class_l1": "Enzyme",
                "protein_class_l2": " ",
                "chembl.target_protein_classification.l2": "Hydrolase",
                "target_protein_class_name_L3": None,
                "chembl.target_protein_classification.target_protein_class_name_l4": "Lipase",
            },
            "Enzyme > Hydrolase > Lipase",
        ),
        ({"target_protein_class_name_L1": None, "protein_class_l2": "  "}, None),
        ({}, None),
    ],
)
def test_d2b_protein_class_aliases_preserve_groups(
    fields: dict[str, str | None], expected: str | None
) -> None:
    rows = [
        {
            "target_id": "A",
            "target_subclass_evidence": {"candidate_cascade": {"step": 7}},
        },
        {
            "target_id": "B",
            "target_subclass_evidence": {
                "candidate_step8": {"reason": "SUBCLASS_REVIEW_REQUIRED"}
            },
        },
    ]
    original = export_d2b_diagnostics(rows)
    result = export_d2b_diagnostics([{**row, **fields} for row in rows])
    assert result.rows == [
        {**row, "protein_class_path": expected} for row in original.rows
    ]
    assert result.summary == {
        **original.summary,
        "top_step_7_protein_class_paths": {expected: 1} if expected else {},
    }


@pytest.mark.parametrize(
    "alias",
    [
        "protein_class_l2",
        "chembl.target_protein_classification.l2",
        "chembl.target_protein_classification.target_protein_class_name_l2",
    ],
)
def test_d2b_rejects_conflicting_class_aliases(alias: str) -> None:
    row = {
        "target_id": "CHEMBL1",
        "target_subclass_evidence": {"candidate_cascade": {"step": 7}},
        "target_protein_class_name_L2": "Kinase",
        alias: "Protease",
    }
    with pytest.raises(ValueError, match="CHEMBL1.*L2"):
        export_d2b_diagnostics([row])


def test_export_d2b_diagnostics_direct_on_empty_input() -> None:
    result = export_d2b_diagnostics([], table_label="empty")
    assert result.rows == []
    assert result.summary["total_rows"] == 0


def test_load_table_rows_rejects_unknown_suffix(tmp_path: Path) -> None:
    bad = tmp_path / "data.xyz"
    bad.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported table format"):
        load_table_rows(bad)


def test_load_table_rows_reads_delta_when_engine_kwarg_is_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deltalake import DeltaTable

    delta_dir = tmp_path / "legacy_gold"
    write_deltalake(
        str(delta_dir),
        pa.table({"target_id": ["CHEMBL1"], "effective_class": ["Enzyme"]}),
    )
    original = DeltaTable.to_pyarrow_table

    def _legacy_to_pyarrow_table(
        self: DeltaTable, *args: object, **kwargs: object
    ) -> object:
        if "engine" in kwargs:
            raise TypeError(
                "DeltaTable.to_pyarrow_table() got an unexpected keyword argument 'engine'"
            )
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DeltaTable, "to_pyarrow_table", _legacy_to_pyarrow_table)
    rows = load_table_rows(delta_dir)
    assert [row["target_id"] for row in rows] == ["CHEMBL1"]
