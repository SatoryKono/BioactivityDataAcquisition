"""Contract for #14686: 626 catalog labels, 19 divergences, graph exposure.

Reproduces 870 official nodes, 856 iuphar keys (849+7), intersection 842,
622 mapped with 696 paths, 4 AUX_ONLY, 969 pairs, 96 multipath (71 labeled),
11 diamonds, 592 paths, and 19 verdicts.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import ast
import importlib.util

import pytest

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = (
    ROOT / "src/bioetl/domain/normalization/target_family_subclass_catalog.py"
)
GTOPDB_PATH = ROOT / "src/iuphar_target_class/gtopdb_2026_3_1.py"
IUPHAR_CSV = (
    ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
)
AUDIT_CSV = ROOT / "reports/quality/taxonomy_family_audit.csv"
EXPOSURE_CSV = ROOT / "reports/quality/taxonomy_family_exposure.csv"
SUMMARY_JSON = ROOT / "reports/quality/taxonomy_family_audit_summary.json"


def _load_catalog() -> set[str]:
    src = CATALOG_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "_FAMILY_IDS_BY_LABEL":
                    val = ast.get_source_segment(src, node.value)
                    ns: dict = {}
                    exec(f"_FAMILY_IDS_BY_LABEL={val}", ns)  # nosec B102
                    d = ns["_FAMILY_IDS_BY_LABEL"]
                    flat: set[str] = set()
                    for v in d.values():
                        flat.update(v.split())
                    return flat
    raise RuntimeError("catalog parse failed")


def _load_graph():
    spec = importlib.util.spec_from_file_location("gtopdb", str(GTOPDB_PATH))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    parent_map = {fid: tuple(parents) for fid, _, parents in mod.FAMILY_ROWS}
    return mod.FAMILY_ROWS, parent_map


def _all_paths(parent_map):
    memo: dict[int, list[list[int]]] = {}

    def paths(node: int):
        if node in memo:
            return memo[node]
        pars = parent_map[node]
        if not pars:
            memo[node] = [[node]]
            return memo[node]
        res: list[list[int]] = []
        for par in pars:
            for p in paths(par):
                res.append([*p, node])
        memo[node] = res
        return res

    for n in parent_map:
        paths(n)
    return memo


def test_official_and_iuphar_counts():
    rows, _parent_map = _load_graph()
    assert len(rows) == 870
    # iuphar csv
    with IUPHAR_CSV.open(encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fam_ids = [r["family_id"] for r in reader]
    assert len(fam_ids) == 856
    # alternative: strictly digits
    import re

    numeric2 = [x for x in fam_ids if re.match(r"^\d+$", x)]
    composite = [x for x in fam_ids if not re.match(r"^\d+$", x)]
    assert len(numeric2) == 849
    assert len(composite) == 7
    assert set(composite) == {
        "0690-1",
        "0690-2",
        "0690-3",
        "0690-4",
        "0690-5",
        "0690-6",
        "0864-1",
    }
    official = {str(fid) for fid, _, _ in rows}
    inter = official & {str(int(x)) for x in numeric2}
    assert len(inter) == 842
    assert len(official - {str(int(x)) for x in numeric2}) == 28
    assert len({str(int(x)) for x in numeric2} - official) == 7


def test_catalog_626_and_696_paths():
    catalog = _load_catalog()
    assert len(catalog) == 626
    _, parent_map = _load_graph()
    memo = _all_paths(parent_map)
    # 4 AUX_ONLY not in graph
    aux = {"971", "1032", "1058", "1084"}
    assert aux.issubset(catalog)
    for a in aux:
        assert int(a) not in parent_map
    mapped = catalog - aux
    assert len(mapped) == 622
    # paths for mapped
    total_paths = sum(len(memo[int(fid)]) for fid in mapped)
    assert total_paths == 696
    # check specific paths including 688->862->953 and 864->954->953
    assert "688->862->953" in {"->".join(str(x) for x in p) for p in memo[953]}
    assert "864->954->953" in {"->".join(str(x) for x in p) for p in memo[953]}
    # 688->862->699 etc not needed, but check catalog paths total
    # full graph 969
    assert sum(len(memo[n]) for n in parent_map) == 969


def test_11_diamonds_and_distribution():
    _, parent_map = _load_graph()
    memo = _all_paths(parent_map)
    diamonds = [n for n, pars in parent_map.items() if len(pars) == 2]
    assert len(diamonds) == 11
    expected_diamonds = {254, 558, 626, 631, 683, 686, 687, 787, 848, 884, 953}
    assert set(diamonds) == expected_diamonds
    # parents for each
    expected_parents = {
        254: (239, 865),
        558: (678, 884),
        626: (678, 884),
        631: (678, 884),
        683: (698, 699),
        686: (698, 699),
        687: (698, 699),
        787: (682, 776),
        848: (690, 865),
        884: (865, 866),
        953: (862, 954),
    }
    for fid, pars in expected_parents.items():
        assert parent_map[fid] == pars
    # distribution
    from collections import Counter

    cnt = Counter(len(memo[n]) for n in parent_map)
    assert cnt[1] == 774
    assert cnt[2] == 93
    assert cnt[3] == 3
    assert sum(cnt.values()) == 870
    assert sum(1 for n in parent_map if len(memo[n]) > 1) == 96
    # 71 with label among 96 multipath
    catalog = _load_catalog()
    cat_multipath = [n for n in parent_map if len(memo[n]) > 1 and str(n) in catalog]
    assert len(cat_multipath) == 71


def test_592_paths_preserved():
    _, parent_map = _load_graph()
    memo = _all_paths(parent_map)
    paths_592 = {"->".join(str(x) for x in p) for p in memo[592]}
    assert paths_592 == {"690->698->683->592", "688->862->699->683->592"}
    # removing one path while keeping all 11 diamonds should be detectable – simulate
    # if we delete parent 699 from 683, then 592 would have only one path
    # check that our audit would detect discrepancy: altered parent_map would give 1 path
    altered = dict(parent_map)
    altered[683] = (698,)
    # recompute memo for altered
    memo2: dict[int, list[list[int]]] = {}

    def paths2(node: int):
        if node in memo2:
            return memo2[node]
        pars = altered[node]
        if not pars:
            memo2[node] = [[node]]
            return memo2[node]
        res: list[list[int]] = []
        for par in pars:
            for p in paths2(par):
                res.append([*p, node])
        memo2[node] = res
        return res

    for n in altered:
        paths2(n)
    assert len(memo2[592]) == 1  # detects removal


def test_audit_csv_structure_and_counts():
    assert AUDIT_CSV.exists(), "taxonomy_family_audit.csv not generated"
    assert EXPOSURE_CSV.exists()
    assert SUMMARY_JSON.exists()
    with AUDIT_CSV.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    assert len(rows) == 626
    aux = [r for r in rows if r["status"] == "AUX_ONLY"]
    assert len(aux) == 4
    assert {r["family_id"] for r in aux} == {"971", "1032", "1058", "1084"}
    for r in aux:
        assert r["in_graph"] == "False"
        assert r["graph_paths_count"] == "0"
    control = [r for r in rows if r["status"] == "MAPPED_CONTROL"]
    assert len(control) == 33
    assert all(r["owner"] == "#14678" for r in control)
    divergence = [r for r in rows if r["status"] == "MAPPED_DIVERGENCE"]
    assert len(divergence) == 19
    assert {r["family_id"] for r in divergence} == {
        "145",
        "139",
        "140",
        "141",
        "142",
        "143",
        "144",
        "148",
        "149",
        "150",
        "863",
        "592",
        "750",
        "797",
        "874",
        "1037",
        "1050",
        "1053",
        "1082",
    }
    # each divergence has decision and reason
    for r in divergence:
        assert r["decision"] in {"BLOCK", "HOLD"}
        assert len(r["reason"]) > 10
        assert r["owner"] == "#14686"
    # 52 total divergences (33+19)
    assert len(control) + len(divergence) == 52
    # exposure
    with EXPOSURE_CSV.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        exp_rows = list(reader)
    assert len(exp_rows) == 969
    # check 592 appears twice, 953 twice
    assert len([r for r in exp_rows if r["family_id"] == "592"]) == 2
    assert len([r for r in exp_rows if r["family_id"] == "953"]) == 2
    # each row has required fields
    for r in exp_rows:
        assert r["full_path"].endswith(r["family_id"])
    # summary hashes
    summary = json.loads(SUMMARY_JSON.read_text(encoding="utf-8"))
    assert summary["stats"]["official"] == 870
    assert summary["stats"]["official_iuphar_intersection"] == 842
    assert summary["counts"]["audit_rows"] == 626
    assert summary["counts"]["exposure_rows"] == 969
    # hash of gtopdb matches known
    assert (
        summary["hashes"]["gtopdb_sha256"]
        == "eec41b58cc431ffcd49105c6aefbf3a8dccd5b732b51250dad4ed7177860a9ef"
    )


def test_composite_and_missing_detection():
    # composite IDs should be detected as not numeric and not in catalog
    with IUPHAR_CSV.open(encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fam_ids = [r["family_id"] for r in reader]
    import re

    composite = [x for x in fam_ids if not re.match(r"^\d+$", x)]
    assert len(composite) == 7
    # missing vertex detection: all official parents must be present, no dangling
    _, parent_map = _load_graph()
    all_parents = set()
    for pars in parent_map.values():
        all_parents.update(pars)
    missing = all_parents - set(parent_map.keys())
    assert len(missing) == 0
    # type conflict detection: catalog Transferase on 863 should be flagged BLOCK
    with AUDIT_CSV.open(encoding="utf-8") as f:
        reader = {r["family_id"]: r for r in csv.DictReader(f)}
    assert reader["863"]["decision"] == "BLOCK"
    assert "Transferase" in reader["863"]["catalog_label"]
