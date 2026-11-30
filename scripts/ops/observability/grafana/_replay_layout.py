"""Focused selected-run replay workspace; preserve diagnostics behind two rows."""

_IDENTITY_SCOPE_COPY = (
    "Exact Run ID selects evidence; the Workflow filter only narrows the run catalog. "
    "Catalog freshness does not establish evidence freshness."
)


def _apply_exact_identity_scope(panel: dict) -> None:
    """Keep catalog-only selection and freshness flags out of evidence requests."""
    for target in panel["targets"]:
        url = target.get("url", "")
        if url.startswith("/ops/control-plane/identity-evidence?"):
            endpoint, query = url.split("?", 1)
            relevant = "&".join(
                part
                for part in query.split("&")
                if part.partition("=")[0] not in {"workflow", "allow_stale"}
            )
            target["url"] = f"{endpoint}?{relevant}"
    description = panel["description"]
    if _IDENTITY_SCOPE_COPY not in description:
        panel["description"] = f"{description} {_IDENTITY_SCOPE_COPY}"


def apply_replay_layout(payload: dict) -> None:
    """Keep verdict, checks and evidence together without deleting backend checks."""
    pending = list(payload["panels"])
    by_id = {}
    while pending:
        panel = pending.pop()
        by_id[panel["id"]] = panel
        pending.extend(panel.get("panels", []))

    def place(panel_id: int, x: int, y: int, w: int, h: int) -> dict:
        panel = by_id[panel_id]
        panel["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
        return panel

    # F-08: h=11 keeps checks above the measured 1366×768 fold
    # (FIRST_WINDOW_PANEL_BOTTOM=17) so chrome does not collide with 9408 at
    # y=18. Pagination still exposes every readiness row (layout-budgets
    # max_rows=5). The two-row gap to y=18 is the first-window fold margin.
    checks = place(9423, 0, 5, 24, 11)
    checks["options"].update(
        cellHeight="sm", sortBy=[{"displayName": "Result", "desc": False}]
    )
    # Alphabetic order is fail, n/a, pass, unknown; explicit sorting puts unknown
    # immediately after fail while preserving every check and evidence reference.
    target = checks["targets"][0]
    target.update(
        parser="uql",
        root_selector="",
        uql=(
            "parse-json | jsonata \"replay_checks^(result='fail' ? 0 : "
            "result='unknown' ? 1 : result='pass' ? 2 : 3)\""
        ),
    )
    checks["options"].pop("sortBy", None)
    # Below-fold evidence stays at first_window_y=18; height unchanged (F-08
    # overlap was from 9423 chrome, not from shrinking 9408).
    evidence = place(9408, 0, 18, 24, 10)
    evidence["title"] = "Review Replay Evidence"
    evidence["description"] = (
        "SELECTED RUN · All identity anchors, missing first. Presence is not verification. VALID EMPTY means the successful response contains no anchors. "
        "Exact Replay Checks determines readiness. Inspect a value to copy it in full. "
        "No rows is not a pass; missing evidence is UNKNOWN and failed requests are QUERY ERROR."
    )
    _apply_exact_identity_scope(evidence)
    _apply_exact_identity_scope(by_id[9406])
    target = evidence["targets"][0]
    target["url"] = target["url"].replace("&priority=P1", "")
    target.update(
        parser="uql",
        root_selector="",
        uql=(
            "parse-json | jsonata \"summary.overall_status='SELECT RUN' ? "
            "[{'label':'Run selection','priority':'—','present':false,"
            "'status':'SELECT RUN','value_full':'Choose a Run ID',"
            "'why':'No exact-run evidence has been requested.'}] : "
            '[rows^(present ? 1 : 0, priority, name)]"'
        ),
    )
    names = ["label", "priority", "present", "status", "value_full", "why"]
    evidence["transformations"] = [
        {"id": "filterFieldsByName", "options": {"include": {"names": names}}},
        {
            "id": "organize",
            "options": {
                "indexByName": {name: index for index, name in enumerate(names)},
                "renameByName": dict(
                    zip(
                        names,
                        [
                            "Parameter",
                            "Priority",
                            "Present",
                            "Result",
                            "Value",
                            "Purpose",
                        ],
                        strict=True,
                    )
                ),
            },
        },
    ]
    evidence["fieldConfig"] = {
        "defaults": {
            "noValue": "UNKNOWN",
            "custom": {"inspect": True, "wrapText": False},
        },
        "overrides": [
            {
                "matcher": {"id": "byName", "options": name},
                "properties": [{"id": "custom.width", "value": width}],
            }
            for name, width in (
                ("Parameter", 230),
                ("Priority", 75),
                ("Present", 80),
                ("Result", 100),
                ("Value", 310),
            )
        ],
    }
    base = "/api/datasources/proxy/uid/bioetl-ops-http"
    query = "pipeline=${pipeline:percentencode}&run_type=${run_type:percentencode}&run_id=${run_id:percentencode}"
    evidence["links"] = [
        {
            "title": "Full identity report",
            "url": base
            + "/ops/control-plane/identity-evidence?"
            + query
            + "&view=copy_values",
            "targetBlank": True,
        },
        {
            "title": "Find complete runs",
            "url": base
            + "/ops/control-plane/latest-complete-run?"
            + query
            + "&workflow=${workflow:percentencode}&error_as_row=1",
            "targetBlank": True,
        },
        {
            "title": "Check BioETL Ops HTTP health",
            "url": base + "/health/live",
            "targetBlank": True,
        },
    ]
    verdict = place(9422, 15, 2, 9, 3)
    verdict["fieldConfig"]["overrides"] = []
    # F-03: render status_display so TIMEOUT/QUEUE survive value maps; keep
    # canonical verdict in the frame for contracts (hidden by design pass).
    # textMode value_and_name shows explanation beside status_display; the
    # following design pass owns the operator-facing description copy.
    verdict["options"].update(
        textMode="value_and_name",
        reduceOptions={
            "values": False,
            "calcs": ["lastNotNull"],
            "fields": "status_display",
        },
    )
    verdict["transformations"] = [
        {
            "id": "filterFieldsByName",
            "options": {
                "include": {"names": ["status_display", "verdict", "explanation"]}
            },
        }
    ]
    trust = place(9418, 0, 28, 24, 5)
    trust["fieldConfig"]["defaults"]["links"] = [
        {
            "title": "Open Run Explorer",
            "url": "/d/bioetl-run-explorer-v1/1-run-explorer?${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}&${__url_time_range}",
            "includeVars": False,
            "targetBlank": False,
        }
    ]
    trust["options"]["cellHeight"] = "sm"
    trust["options"]["footer"] = {"show": False, "enablePagination": False}

    def row(panel_id: int, title: str, y: int, ids: tuple[int, ...]) -> dict:
        return {
            "id": panel_id,
            "type": "row",
            "title": title,
            "collapsed": True,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
            "panels": [
                place(child, 0, y + 1 + index * 9, 24, 9)
                for index, child in enumerate(ids)
            ],
        }

    payload["panels"] = [
        place(1000, 0, 0, 24, 2),
        place(9400, 0, 2, 15, 3),
        verdict,
        checks,
        evidence,
        trust,
        row(9430, "Inspect Manifest / Lineage / Retention", 33, (9414, 9415, 9416)),
        row(9431, "Inspect Resume / Checkpoint", 34, (9413, 9406)),
    ]
