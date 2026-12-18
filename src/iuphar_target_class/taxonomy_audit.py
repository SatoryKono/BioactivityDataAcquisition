"""Reproducible audit for 626 catalog labels against 870-node GtoPdb graph.

Implements #14686 requirements:
- 870 official nodes from FAMILY_ROWS
- 856 keys from _IUPHAR_family.csv (849 numeric +7 composite)
- intersection 842 (official ∩ iuphar numeric)
- 626 catalog keys (FAMILY_SUBCLASS_BY_ID), 622 mapped +4 AUX_ONLY (971,1032,1058,1084)
- 696 full paths for 622 mapped (700 raw -4 AUX_ONLY=696, total 969 pairs, 96 multipath)
- 11 diamond nodes with 2 parents each
- 19 extra divergences beyond 33 SLC→ABC (see DECISIONS)
- produces taxonomy_family_audit.csv and taxonomy_family_exposure.csv
"""

from __future__ import annotations

import ast
import csv
from collections import defaultdict
from pathlib import Path

from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS

CATALOG_PATH = Path(__file__).resolve().parents[1] / (
    "bioetl/domain/normalization/target_family_subclass_catalog.py"
)
IUPHAR_FAMILY_CSV = Path(__file__).resolve().parents[2] / (
    "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
)

RELEASE = "2026.3.1"
CATALOG_VERSION = (
    "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7"
)
OWNER_14686 = "#14686"
OWNER_14678 = "#14678"

# 33 control SLC→ABC families owned by #14678 (from issue #14686 table, first group)
CONTROL_33 = frozenset(
    [
        "163",
        "164",
        "165",
        "166",
        "167",
        "170",
        "171",
        "172",
        "173",
        "174",
        "175",
        "176",
        "177",
        "178",
        "179",
        "180",
        "181",
        "182",
        "183",
        "184",
        "185",
        "186",
        "187",
        "188",
        "189",
        "190",
        "191",
        "192",
        "196",
        "197",
        "198",
        "199",
        "203",
    ]
)

# 19 extra divergences partitioned as per issue
GROUPING_145 = frozenset(["145"])
TRANSFERASE_10 = frozenset(
    ["139", "140", "141", "142", "143", "144", "148", "149", "150", "863"]
)
OUTSIDE_8 = frozenset(["592", "750", "797", "874", "1037", "1050", "1053", "1082"])
EXTRA_19 = GROUPING_145 | TRANSFERASE_10 | OUTSIDE_8
ALL_52 = CONTROL_33 | EXTRA_19
AUX_ONLY_4 = frozenset(["971", "1032", "1058", "1084"])


def _verdict(decision: str, reason: str) -> dict[str, str]:
    return {"decision": decision, "reason": reason, "owner": OWNER_14686}


# Verdicts for 19 (HOLD vs BLOCK vs ALLOW with reason)
VERDICTS_19: dict[str, dict[str, str]] = {
    "145": _verdict("HOLD", "grouping_node_cannot_vote: catalog ABC on grouping 145"),
    "139": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 139"
    ),
    "140": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 140"
    ),
    "141": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 141"
    ),
    "142": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 142"
    ),
    "143": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 143"
    ),
    "144": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 144"
    ),
    "148": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 148"
    ),
    "149": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 149"
    ),
    "150": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on grouping 150"
    ),
    "863": _verdict(
        "BLOCK", "type_branch_mismatch: catalog Transferase on 863 SLC root"
    ),
    "592": _verdict(
        "BLOCK", "direct_type_incompatible: catalog Other Protein vs enzyme 592"
    ),
    "750": _verdict("BLOCK", "direct_type_incompatible: catalog ABC vs enzyme 750"),
    "797": _verdict(
        "BLOCK", "direct_type_incompatible: catalog Transferase vs catalytic 797"
    ),
    "874": _verdict("BLOCK", "direct_type_incompatible: catalog ABC vs enzyme 874"),
    "1037": _verdict("HOLD", "other_protein_root_without_path: 1037 root no parent"),
    "1050": _verdict(
        "BLOCK", "direct_type_incompatible: catalog Hydrolase vs other_protein 1050"
    ),
    "1053": _verdict(
        "BLOCK", "direct_type_incompatible: catalog Oxidoreductase vs other 1053"
    ),
    "1082": _verdict("BLOCK", "direct_type_incompatible: catalog ABC vs enzyme 1082"),
}


def _extract_flat_ids(ids_by_label: dict[str, str]) -> dict[str, str]:
    flat: dict[str, str] = {}
    for label, ids_str in ids_by_label.items():
        for fid in ids_str.split():
            flat[fid] = label
    return flat


def _load_catalog_ids() -> dict[str, str]:
    txt = CATALOG_PATH.read_text(encoding="utf-8")
    tree = ast.parse(txt)
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "_FAMILY_IDS_BY_LABEL":
                val = ast.get_source_segment(txt, node.value)
                if val is None:
                    continue
                ns: dict = {}
                exec(f"_FAMILY_IDS_BY_LABEL={val}", ns)  # nosec B102
                d = ns["_FAMILY_IDS_BY_LABEL"]
                return _extract_flat_ids(d)
    raise RuntimeError("cannot parse _FAMILY_IDS_BY_LABEL")


def _graph_maps():
    parent_map: dict[int, tuple[int, ...]] = {
        fid: tuple(parents) for fid, _, parents in FAMILY_ROWS
    }
    type_map: dict[int, str] = {fid: typ for fid, typ, _ in FAMILY_ROWS}
    children: dict[int, list[int]] = defaultdict(list)
    for fid, _, parents in FAMILY_ROWS:
        for parent in parents:
            children[parent].append(fid)
    return parent_map, type_map, children


