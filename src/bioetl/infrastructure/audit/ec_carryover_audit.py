"""RF-080. Replay transferred EC evidence without writing assignments."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from iuphar_target_class.bioetl_input import reconciled_target_ec
from iuphar_target_class.enzyme_subclasses import enzyme_working_subclass
from iuphar_target_class.normalization import parse_ec_numbers

HISTORY_VERSION = "iubmb-ec-transfer-2026-12-18"
_SCREEN = Path("configs/reference/iuphar/v37-subclasses-offline/enzymes.csv")
_REMAINING = Path("reports/evidence/target-gold-v13/rf005c-remaining.csv")
_COLUMNS = {"chembl": "component_ec", "uniprot": "reaction_ec"}
_TOKEN_COUNTS = {"3.6.4.10": 5, "3.6.4.12": 15, "3.6.4.13": 41}
_CONFLICTS = frozenset({"CHEMBL4523236", "CHEMBL6066487"})
_ONE_SOURCE = frozenset({"CHEMBL4879474"})
Row = Mapping[str, str]


def _ec(*levels: int) -> str:
    """Format an EC identifier from integer levels, never as a dotted literal."""
    return ".".join(str(level) for level in levels)


def _successor(
    levels: tuple[int, int, int, int],
    *,
    name: str,
    reaction: str,
    substrate: str,
    direction: str | None,
) -> dict[str, Any]:
    code = _ec(*levels)
    return {
        "code": code,
        "name": name,
        "reaction": reaction,
        "substrate": substrate,
        "direction": direction,
        "url": (
            "https://iubmb.qmul.ac.uk/enzyme/EC"
            + "/".join(str(level) for level in levels)
            + ".html"
        ),
    }


# Official IUBMB transfers. Branching entries stay HOLD without direction evidence.
_TRANSFERS: dict[str, dict[str, Any]] = {
    _ec(3, 6, 4, 10): {
        "year": 2025,
        "status": "transferred",
        "created": 2000,
        "url": "https://iubmb.qmul.ac.uk/enzyme/EC3/6/4/10.html",
        "url_status": "retrieved",
        "successors": (
            _successor(
                (5, 6, 1, 10),
                name="non-chaperonin molecular chaperone ATPase",
                reaction=(
                    "ATP hydrolysis unfolds a polypeptide or depolymerises an oligomer"
                ),
                substrate="polypeptide",
                direction=None,
            ),
        ),
    },
    _ec(3, 6, 4, 12): {
        "year": 2021,
        "status": "transferred",
        "created": 2009,
        "url": "https://iubmb.qmul.ac.uk/enzyme/EC3/6/4/12.html",
        "url_status": "retrieved",
        "successors": (
            _successor(
                (5, 6, 2, 3),
                name="DNA 5'-3' helicase",
                reaction="ATP hydrolysis unwinds duplex DNA",
                substrate="duplex DNA",
                direction="5'-3'",
            ),
            _successor(
                (5, 6, 2, 4),
                name="DNA 3'-5' helicase",
                reaction="ATP hydrolysis unwinds duplex DNA",
                substrate="duplex DNA",
                direction="3'-5'",
            ),
        ),
    },
    _ec(3, 6, 4, 13): {
        "year": 2024,
        "status": "transferred",
        "created": 2009,
        "url": "https://iubmb.qmul.ac.uk/enzyme/EC3/6/4/13.html",
        "url_status": "not_found",
        "mirror_url": "https://www.enzyme-database.org/query.php?ec=3.6.4.13",
        "successors": (
            _successor(
                (5, 6, 2, 5),
                name="RNA 5'-3' helicase",
                reaction="ATP hydrolysis unwinds duplex RNA",
                substrate="duplex RNA",
                direction="5'-3'",
            ),
            _successor(
                (5, 6, 2, 6),
                name="RNA 3'-5' helicase",
                reaction="ATP hydrolysis unwinds duplex RNA",
                substrate="duplex RNA",
                direction="3'-5'",
            ),
            _successor(
                (5, 6, 2, 7),
                name="DEAD-box RNA helicase",
                reaction="local strand separation without translocation",
                substrate="duplex RNA",
                direction=None,
            ),
        ),
    },
}


def transition_table() -> list[dict[str, Any]]:
    """Return the versioned old-to-successor table. Selection stays closed."""
    rows: list[dict[str, Any]] = []
    for original, record in _TRANSFERS.items():
        successors = [dict(item) for item in record["successors"]]
        rows.append(
            {
                "history_version": HISTORY_VERSION,
                "original": original,
                "year": record["year"],
                "created": record["created"],
                "status": record["status"],
                "url": record["url"],
                "url_status": record["url_status"],
                "mirror_url": record.get("mirror_url"),
                "successors": successors,
                "direction_required": len(successors) > 1,
                "selected_successor": None,
                "decision": "HOLD",
            }
        )
    return rows


def _history(codes: set[str]) -> list[dict[str, Any]]:
    table = {row["original"]: row for row in transition_table()}
    return [table[code] for code in sorted(codes) if code in table]


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} is not a mapping")
    return value


def _source_rows(evidence: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    sources = evidence.get("sources")
    if not isinstance(sources, list):
        raise ValueError("reconciliation sources missing")
    return [_mapping(item, "reconciliation source") for item in sources]


def _status(evidence: Mapping[str, Any]) -> str:
    status = evidence.get("status")
    if not isinstance(status, str):
        raise ValueError("reconciliation status missing")
    return status


def _groups(evidence: Mapping[str, Any]) -> list[int]:
    groups = evidence.get("groups")
    if not isinstance(groups, list) or not all(
        isinstance(item, int) for item in groups
    ):
        raise ValueError("reconciliation groups missing")
    return list(groups)


def _parsed_valid(source: Mapping[str, Any]) -> list[str]:
    parsed = source.get("parsed")
    if not isinstance(parsed, list):
        raise ValueError("parsed EC tokens missing")
    valid: list[str] = []
    for item in parsed:
        token = _mapping(item, "parsed EC token")
        raw = token.get("raw")
        if token.get("valid") is True and isinstance(raw, str):
            valid.append(raw)
    return valid


def _pair(row: Row, *, drop_uniprot_codes: bool = False) -> dict[str, Any]:
    accession = row["accession"]
    sources = {
        provider: {
            "raw": "" if drop_uniprot_codes and provider == "uniprot" else row[column],
            "accession": accession,
            "bound": True,
            "column": column,
            "target_id": row["target_id"],
            "primary_component_id": row["component_id"],
            "taxonomy_id": row["taxon"],
        }
        for provider, column in _COLUMNS.items()
    }
    return {"component_accessions": [accession], "target_ec_sources_v1": sources}


def _tokens(row: Row) -> set[str]:
    return {
        token
        for column in _COLUMNS.values()
        for token in row[column].split("|")
        if token
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _replay(row: Row, *, drop_uniprot_codes: bool = False) -> dict[str, Any]:
    """Model binding explicitly. These are not the actual provider bindings."""
    if not all(
        row[key].strip() for key in ("accession", "component_id", "taxon", "target_id")
    ):
        raise ValueError("missing identity")
    pair = _pair(row, drop_uniprot_codes=drop_uniprot_codes)
    _, raw_evidence = reconciled_target_ec(pair)
    evidence = _mapping(raw_evidence, "reconciliation evidence")
    valid = {
        str(source["provider"]): _parsed_valid(source)
        for source in _source_rows(evidence)
    }
    status = _status(evidence)
    groups = _groups(evidence)
    label = enzyme_working_subclass("Enzyme", status, groups, pair)
    history = _history(_tokens(row))
    return {
        "input": dict(row),
        "conditional": dict(evidence),
        "conditional_label": label,
        "valid_codes": valid,
        "reporting_sources": sum(bool(codes) for codes in valid.values()),
        "original_tokens": {
            "component_ec": row["component_ec"],
            "reaction_ec": row["reaction_ec"],
            "linked_ec": row["linked_ec"],
            "active_ec": row["active_ec"],
            "experimental_ec": row["experimental_ec"],
        },
        "history": history,
        "token_outcomes": [
            {
                "original": item["original"],
                "decision": "HOLD",
                "selected_successor": None,
                "candidates": [succ["code"] for succ in item["successors"]],
            }
            for item in history
        ],
        "working_subclass": label,
        "final_subclass": None,
        "write_allowed": False,
        "non_catalytic_replacement": False,
    }


def classify_token(raw: str) -> dict[str, Any]:
    """Describe one EC token without selecting a successor."""
    parsed = parse_ec_numbers(raw)
    if len(parsed) != 1:
        raise ValueError("classify_token expects one token")
    token = parsed[0]
    history = _history({token.raw})
    incomplete = token.valid and token.depth is not None and token.depth < 4
    return {
        "raw": token.raw,
        "valid": token.valid,
        "depth": token.depth,
        "top_group": int(token.confirmed_levels[0]) if token.confirmed_levels else None,
        "incomplete": incomplete,
        "transferred": bool(history),
        "decision": "HOLD" if history or not token.valid or incomplete else "OBSERVED",
        "selected_successor": None,
    }


def replacement_decision(*, catalytic: bool, history_hit: bool) -> dict[str, Any]:
    """Refuse automatic replacement, including for non-catalytic subunits."""
    return {
        "catalytic": catalytic,
        "history_hit": history_hit,
        "write_allowed": False,
        "selected_successor": None,
        "decision": "HOLD",
    }


def verify_ec_carryover(
    screen: Iterable[Row],
    remaining: Iterable[Row],
    *,
    gold: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Reject drift including swapped, duplicated and already missing assignments."""
    records = list(screen)
    cases = {
        row["target_id"]: row
        for row in records
        if row["disposition"] == "transferred_ec"
    }
    selected = [row for row in records if row["independent_screen"] == "EC_TRANSFERRED"]
    if (
        len(records) != 2057
        or len(cases) != 58
        or len({row["target_id"] for row in records}) != len(records)
    ):
        raise ValueError("enzyme screen count or uniqueness drift")
    if {row["target_id"] for row in selected} != cases.keys() or any(
        row["label"] != "Hydrolase" for row in selected
    ):
        raise ValueError("independent screen mismatch")
    gaps = [row["target_id"] for row in remaining]
    if len(set(gaps)) != 3617 or len(gaps) != 3617 or cases.keys() & set(gaps):
        raise ValueError("remaining cohort mismatch")
    results = {key: _replay(cases[key]) for key in sorted(cases)}
    counts = Counter(
        entry["original"] for row in results.values() for entry in row["history"]
    )
    if (
        dict(counts) != _TOKEN_COUNTS
        or sum(len(row["history"]) == 2 for row in results.values()) != 3
    ):
        raise ValueError("historical EC drift")
    conflicts = {
        key
        for key, row in results.items()
        if row["conditional"]["status"] == "conflicting_sources"
    }
    single = {
        key
        for key, row in results.items()
        if row["conditional"]["status"] == "single_group"
    }
    one_source = {key for key in single if results[key]["reporting_sources"] == 1}
    if (
        len(single) != 56
        or conflicts != _CONFLICTS
        or one_source != _ONE_SOURCE
        or len(single - one_source) != 55
    ):
        raise ValueError("provider reconciliation drift")
    dropped = _replay(cases["CHEMBL4879474"], drop_uniprot_codes=True)
    dual = next(key for key in sorted(single - one_source))
    dual_dropped = _replay(cases[dual], drop_uniprot_codes=True)
    if (
        dual_dropped["reporting_sources"] != 1
        or dual_dropped["conditional"]["status"] != "single_group"
        or results[dual]["reporting_sources"] != 2
    ):
        raise ValueError("bound empty source counted as confirmation")
    if gold is not None:
        _attach_snapshot(results, gold)
    return {
        "status": "HOLD" if gold is not None else "BLOCKED",
        "history_version": HISTORY_VERSION,
        "input_sha256": {
            "enzymes_csv": _sha256(_SCREEN) if _SCREEN.is_file() else None,
            "remaining_csv": _sha256(_REMAINING) if _REMAINING.is_file() else None,
        },
        "ec": len(results),
        "tokens": dict(counts),
        "single_group": len(single),
        "dual_source_single_group": len(single - one_source),
        "one_source": sorted(one_source),
        "conflicts": sorted(conflicts),
        "dropped_source_probe": {
            "target_id": dual,
            "before": results[dual]["reporting_sources"],
            "after": dual_dropped["reporting_sources"],
            "status_after": dual_dropped["conditional"]["status"],
        },
        "one_source_drop_is_noop": dropped["reporting_sources"] == 1,
        "gold_comparison": "attached" if gold is not None else "BLOCKED",
        "transition_table": transition_table(),
        "cases": results,
        "write_allowed": False,
    }


