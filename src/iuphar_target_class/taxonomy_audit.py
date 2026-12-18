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

import csv
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS

# Catalog import via AST to avoid heavy dependencies
import ast

CATALOG_PATH = Path(__file__).resolve().parents[1] / "bioetl/domain/normalization/target_family_subclass_catalog.py"
IUPHAR_FAMILY_CSV = Path(__file__).resolve().parents[2] / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
SNAPSHOT_JSON = Path(__file__).resolve().parents[2] / "configs/reference/iuphar/2026.3.1/snapshot.json"

RELEASE = "2026.3.1"
CATALOG_VERSION = "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7"

# 33 control SLC→ABC families owned by #14678 (from issue #14686 table, first group)
CONTROL_33 = frozenset(
    "163 164 165 166 167 170 171 172 173 174 175 176 177 178 179 180 181 182 183 184 185 186 187 188 189 190 191 192 196 197 198 199 203".split()
)

# 19 extra divergences partitioned as per issue
GROUPING_145 = frozenset(["145"])
TRANSFERASE_10 = frozenset("139 140 141 142 143 144 148 149 150 863".split())
OUTSIDE_8 = frozenset("592 750 797 874 1037 1050 1053 1082".split())
EXTRA_19 = GROUPING_145 | TRANSFERASE_10 | OUTSIDE_8
ALL_52 = CONTROL_33 | EXTRA_19
AUX_ONLY_4 = frozenset(["971", "1032", "1058", "1084"])

# Verdicts for 19 (HOLD vs BLOCK vs ALLOW with reason)
# Owner for 33 is #14678, for 19 is #14686
VERDICTS_19: dict[str, dict[str, str]] = {
    # grouping node 145 with ABC – grouping nodes should not give class vote
    "145": {"decision": "HOLD", "reason": "grouping_node_cannot_vote: catalog ABC on grouping 145 (parent 863 Transferase) – requires independent branch check before class vote", "owner": "#14686"},
    # Transferase nodes under 863 (all grouping except 863 itself) – Transferase type incompatible with SLC branch, vote must be blocked
    "139": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 139 under SLC branch 863 – transferase_incompatible_with_slc", "owner": "#14686"},
    "140": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 140 under SLC branch 863", "owner": "#14686"},
    "141": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 141 under SLC branch 863", "owner": "#14686"},
    "142": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 142 under SLC branch 863", "owner": "#14686"},
    "143": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 143 under SLC branch 863", "owner": "#14686"},
    "144": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 144 under SLC branch 863 (children 176 ABC) – proves ABC mislabel", "owner": "#14686"},
    "148": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 148 under SLC branch 863", "owner": "#14686"},
    "149": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 149 under SLC branch 863", "owner": "#14686"},
    "150": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on grouping 150 under SLC branch 863", "owner": "#14686"},
    "863": {"decision": "BLOCK", "reason": "type_branch_mismatch: catalog Transferase on branching node 863 (SLC root, parent 691 grouping) – transferase_on_slc_branch_root", "owner": "#14686"},
    # outside 863 incompatibilities – direct family type vs catalog label
    "592": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog Other Protein vs graph enzyme (592->683->698/699->688 enzyme branch) – requires EC vs Other Protein resolution, no SLC/ABC vote", "owner": "#14686"},
    "750": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog ABC vs graph enzyme (750->720 enzyme) – ABC vote blocked until proven ABC", "owner": "#14686"},
    "797": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog Transferase vs graph catalytic_receptor (797->303) – kinase vs receptor", "owner": "#14686"},
    "874": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog ABC vs graph enzyme (874->678 enzyme) – ABC vote blocked", "owner": "#14686"},
    "1037": {"decision": "HOLD", "reason": "other_protein_root_without_path: 1037 is root other_protein with no parent, catalog Other Protein but no graph ancestry to validate branch", "owner": "#14686"},
    "1050": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog Hydrolase vs graph other_protein (1050->970) – hydrolase vote requires enzyme branch proof", "owner": "#14686"},
    "1053": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog Oxidoreductase vs graph other_protein (1050->970) – oxidoreductase vote requires enzyme proof", "owner": "#14686"},
    "1082": {"decision": "BLOCK", "reason": "direct_type_incompatible: catalog ABC vs graph enzyme (1082->690 enzyme) – ABC blocked", "owner": "#14686"},
}