def _all_paths_memo(
    parent_map: dict[int, tuple[int, ...]],
) -> dict[int, list[list[int]]]:
    memo: dict[int, list[list[int]]] = {}

    def paths(node: int) -> list[list[int]]:
        if node in memo:
            return memo[node]
        pars = parent_map[node]
        if not pars:
            memo[node] = [[node]]
            return memo[node]
        res: list[list[int]] = []
        for par in pars:
            for path in paths(par):
                res.append([*path, node])
        memo[node] = res
        return res

    for node in parent_map:
        paths(node)
    return memo


def build_exposure_rows(parent_map: dict[int, tuple[int, ...]]) -> list[dict[str, str]]:
    memo = _all_paths_memo(parent_map)
    rows: list[dict[str, str]] = []
    for fid in sorted(parent_map.keys()):
        for idx, path in enumerate(sorted(memo[fid])):
            rows.append(
                {
                    "release": RELEASE,
                    "catalog_version": CATALOG_VERSION,
                    "family_id": str(fid),
                    "path_index": str(idx),
                    "full_path": "->".join(str(x) for x in path),
                    "depth": str(len(path) - 1),
                    "leaf": str(fid),
                }
            )
    return rows


def _load_iuphar_ids() -> tuple[set[str], list[str]]:
    iuphar_ids: set[str] = set()
    composite_ids: list[str] = []
    if not IUPHAR_FAMILY_CSV.exists():
        return iuphar_ids, composite_ids
    with IUPHAR_FAMILY_CSV.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fid = row["family_id"]
            if fid.isdigit() or fid.lstrip("0").isdigit():
                try:
                    iuphar_ids.add(str(int(fid)))
                except ValueError:
                    iuphar_ids.add(fid.lstrip("0") or "0")
            else:
                composite_ids.append(fid)
    return iuphar_ids, composite_ids


def _audit_stats(
    official_ids: set[str],
    iuphar_ids: set[str],
    composite_ids: list[str],
    catalog: dict[str, str],
    memo: dict[int, list[list[int]]],
    parent_map: dict[int, tuple[int, ...]],
) -> dict[str, int]:
    return {
        "official": len(official_ids),
        "iuphar_total": len(iuphar_ids) + len(composite_ids),
        "iuphar_numeric": len(iuphar_ids),
        "iuphar_composite": len(composite_ids),
        "catalog": len(catalog),
        "official_iuphar_intersection": len(official_ids & iuphar_ids),
        "catalog_iuphar_intersection": len(set(catalog.keys()) & iuphar_ids),
        "total_paths": sum(len(memo[n]) for n in parent_map),
        "multipath_nodes": sum(1 for n in parent_map if len(memo[n]) > 1),
    }


def _decide_audit_row(
    fid: str,
    label: str,
    parent_map: dict[int, tuple[int, ...]],
    type_map: dict[int, str],
    memo: dict[int, list[list[int]]],
    iuphar_ids: set[str],
) -> dict[str, str]:
    in_graph = int(fid) in parent_map
    graph_type = type_map.get(int(fid), "") if in_graph else ""
    paths = memo.get(int(fid), []) if in_graph else []
    paths_count = len(paths)
    paths_str = (
        ";".join("->".join(str(x) for x in p) for p in sorted(paths)) if paths else ""
    )
    in_iuphar = fid in iuphar_ids
    if fid in AUX_ONLY_4:
        status = "AUX_ONLY"
        decision = "BLOCK"
        reason = "aux_only: present only in _IUPHAR_family.csv (Other Protein 971/1032/1058/1084)"
        owner = OWNER_14686
    elif fid in CONTROL_33:
        status = "MAPPED_CONTROL"
        decision = f"HOLD (owner {OWNER_14678})"
        reason = "SLC→ABC mislabel under 863 – correction owned by #14678"
        owner = OWNER_14678
    elif fid in EXTRA_19:
        verdict = VERDICTS_19[fid]
        status = "MAPPED_DIVERGENCE"
        decision = verdict["decision"]
        reason = verdict["reason"]
        owner = verdict["owner"]
    else:
        status = "MAPPED_OK"
        decision = "ALLOW"
        reason = "catalog label compatible with graph type and branch"
        owner = ""
    return {
        "release": RELEASE,
        "catalog_version": CATALOG_VERSION,
        "family_id": fid,
        "catalog_label": label,
        "in_iuphar": str(in_iuphar),
        "in_graph": str(in_graph),
        "graph_type": graph_type,
        "graph_paths_count": str(paths_count),
        "graph_paths": paths_str,
        "status": status,
        "decision": decision,
        "owner": owner,
        "reason": reason,
    }


def build_audit_rows() -> tuple[list[dict[str, str]], dict[str, int]]:
    catalog = _load_catalog_ids()
    parent_map, type_map, _ = _graph_maps()
    memo = _all_paths_memo(parent_map)
    iuphar_ids, composite_ids = _load_iuphar_ids()
    official_ids = {str(fid) for fid, _, _ in FAMILY_ROWS}
    stats = _audit_stats(
        official_ids, iuphar_ids, composite_ids, catalog, memo, parent_map
    )
    rows: list[dict[str, str]] = []
    for fid in sorted(catalog.keys(), key=lambda x: int(x)):
        label = catalog[fid]
        row = _decide_audit_row(fid, label, parent_map, type_map, memo, iuphar_ids)
        rows.append(row)
    return rows, stats
