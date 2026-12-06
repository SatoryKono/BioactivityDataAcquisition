import json
from types import SimpleNamespace

import pytest
from scripts.ops import iuphar_gold_rehearsal as gr


def target():
    return {
        "target_id": "CHEMBL42",
        "_is_current": True,
        "_version": 1,
        gr.PROFILE: gr.BASELINE_PROFILE,
        "content_hash": "old",
        "effective_class": None,
        "local_class": None,
        "effective_source": None,
        "decision_status": "unresolved",
        "iuphar_match_status": "source_unavailable",
        "pref_name": "original",
    }


def after(row):
    return {**row, gr.PROFILE: "a" * 64, "content_hash": "new"}


def check(row, candidate, approved=None, reviews=None):
    return gr.check_transition(
        row,
        candidate,
        approved or {},
        reviews or {},
        "a" * 64,
        lambda a, b: type(a) is type(b) and a == b,
    )


def test_only_approved_current_nulls_gain_class():
    row = target()
    cls = "Other Protein Target"
    candidate = {
        **after(row),
        gr.LABEL: cls,
        "local_class": cls,
        "effective_source": "local_rule",
        "decision_status": "resolved",
    }
    approval = {"CHEMBL42": {"proposed_class": cls}}
    assert check(row, candidate, approval) == "newly_classified"
    for before, value, approvals in [
        (row, candidate, {}),
        ({**row, gr.LABEL: "Enzyme"}, candidate, approval),
        (row, {**candidate, "iuphar_match_status": "matched"}, approval),
        (row, {**candidate, "pref_name": "different"}, approval),
        (row, {**candidate, "local_class": "Receptor"}, approval),
    ]:
        with pytest.raises(ValueError):
            check(before, value, approvals)


def test_closed_rows_and_previous_decisions_are_immutable():
    row = {**target(), "_is_current": False}
    assert check(row, row) == "closed"
    with pytest.raises(ValueError):
        check(row, after(row))
    row = {
        **target(),
        gr.LABEL: "Receptor",
        "local_class": "Receptor",
        "decision_status": "resolved",
    }
    assert check(row, after(row)) == "prior_class_preserved"
    with pytest.raises(ValueError):
        check(row, {**after(row), "local_class": None})


def test_review_status_requires_exact_exception_and_null_class():
    row = target()
    pending = {**after(row), "decision_status": "requires_review"}
    exceptions = {"CHEMBL42": "gold_family:ambiguous_component_gene_symbol"}
    assert check(row, pending, reviews=exceptions) == "newly_requires_review"
    with pytest.raises(ValueError):
        check(row, pending)
    with pytest.raises(ValueError):
        check(row, {**pending, "effective_class": "Enzyme"}, reviews=exceptions)


def test_kernel_evidence_requires_candidate_and_bound_fingerprint():
    from hashlib import sha256

    from iuphar_target_class.stage0.io import canonical_json_bytes

    inp = {
        "target_id": "CHEMBL42",
        "taxon": "9606",
        "accession": "P12345",
        "component_id": "4",
    }
    fingerprint = sha256(canonical_json_bytes(inp)).hexdigest()
    row = {
        **inp,
        "input_sha256": fingerprint,
        "reference": "test-fixture",
        "proposed_class": "Enzyme",
        "rule_id": "test_rule",
    }
    doc = {
        "input": inp,
        "input_sha256": fingerprint,
        "approvals": [row],
        "candidates": [{"rule_id": "test_rule", "proposed_class": "Enzyme"}],
    }

    def proof(payload):
        rec = {
            "source_id": "gold_family:test_rule",
            "evidence_type": "local_rule",
            "input_row_id": "candidate:CHEMBL42",
            "content": json.dumps(payload),
        }
        return SimpleNamespace(
            input_row_id="candidate:CHEMBL42",
            artifacts=[
                SimpleNamespace(
                    name="evidence.json", payload=json.dumps([rec]).encode()
                )
            ],
        )

    assert gr.require_kernel_evidence(proof(doc), {"CHEMBL42": row}, {}, "CHEMBL42")
    for bad in [
        {**doc, "input": {**inp, "taxon": "10090"}},
        {**doc, "candidates": []},
        {**doc, "approvals": []},
        {**doc, "input": {**inp, "gene_symbol": "changed"}},
    ]:
        with pytest.raises(ValueError):
            gr.require_kernel_evidence(proof(bad), {"CHEMBL42": row}, {}, "CHEMBL42")


