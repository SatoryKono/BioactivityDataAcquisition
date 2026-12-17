"""Isolated HTTP input for the rev.04 browser checks."""

import json
import sys
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from time import perf_counter, sleep
from urllib.parse import parse_qs, urlsplit

import yaml

FIXTURE = json.loads(Path(__file__).with_name("rev04.json").read_text(encoding="utf-8"))
ROOT = Path(__file__).resolve().parents[4]
CONTRACT = yaml.safe_load(
    (ROOT / "docs/03-guides/dashboards/contracts/selector-contracts.yaml").read_text(
        encoding="utf-8"
    )
)["catalog_availability"]
RUN = FIXTURE["run"]
NOW = datetime.fromisoformat(FIXTURE["now"])
STATE = {"case": "healthy", "age": 8}
EVENTS = []
LOCK = Lock()


def selected(query, case):
    run_id = query.get("run_id", "-")
    pipeline = query.get("pipeline", ".*")
    if run_id == "-":
        return 200, {
            "run_id": "-",
            "reason": "exact_run_required",
            "verdict": "SELECT RUN",
        }
    if run_id != RUN["run_id"] or pipeline not in (".*", RUN["pipeline"]):
        return 200, {
            "run_id": run_id,
            "pipeline": pipeline,
            "reason": "selector_context_mismatch",
            "verdict": "NO RUNS",
        }
    row = {
        **RUN,
        "verdict": "OK",
        "execution_state": "SUCCESS",
        "status_display": "OK",
        "reason": "Synthetic isolated test",
    }
    if case == "unknown":
        row.pop("evaluation_at")
    trust = {
        "run_id": run_id,
        "processing_status": "SUCCESS",
        "trust_status": "OK",
        "reasons_count": 0,
        "evidence_observed_at": row.get("evaluation_at"),
    }
    readiness = {"run_id": run_id, "verdict": "READY", "status_display": "READY"}
    return 200, {
        **row,
        "summary": [row],
        "presentation_summary": [row],
        "presentation_domains": [
            {**row, "domain": name, "run_verdict": "OK"}
            for name in (
                "Workflow",
                "Pipeline",
                "Provider",
                "Data Quality",
                "Storage",
                "Replay",
            )
        ],
        "presentation_trust": [trust],
        "replay_readiness": [readiness],
        "replay_checks": [
            {"code": "manifest", "result": "pass", "evidence_ref": "test"}
        ],
    }


def catalog(dimension, case, age):
    observed = NOW - timedelta(seconds=age)
    if case == "old":
        observed = datetime.fromisoformat(FIXTURE["observed_at"])
        state = "unavailable"
    elif case == "unknown":
        observed, state = None, "unknown"
    elif age < CONTRACT["fresh_seconds"]:
        state = "fresh"
    elif age < CONTRACT["maximum_snapshot_age_seconds"]:
        state = "stale"
    else:
        observed, state = None, "unavailable"
    value = RUN.get(dimension)
    items = (
        [{"text": value, "value": value}] if value and state != "unavailable" else []
    )
    return 200, {
        "items": items,
        "catalog": {
            "state": state,
            "observed_at": observed and observed.isoformat(),
            "age_seconds": age if observed else None,
        },
    }


def response(path, query, case, age):
    if path == "/ops/control-plane/filter-options":
        if case == "catalog_error":
            return 503, {"message": "Synthetic catalog unavailable"}
        return catalog(query.get("dimension"), case, age)
    if path == "/ops/control-plane/selector-context":
        return 200, {
            "requested": query,
            "selected": RUN if query.get("run_id") == RUN["run_id"] else {},
        }
    if case == "backend_error" and path.startswith("/ops/observability/"):
        return 503, {"message": "Synthetic source unavailable"}
    if path == "/ops/observability/selected-run-status":
        return selected(query, case)
    if path == "/ops/observability/pipeline-run-reports":
        if case in {"loading", "timeout"}:
            sleep(3 if case == "loading" else 18)
        if case == "healthy":
            return 200, {"index_state": "ok", "items": [{**RUN, "status": "SUCCESS"}]}
        return 200, {"index_state": "valid_empty", "items": []}
    if path == "/ops/observability/processed-records":
        return 200, {
            "rows": [
                {"parameter": "01 bronze_records", "value": 1, "percentage": "100"},
                {"parameter": "02 silver_valid_records", "value": 0, "percentage": "0"},
            ]
        }
    return 404, {"message": "Outside the fixture"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        route = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(route.query).items()}
        started = perf_counter()
        with LOCK:
            if route.path == "/fixture/state":
                STATE.update(
                    case=query.get("case", "healthy"), age=int(query.get("age", 8))
                )
                EVENTS.clear()
            case, age = STATE["case"], STATE["age"]
            events = list(EVENTS)
        if route.path == "/fixture/state":
            status, payload = 200, {"case": case, "age": age}
        elif route.path == "/fixture/events":
            status, payload = 200, events
        elif route.path == "/matrix-ready":
            status, payload = 200, {"ready": True}
        else:
            status, payload = response(route.path, query, case, age)
            with LOCK:
                EVENTS.append(
                    {
                        "case": case,
                        "path": route.path,
                        "query": query,
                        "status": status,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                    }
                )
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # The timeout case is expected to outlive the viewer's request.
            return


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler) as server:
        server.serve_forever()