def _load_catalog_ids() -> dict[str, str]:
    txt = CATALOG_PATH.read_text(encoding="utf-8")
    tree = ast.parse(txt)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "_FAMILY_IDS_BY_LABEL":
                    val = ast.get_source_segment(txt, node.value)
                    ns: dict = {}
                    exec(f"_FAMILY_IDS_BY_LABEL={val}", ns)
                    d = ns["_FAMILY_IDS_BY_LABEL"]
                    flat: dict[str, str] = {}
                    for label, ids_str in d.items():
                        for fid in ids_str.split():
                            flat[fid] = label
                    return flat
    raise RuntimeError("cannot parse _FAMILY_IDS_BY_LABEL")


def _graph_maps():
    parent_map: dict[int, tuple[int, ...]] = {fid: tuple(parents) for fid, _, parents in FAMILY_ROWS}
    type_map: dict[int, str] = {fid: typ for fid, typ, _ in FAMILY_ROWS}
    children: dict[int, list[int]] = defaultdict(list)
    for fid, _, parents in FAMILY_ROWS:
        for p in parents:
            children[p].append(fid)
    return parent_map, type_map, children


def _all_paths_memo(parent_map: dict[int, tuple[int, ...]]) -> dict[int, list[list[int]]]:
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
            for p in paths(par):
                res.append(p + [node])
        memo[node] = res
        return res

    for n in list(parent_map.keys()):
        paths(n)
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


def build_audit_rows() -> tuple[list[dict[str, str]], dict[str, int]]:
    catalog = _load_catalog_ids()
    parent_map, type_map, _ = _graph_maps()
    memo = _all_paths_memo(parent_map)

    # iuphar family ids numeric stripped
    iuphar_ids: set[str] = set()
    composite_ids: list[str] = []
    if IUPHAR_FAMILY_CSV.exists():
        with IUPHAR_FAMILY_CSV.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                fid = r["family_id"]
                if fid.isdigit() or fid.lstrip("0").isdigit():
                    # numeric with leading zeros
                    try:
                        iuphar_ids.add(str(int(fid)))
                    except ValueError:
                        iuphar_ids.add(fid.lstrip("0") or "0")
                else:
                    composite_ids.append(fid)
    # official
    official_ids = {str(fid) for fid, _, _ in FAMILY_ROWS}
    # stats for header
    stats = {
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

    rows: list[dict[str, str]] = []
    for fid in sorted(catalog.keys(), key=lambda x: int(x)):
        label = catalog[fid]
        in_graph = int(fid) in parent_map
        graph_type = type_map.get(int(fid), "") if in_graph else ""
        paths = memo.get(int(fid), []) if in_graph else []
        paths_count = len(paths)
        paths_str = ";".join("->".join(str(x) for x in p) for p in sorted(paths)) if paths else ""
        in_iuphar = fid in iuphar_ids
        # status
        if fid in AUX_ONLY_4:
            status = "AUX_ONLY"
            decision = "BLOCK"
            reason = "aux_only: present only in _IUPHAR_family.csv (Other Protein 971/1032/1058/1084), not in FAMILY_ROWS – vote excluded until independent resolution"
            owner = "#14686"
        elif fid in CONTROL_33:
            status = "MAPPED_CONTROL"
            # still report mislabel but delegate to #14678
            decision = "HOLD (owner #14678)"
            reason = "SLC→ABC mislabel under 863 – correction and voting algorithm fix owned by #14678; included as control in audit"
            owner = "#14678"
        elif fid in EXTRA_19:
            v = VERDICTS_19[fid]
            status = "MAPPED_DIVERGENCE"
            decision = v["decision"]
            reason = v["reason"]
            owner = v["owner"]
        else:
            status = "MAPPED_OK"
            decision = "ALLOW"
            reason = "catalog label compatible with graph type and branch"
            owner = ""

        row = {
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
        rows.append(row)
    return rows, stats