def test_review_witness_matches_actual_target_and_failure():
    tid = "CHEMBL42"
    reason = "ambiguous_component_gene_symbol"
    code = "gold_family:" + reason

    def result(content):
        row = {
            "source_id": code,
            "evidence_type": "local_rule",
            "input_row_id": "candidate:" + tid,
            "content": content,
        }
        files = [
            SimpleNamespace(name="evidence.json", payload=json.dumps([row]).encode())
        ]
        return SimpleNamespace(input_row_id="candidate:" + tid, artifacts=files)

    assert gr.require_kernel_evidence(result(tid + ":" + reason), {}, {tid: code}, tid)
    with pytest.raises(ValueError):
        gr.require_kernel_evidence(result("CHEMBL43:" + reason), {}, {tid: code}, tid)


def test_physical_clone_retains_history_and_fresh_readback(tmp_path):
    import pyarrow as pa
    from deltalake import DeltaTable, write_deltalake

    from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        classification_fields,
    )
    from bioetl.infrastructure.storage.target_migration_physical import _write_layer

    fields = classification_fields("3.1.0")
    source, future = tmp_path / "source", tmp_path / "future"
    row = {**dict.fromkeys(fields), **target()}
    schema = pa.schema(
        [
            (
                k,
                pa.bool_()
                if k == "_is_current"
                else pa.int64()
                if k == "_version"
                else pa.string(),
            )
            for k in row
        ]
    )
    write_deltalake(str(source), pa.Table.from_pylist([row], schema=schema))
    before = gr.tree_sha(source)
    _write_layer(
        future, source, [after(row)], fields, refresh_v31=True, source_profile="V31"
    )
    new = DeltaTable(str(future))
    assert (
        new.version() == 1
        and new.metadata().id == DeltaTable(str(source)).metadata().id
    )
    assert read_delta_records(new) == [after(row)]
    assert read_delta_records(DeltaTable(str(future), version=0)) == [row]
    assert gr.tree_sha(source) == before


def test_portable_baseline_and_foreign_fields(tmp_path):
    baseline = {
        "schema_version": 1,
        "gold_uuid": gr.GOLD_ID,
        "silver_uuid": gr.SILVER_ID,
        "gold_version": 21,
        "silver_version": 79,
        "gold_current": 9142,
        "gold_closed": 37,
        "previously_classified": 8377,
        "previously_null": 765,
        "source_trees": gr.SOURCE_TREES,
        "baseline_profile_sha256": gr.BASELINE_PROFILE,
        "status": "BASELINE_VERIFIED_V3_NOT_RUN",
    }
    portable = tmp_path / "result.json"
    portable.write_text(json.dumps(baseline), encoding="utf-8")
    assert gr.main(["verify-report", "--report", str(portable)]) == 0
    for bad in [
        {**baseline, "unrelated_path": str(tmp_path)},
        {**baseline, "gold_closed": 36},
        {**baseline, "status": "REHEARSAL_PASS"},
    ]:
        with pytest.raises(ValueError):
            gr.verify_portable(bad)


def test_scope_hashes_are_canonical_and_known():
    from pathlib import Path

    data = (
        Path(__file__).resolve().parents[4]
        / "data/iuphar_target_class/gold-qualification"
    )
    exceptions = gr.review_exceptions(
        data / "rehearsal/review-exceptions.json", gr.REVIEW_SHA256
    )
    assert exceptions == {
        "CHEMBL6066916": "gold_family:ambiguous_component_gene_symbol"
    }
    document = gr.pinned(data / "independent/approvals.json", gr.APPROVALS_SHA256)
    approvals = gr.indexed_approvals(document)
    assert len(approvals) == 323 and not exceptions.keys() & approvals.keys()
    with pytest.raises(ValueError, match="canonical order"):
        gr.indexed_approvals(
            {**document, "approved": list(reversed(document["approved"]))}
        )


def test_wrong_or_dirty_runtime_revision_aborts(tmp_path, monkeypatch):
    commit = "a" * 40
    answers = iter([commit + "\n", " M src/iuphar_target_class/pipeline.py\n"])
    monkeypatch.setattr(
        gr.subprocess, "check_output", lambda *_args, **_kwargs: next(answers)
    )
    with pytest.raises(ValueError, match="runtime or Gold hash-policy"):
        gr.verify_revision(tmp_path, commit)
    monkeypatch.setattr(
        gr.subprocess, "check_output", lambda *_args, **_kwargs: "b" * 40
    )
    with pytest.raises(ValueError, match="runtime revision changed"):
        gr.verify_revision(tmp_path, commit)


def test_published_report_binds_two_full_revisions_and_receipt():
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[4]
        / "data/iuphar_target_class/gold-qualification/rehearsal/result.json"
    )
    report = json.loads(path.read_bytes())
    assert report["status"] == "REHEARSAL_PASS"
    gr.verify_portable(report)
    assert report["run_1"] == report["run_2"]
    bad = dict(report["run_2"], revision_after="a" * 40)
    with pytest.raises(ValueError, match="repeat mismatch"):
        gr.verify_portable(dict(report, run_2=bad))
