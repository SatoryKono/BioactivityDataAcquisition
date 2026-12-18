"""Generate taxonomy_family_audit.csv and taxonomy_family_exposure.csv for #14686."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import sys

# ensure src on path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from iuphar_target_class.taxonomy_audit import (
    build_audit_rows,
    build_exposure_rows,
    _graph_maps,
)

OUT_AUDIT = ROOT / "reports/quality/taxonomy_family_audit.csv"
OUT_EXPOSURE = ROOT / "reports/quality/taxonomy_family_exposure.csv"
OUT_SUMMARY = ROOT / "reports/quality/taxonomy_family_audit_summary.json"

AUDIT_FIELDS = [
    "release",
    "catalog_version",
    "family_id",
    "catalog_label",
    "in_iuphar",
    "in_graph",
    "graph_type",
    "graph_paths_count",
    "graph_paths",
    "status",
    "decision",
    "owner",
    "reason",
]
EXPOSURE_FIELDS = [
    "release",
    "catalog_version",
    "family_id",
    "path_index",
    "full_path",
    "depth",
    "leaf",
]


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    audit_rows, stats = build_audit_rows()
    parent_map, _, _ = _graph_maps()
    exposure_rows = build_exposure_rows(parent_map)

    OUT_AUDIT.parent.mkdir(parents=True, exist_ok=True)
    with OUT_AUDIT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=AUDIT_FIELDS)
        w.writeheader()
        w.writerows(audit_rows)

    with OUT_EXPOSURE.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=EXPOSURE_FIELDS)
        w.writeheader()
        w.writerows(exposure_rows)

    # checksums and reproduction command
    summary = {
        "release": "2026.3.1",
        "catalog_version": "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7",
        "stats": stats,
        "counts": {
            "audit_rows": len(audit_rows),
            "exposure_rows": len(exposure_rows),
            "audit_aux_only": sum(1 for r in audit_rows if r["status"] == "AUX_ONLY"),
            "audit_mapped_control": sum(
                1 for r in audit_rows if r["status"] == "MAPPED_CONTROL"
            ),
            "audit_mapped_divergence": sum(
                1 for r in audit_rows if r["status"] == "MAPPED_DIVERGENCE"
            ),
            "audit_mapped_ok": sum(1 for r in audit_rows if r["status"] == "MAPPED_OK"),
        },
        "hashes": {
            "audit_sha256": _sha256_file(OUT_AUDIT),
            "exposure_sha256": _sha256_file(OUT_EXPOSURE),
            "gtopdb_sha256": _sha256_file(
                ROOT / "src/iuphar_target_class/gtopdb_2026_3_1.py"
            ),
            "catalog_sha256": _sha256_file(
                ROOT
                / "src/bioetl/domain/normalization/target_family_subclass_catalog.py"
            ),
            "iuphar_family_sha256": _sha256_file(
                ROOT
                / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
            ),
        },
        "reproduce": "D:/Programs/Inkscape/bin/python.exe scripts/iuphar/generate_taxonomy_audit.py",
        "alternate": "python -m scripts.iuphar.generate_taxonomy_audit",
        "notes": [
            "870 official nodes, 856 iuphar keys (849 numeric+7 composite), intersection 842 verified",
            "626 catalog keys, 622 mapped (696 paths), 4 AUX_ONLY (971,1032,1058,1084) not in graph",
            "969 total (node,path) pairs, 96 multipath nodes (93 with 2 paths, 3 with 3), distribution {1:774,2:93,3:3}",
            "11 diamond nodes each with 2 parents enumerated",
            "19 extra divergences have addressable verdicts (1 grouping 145 HOLD, 10 transferase 139-144,148-150,863 BLOCK, 8 outside 592/750/797/874/1037/1050/1053/1082)",
            "33 control SLC->ABC families owned by #14678 marked HOLD (owner #14678)",
        ],
        "decisions_52": {
            "control_33_owner": "#14678",
            "extra_19_owner": "#14686",
            "aux_only_4": sorted(["971", "1032", "1058", "1084"]),
        },
        "paths_592": {
            "592_paths": ["690->698->683->592", "688->862->699->683->592"],
            "688_862_953": "688->862->953",
            "864_954_953": "864->954->953",
        },
    }
    OUT_SUMMARY.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"audit rows {len(audit_rows)} -> {OUT_AUDIT}")
    print(f"exposure rows {len(exposure_rows)} -> {OUT_EXPOSURE}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