def unbound_source_replay(row: Row) -> dict[str, Any]:
    """Repeat reconciliation with the UniProt source present but unbound."""
    pair = _pair(row)
    sources = pair["target_ec_sources_v1"]
    if not isinstance(sources, dict):
        raise ValueError("source pair missing")
    uniprot = sources["uniprot"]
    if not isinstance(uniprot, dict):
        raise ValueError("uniprot source missing")
    uniprot["bound"] = False
    _, raw_evidence = reconciled_target_ec(pair)
    evidence = _mapping(raw_evidence, "reconciliation evidence")
    valid = {
        str(source["provider"]): _parsed_valid(source)
        for source in _source_rows(evidence)
        if source.get("component_bound") is True
    }
    return {
        "status": _status(evidence),
        "groups": _groups(evidence),
        "bound_valid_codes": valid,
        "write_allowed": False,
    }


def same_reaction_labels(old: str, successor: str) -> dict[str, Any]:
    """Old and successor labels of one reaction must not become Multifunctional."""
    raw = f"{old}|{successor}"
    pair = {
        "component_accessions": ["P00000"],
        "target_ec_sources_v1": {
            "chembl": {
                "raw": raw,
                "accession": "P00000",
                "bound": True,
                "column": "component_ec",
            },
            "uniprot": {
                "raw": raw,
                "accession": "P00000",
                "bound": True,
                "column": "reaction_ec",
            },
        },
    }
    _, raw_evidence = reconciled_target_ec(pair)
    evidence = _mapping(raw_evidence, "reconciliation evidence")
    label = enzyme_working_subclass(
        "Enzyme", _status(evidence), _groups(evidence), pair
    )
    return {
        "status": _status(evidence),
        "groups": _groups(evidence),
        "label": label,
        "multifunctional": label == "Multifunctional",
    }


