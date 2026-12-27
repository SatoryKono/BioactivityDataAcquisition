"""Evaluate context presentation with real JSONata without changing the HTTP API."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import quote

import pytest

from scripts.ops.observability.grafana._run_selection_context import (
    RUN_SELECTION_CONTEXT,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("uid", "donor_id"), [("bioetl-overview-v2", 9002), ("bioetl-dq-v2", 9406)]
)
def test_context_uses_uri_encoded_variable_in_backend_only(uid, donor_id):
    root = Path(__file__).resolve().parents[5]
    dashboard = json.loads(
        (root / "grafana/dashboards" / f"{uid}.json").read_text(encoding="utf-8")
    )
    target = next(p for p in dashboard["panels"] if p["id"] == donor_id)["targets"][0]
    assert target["parser"] == "backend"
    assert "${run_id:percentencode}" in target["root_selector"]
    assert (
        "uql" not in target
    )  # JSON literal interpolation must not enter a quoted UQL program.
    if uid == "bioetl-overview-v2":
        status = next(p for p in dashboard["panels"] if p["id"] == 9603)
        projection = next(
            t for t in status["transformations"] if t["id"] == "filterFieldsByName"
        )
        assert "execution_state" in projection["options"]["include"]["names"]


@pytest.mark.parametrize(
    ("requested", "payload", "expected"),
    [
        (
            "-",
            {
                "run_id": "latest",
                "execution_state": "UNFINISHED",
                "verdict": "INCOMPLETE",
            },
            "AUTO · latest run in scope",
        ),
        (["-"], {"run_id": "latest"}, "AUTO · latest run in scope"),
        ("$__all", {"run_id": "latest"}, "AUTO · latest run in scope"),
        (
            "finished",
            {"run_id": "finished", "execution_state": "SUCCESS", "verdict": "OK"},
            "EXPLICIT · Run ID",
        ),
        (["finished"], {"run_id": "finished"}, "EXPLICIT · Run ID"),
        (
            "id\"; $error('injection'); \"",
            {"run_id": "missing", "verdict": "UNKNOWN"},
            "EXPLICIT · Run ID",
        ),
        ("-", {"run_id": "-", "reason": "no_runs_in_scope"}, "NO RUN · empty scope"),
        ("-", {"run_id": None, "reason": "request_failed"}, "Context unavailable"),
    ],
)
def test_query_context_is_explicit_and_clock_is_query_evaluation(
    requested, payload, expected, requested_pipeline="$__all"
):
    row = _assert_query_context(
        requested, payload, expected, requested_pipeline=requested_pipeline
    )
    assert row["context"] == expected


def _assert_query_context(requested, payload, expected, requested_pipeline="$__all"):
    node = shutil.which("node")
    module = os.environ.get("JSONATA_MODULE")
    if not node or not module or not Path(module).exists():
        pytest.skip("Set JSONATA_MODULE to exercise the real JSONata engine")
    # Grafana's JSON formatter leaves scalar values unquoted. URI encoding
    # inside our own quoted literal also protects quote-bearing URL values.
    value = requested[0] if isinstance(requested, list) else requested
    expression = RUN_SELECTION_CONTEXT.replace(
        "${run_id:percentencode}", quote(value, safe="~()*!.'")
    ).replace("${pipeline:percentencode}", quote(requested_pipeline, safe="~()*!.'"))
    script = "const fs=require('fs'); const q=JSON.parse(fs.readFileSync(0,'utf8')); const expr=require(q.module)(q.expr); expr.registerFunction('now',()=>q.now); expr.evaluate(q.payload).then(x=>process.stdout.write(JSON.stringify(x))).catch(e=>{console.error(e.message);process.exit(1)});"
    checked_clock = datetime(2026, 11, 11, 10, tzinfo=UTC)
    result = subprocess.run(
        [node, "-e", script],
        input=json.dumps(
            {
                "module": module,
                "expr": expression,
                "payload": payload,
                "now": checked_clock.isoformat(),
            }
        ),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    rows = json.loads(result.stdout)
    row = rows[0]
    assert row["context"] == expected
    assert row["_bioetl_frame"] == "selection_context"
    assert row["execution_state"] == payload.get("execution_state", "UNKNOWN")
    assert row["verdict"] == payload.get("verdict", "UNKNOWN")
    checked_at = datetime.fromisoformat(
        row["context_checked_at"].replace("Z", "+00:00")
    )
    assert checked_at == checked_clock
    summary = payload.get("summary") or []
    assert row["saved_assessment_at"] == (
        summary[0].get("evaluation_at") if summary else None
    )
    assert "selection_context" not in payload
    return row


def test_overview_keeps_raw_context_clock_name_and_offset():
    from scripts.ops.observability.grafana._run_selection_context import (
        stamp_run_selection_context,
    )

    root = Path(__file__).resolve().parents[5]
    model = root / "grafana/dashboards/bioetl-overview-v2.json"
    payload = json.loads(model.read_text(encoding="utf-8"))
    for _ in range(2):
        panel = next(p for p in payload["panels"] if p["id"] == 99)
        organize = next(t for t in panel["transformations"] if t["id"] == "organize")
        assert "context_checked_at" not in organize["options"]["renameByName"]
        clock = next(
            item
            for item in panel["fieldConfig"]["overrides"]
            if item["matcher"]["options"] == "context_checked_at"
        )
        assert {"id": "unit", "value": "time:YYYY-MM-DD HH:mm [UTC]Z"} in clock[
            "properties"
        ]
        stamp_run_selection_context(payload)


def test_dq_context_generation_keeps_nested_disclosure_position_stable():
    from copy import deepcopy
    from scripts.ops.observability.grafana._run_selection_context import (
        stamp_run_selection_context,
    )

    root = Path(__file__).resolve().parents[5]
    payload = json.loads(
        (root / "grafana/dashboards/bioetl-dq-v2.json").read_text(encoding="utf-8")
    )
    disclosure = next(p for p in payload["panels"] if p["id"] == 9450)
    disclosure["gridPos"]["y"] = 25
    disclosure["panels"][0]["gridPos"]["y"] = 26
    stamp_run_selection_context(payload)
    context = next(p for p in payload["panels"] if p["id"] == 9400)
    assert context["type"] == "stat"
    assert context["options"]["reduceOptions"]["fields"] == "/.*/"
    organized = next(t for t in context["transformations"] if t["id"] == "organize")
    assert organized["options"]["renameByName"] == {
        "context": "Context",
        "saved_assessment_at": "Saved at",
        "assessment_age_seconds": "Saved age",
    }
    assert organized["options"]["indexByName"]["context_checked_at"] == 1
    first = deepcopy(payload)
    assert disclosure["gridPos"]["y"] == 22
    assert disclosure["panels"][0]["gridPos"]["y"] == 23
    stamp_run_selection_context(payload)
    assert payload == first


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        ("chembl_activity", "EXPLICIT · Run ID"),
        ("$__all", "EXPLICIT · Run ID"),
        ("chembl_assay", "EXPLICIT · Pipeline mismatch — choose All"),
        ('id"; $error("injection"); "', "EXPLICIT · Pipeline mismatch — choose All"),
    ],
)
def test_exact_uuid_context_discloses_pipeline_mismatch(pipeline, expected):
    row = _assert_query_context(
        "finished",
        {
            "run_id": "finished",
            "pipeline": "chembl_activity",
            "execution_state": "SUCCESS",
            "verdict": "OK",
        },
        expected,
        requested_pipeline=pipeline,
    )
    assert row["context"] == expected
