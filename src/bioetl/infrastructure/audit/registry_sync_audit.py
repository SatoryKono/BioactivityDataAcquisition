"""TC-RF-202. Verify the appendix extract separately from the full source."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import TypedDict

Row = Mapping[str, object]
EXPECTED_SHA_254 = "6a4df5ffd2b51a0d0bb6c9438038ff41063f369443fc76dce3f9037a070d1390"  # pragma: allowlist secret
EXPECTED_SHA_67 = "a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9"  # pragma: allowlist secret
_ROUTES = "1d9afc43466d02ad54f0922aba2bf1f1ae00676786770779b3e6af2cec399a5d"  # pragma: allowlist secret
_COHORT = "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"  # pragma: allowlist secret
_FIELDS = (
    "entity_id",
    "target_type",
    "organism",
    "taxonomy_id",
    "component_id",
    "accession",
    "form",
)


def _hash(keys: Iterable[str]) -> str:
    return hashlib.sha256("".join(x + "\n" for x in sorted(keys)).encode()).hexdigest()


def _source(payload: bytes, sheet: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""))
    cols = reader.fieldnames
    if not cols or len(set(cols)) != len(cols) or "target_id" not in cols:
        raise ValueError("invalid source header")
    digest = hashlib.sha256(payload).hexdigest()
    records = []
    for pos, row in enumerate(reader, 2):
        if None in row or None in row.values() or not row["target_id"].strip():
            raise ValueError(f"malformed record {pos}")
        records.append({**row, "source_ref": f"{digest}:{sheet}:{pos}"})
    return records


def _index(rows: Iterable[Row]) -> dict[str, list[Row]]:
    index: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        key = row["target_id"]
        if not isinstance(key, str) or not key:
            raise ValueError("missing target_id")
        index[key].append(row)
    return dict(index)


def _require_appendix_keys(rows: list[dict[str, str]]) -> None:
    if len(rows) != 254 or _hash(r["target_id"] for r in rows) != EXPECTED_SHA_254:
        raise ValueError("appendix key mismatch")


def _require_parent_changes(rows: list[dict[str, str]]) -> None:
    parents = [r["target_id"] for r in rows if r["parent"] != r["proposed_parent"]]
    if len(parents) != 67 or _hash(parents) != EXPECTED_SHA_67:
        raise ValueError("parent changes mismatch")


def _require_route_signature(rows: list[dict[str, str]]) -> None:
    signature = _hash(
        "\t".join(r[f] for f in ("target_id", "route", "parent", "proposed_parent"))
        for r in rows
    )
    if signature != _ROUTES:
        raise ValueError("route or proposed parent mismatch")


def _routes(rows: list[dict[str, str]]) -> dict[str, int]:
    _require_appendix_keys(rows)
    _require_parent_changes(rows)
    _require_route_signature(rows)
    return dict(Counter(r["route"] for r in rows))


def _compare_fields(left: Row, right: Row, *, proposals: bool) -> tuple[str, ...]:
    fields: tuple[str, ...] = _FIELDS
    if not proposals:
        return fields
    fields += (
        "parent",
        "original_subclass",
        "proposed_parent",
        "proposed_subclass",
        "route",
    )
    if (
        left.get("route") == "activity_annotation"
        or left.get("activity")
        or right.get("activity")
    ):
        fields += ("activity",)
    return fields


def _compare_state(missing: list[str], mismatched: list[str]) -> str:
    if mismatched:
        return "MISMATCHED"
    if missing:
        return "INSUFFICIENT_EVIDENCE"
    return "MATCHED"


def _compare(left: Row, right: Row, *, proposals: bool = False) -> dict[str, object]:
    fields = _compare_fields(left, right, proposals=proposals)
    missing = [
        k
        for k in fields
        if not str(left.get(k) or "").strip() or not str(right.get(k) or "").strip()
    ]
    mismatched = [
        k for k in fields if k not in missing and str(left[k]) != str(right[k])
    ]
    return {
        "left": left.get("source_ref"),
        "right": right.get("source_ref"),
        "state": _compare_state(missing, mismatched),
        "missing": missing,
        "mismatched": mismatched,
    }


class _Link(TypedDict):
    source: dict[str, str]
    state: str
    pairs: list[dict[str, object]]


def _link(
    records: list[dict[str, str]],
    index: dict[str, list[Row]],
    *,
    proposals: bool = False,
) -> list[_Link]:
    links: list[_Link] = []
    for record in records:
        candidates = index.get(record["target_id"], [])
        pairs = [
            _compare(record, candidate, proposals=proposals) for candidate in candidates
        ]
        if not pairs:
            state = "ABSENT"
        elif len(pairs) > 1:
            state = "AMBIGUOUS"
        else:
            state = str(pairs[0]["state"])
        links.append({"source": record, "state": state, "pairs": pairs})
    return links


def _gold_id(value: object) -> str | None:
    """Allow a nullable integer stored as a Delta float without truncating it."""
    if value is None or value == "":
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (str, int)) and str(value).isdecimal() and int(value) > 0:
        return str(int(value))
    raise ValueError("invalid Gold identifier")


def _gold_row(row: Row) -> dict[str, object]:
    accessions = json.loads(str(row["component_accessions"]))
    form = json.loads(str(row["target_components"]))
    return {
        **row,
        "component_id": _gold_id(row["primary_component_id"]),
        "taxonomy_id": _gold_id(row["taxonomy_id"]),
        "accession": accessions[0]
        if isinstance(accessions, list) and len(accessions) == 1
        else None,
        "form": form.get("component_description") if isinstance(form, dict) else None,
        "source_ref": f"gold-v13:{row['entity_id']}",
    }


def _gold_tier(labels: list[str]) -> str:
    if not labels:
        return "empty"
    if set(labels) == {"Other protein targets"}:
        return "generic"
    if all(label.startswith("Unresolved ") for label in labels):
        return "unresolved"
    raise ValueError("unexpected concrete assignment")


def _official_conflict(record: dict[str, str], row: Row) -> bool:
    return (
        record["route"] == "parent"
        and bool(row["iuphar_class"])
        and row["iuphar_class"] != record["proposed_parent"]
    )


def _check_gold(
    records: list[dict[str, str]], index: dict[str, list[Row]]
) -> dict[str, object]:
    tiers: Counter[str] = Counter()
    official: list[str] = []
    for r in records:
        key = r["target_id"]
        if key not in index or len(index[key]) != 1:
            raise ValueError("Gold identity ambiguity")
        row = index[key][0]
        if row["effective_class"] != r["parent"]:
            raise ValueError("parent mismatch")
        labels = json.loads(str(row["effective_subclasses"]))
        if not isinstance(labels, list):
            raise ValueError("invalid Gold subclass array")
        tiers[_gold_tier(labels)] += 1
        if _official_conflict(r, row):
            official.append(key)
    if tiers != {"empty": 198, "generic": 50, "unresolved": 6} or len(official) != 28:
        raise ValueError("Gold distribution drift")
    return {"tiers": dict(tiers), "official_conflicts": sorted(official)}


def _apply_gold(
    report: dict[str, object],
    gold: Iterable[Row],
    appendix_rows: list[dict[str, str]],
    full_rows: list[dict[str, str]],
) -> None:
    index = _index(_gold_row(r) for r in gold)
    if _hash(index) != _COHORT or any(len(v) != 1 for v in index.values()):
        raise ValueError("invalid Gold cohort")
    if appendix_rows:
        report.update(
            _check_gold(appendix_rows, index), a_gold=_link(appendix_rows, index)
        )
    if full_rows:
        report["b_gold"] = _link(full_rows, index)


def _matched_links(links: object, expected: int) -> bool:
    """Require one confirmed link per source row before calculating the residual."""
    return (
        isinstance(links, list)
        and len(links) == expected
        and all(link["state"] == "MATCHED" for link in links)
    )


def _full_cohort_complete(
    full: dict[str, list[Row]], full_rows: list[dict[str, str]]
) -> bool:
    addresses = {r["source_ref"] for r in full_rows}
    return len(full_rows) == 1857 and len(full) == 1857 and len(addresses) == 1857


def _pair_ready_for_signature(
    report: dict[str, object],
    links: list[_Link],
    full: dict[str, list[Row]],
    full_rows: list[dict[str, str]],
    gold_present: bool,
) -> set[str] | None:
    if not _full_cohort_complete(full, full_rows):
        return None
    if not _matched_links(links, 254):
        return None
    used = {str(x["pairs"][0]["right"]) for x in links}
    if len(used) != len(links):
        return None
    if not gold_present or not _matched_links(report.get("a_gold"), len(links)):
        return None
    if not _matched_links(report.get("b_gold"), len(full)):
        return None
    return used


def _apply_pair(
    report: dict[str, object],
    appendix_rows: list[dict[str, str]],
    full_rows: list[dict[str, str]],
    gold_present: bool,
) -> None:
    full = _index(full_rows)
    links = _link(appendix_rows, full, proposals=True)
    report.update(A_B="REVIEW_REQUIRED", a_b=links)
    used = _pair_ready_for_signature(report, links, full, full_rows, gold_present)
    if used is None:
        return
    addresses = {r["source_ref"] for r in full_rows}
    report.update(
        status="PENDING_SIGNATURE",
        A_B="MATCHED",
        residual=sorted(full.keys() - _index(appendix_rows).keys()),
        residual_refs=sorted(addresses - used),
    )


def _record_appendix_report(
    report: dict[str, object],
    appendix: bytes,
    rows: list[dict[str, str]],
    controls: Mapping[str, Iterable[str]] | None,
) -> None:
    report.update(
        A="KEYS_VERIFIED",
        routes=_routes(rows),
        rows_a=len(rows),
        sha_a=hashlib.sha256(appendix).hexdigest(),
    )
    if controls is not None:
        keys = set(_index(rows))
        report["intersections"] = {
            name: sorted(keys & set(ids)) for name, ids in controls.items()
        }


def _record_full_report(
    report: dict[str, object], full: bytes, rows: list[dict[str, str]]
) -> None:
    report.update(
        B="IMPORTED" if len(rows) == 1857 else "ROW_COUNT_MISMATCH",
        rows_b=len(rows),
        unique_b=len(_index(rows)),
        sha_b=hashlib.sha256(full).hexdigest(),
    )


def verify_registry(
    appendix: bytes | None = None,
    full: bytes | None = None,
    *,
    gold: Iterable[Row] | None = None,
    controls: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, object]:
    """Inspect CSV exports. Never infer the full table or sign an identity review."""
    report: dict[str, object] = {
        "status": "BLOCKED",
        "A": "BLOCKED",
        "B": "BLOCKED",
        "A_B": "BLOCKED",
        "residual": None,
        "handoff_allowed": False,
    }
    a = _source(appendix, "A") if appendix else []
    b = _source(full, "B") if full else []
    if a:
        _record_appendix_report(report, appendix or b"", a, controls)
    if b:
        _record_full_report(report, full or b"", b)
    if gold is not None:
        _apply_gold(report, gold, a, b)
    if a and b:
        _apply_pair(report, a, b, gold is not None)
    return report