def _attach_snapshot(
    results: dict[str, dict[str, Any]], gold: Iterable[Mapping[str, Any]]
) -> None:
    for row in gold:
        key = row["target_id"]
        if key not in results:
            continue
        case = results[key]
        expected = case["input"]
        if (
            "actual" in case
            or row["primary_component_id"] != int(expected["component_id"])
            or row["taxonomy_id"] != int(expected["taxon"])
        ):
            raise ValueError(f"unbound or duplicate Gold row {key}")
        if (
            json.loads(row["component_accessions"]) != [expected["accession"]]
            or row["effective_class"] != "Enzyme"
        ):
            raise ValueError("Gold accession or parent mismatch")
        case["actual"] = {
            field: row[field]
            for field in (
                "effective_class",
                "effective_subclasses",
                "ec_assignment_status",
                "target_working_subclass",
                "ec_evidence",
                "component_accessions",
            )
        }
    if any("actual" not in case for case in results.values()):
        raise ValueError("incomplete Gold comparison")


def top_groups(tokens: Sequence[str]) -> set[int]:
    """Collect confirmed EC top groups from already split tokens."""
    groups: set[int] = set()
    for raw in tokens:
        parsed = parse_ec_numbers(raw)
        if len(parsed) != 1 or not parsed[0].confirmed_levels:
            raise ValueError(f"top group unavailable for {raw}")
        groups.add(int(parsed[0].confirmed_levels[0]))
    return groups
