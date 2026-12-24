"""Pin #15230 inputs and fail closed when authenticated physical tables are absent."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence/15230"
PINNED_MAIN = "440de61a72f66ec0a67e5fe035787ffd8e2a4a5e"
PINNED_REGISTERS = "8a23862b363c5ef432694c0f37567775cdc4c0ac"

TRACKED_PINS: dict[str, str] = {
    "reports/evidence/15101/passport.json": (
        "3534d7150a9d2973d0641bf30109f40c8f090e44092dc24f5eb0679f37cc27ed"
    ),
    "reports/evidence/15101/regression.csv": (
        "48b981b4f9c282adce72a9bc0cc76023733d89ba9b0e5713c1ace190aa0e4363"
    ),
    (
        "reports/evidence/15153/control-criterion-v1/"
        "control-incompatible-or-unadmitted-27.csv"
    ): "1be9021e670a2ff53e37258d07d21783101a23c9f71569323998050bae7f79cb",
    (
        "reports/evidence/15153/control-criterion-v1/"
        "full-incompatible-or-unadmitted-383.csv"
    ): "12bb6d5b0f3aa4131781e33ff681e01d5654ce6fa455d1cf1a49c152781b7d6f",
    "reports/evidence/15153/control-criterion-v1/acceptance-proposal-manifest.json": (
        "d3b680a1eadc35d10de33f0ee0492ddfe51dd3082b7e6fb521c4a275af8f9c54"
    ),
    "reports/evidence/15153/control-criterion-v1/manifest.json": (
        "b954f65185b424f5bfb6939a10a2f39cf5a2439e2ec9121e675b3dc7dc0a6038"
    ),
    "reports/evidence/15153/control-criterion-v1/parent-compatibility-manifest.json": (
        "e957e93c3254e1bf57accc78a70109b5832fb52654f9e59a3ffd8e44c6df98ed"
    ),
    "reports/evidence/15153/control-criterion-v1/publication-manifest.json": (
        "2cdd7494a580f12278c3b58156a9cfc6a2275b1fa8a66d049da38ad6eb47ae2e"
    ),
    "reports/evidence/15154/physical-workflow-1-provenance.json": (
        "dc2158c267fad1dc41acf70157ba7cb7aa06cee059d361b070bf9d647d526364"
    ),
    "reports/evidence/15153/rf004-baseline-audit.csv": (
        "646432437a9e541150c4341882ae40446a6ca7269db0da0e141398442e9b30a1"
    ),
    "reports/evidence/15154/cohort-140.csv": (
        "aced6ab9c896bd1ea0231460aee19dfb2739c49c45dd479ed2383b71e8cc3abe"
    ),
    "reports/evidence/15158/qualification-ledger.jsonl": (
        "4e0d078c22b788729ac0e26869fdd959438a37a39f447d8d1863898d07c9fe26"
    ),
    "reports/evidence/15158/identity-forms.jsonl": (
        "f3d667129555120f7070ed4aabc794d2905db2d9d124b5f0f0d62f4d66beb563"
    ),
    "configs/reference/iuphar/candidate-v4/cascade-v1.jsonl": (
        "e59c34801986cfad0a7fd7d09da7a23293e2a8deae5b55b63c55aec3b600aff9"
    ),
    "configs/reference/iuphar/candidate-v4/chembl-protein-class-v1.json": (
        "c279643582b20fc71fce1acc4ac098695b797bb5c3fc332c867317f50e7906de"
    ),
    "configs/reference/iuphar/candidate-v4/owner-decisions-v1.jsonl": (
        "f2ac082aecc470344e11dec4d7bc8966b8b998ef2fbadf73ad02a362f7aeb76e"
    ),
    "configs/reference/iuphar/candidate-v4/admission-v1.json": (
        "fe38e3e6e3d69d4f3d8596e19ca791170fe1a42defd609e48c945a1c81c97a9a"
    ),
    "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json": (
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
    ),
    "configs/reference/iuphar/operational-admission.json": (
        "9a174d707a658f29c61aeca72ab526b7dbc50104b4f158486c27759105306014"
    ),
    "src/iuphar_target_class/cascade_fallback.py": (
        "da84abc498d6d85ff30ef39e358ca3ebb5a79f28a3200d642b3511736c84534b"
    ),
    "src/iuphar_target_class/cascade_catalog.py": (
        "c673d500007b09a84afa00d5339f190b338879222fe5541334cf3a67f0b9d367"
    ),
    "src/iuphar_target_class/candidate_protein_class.py": (
        "d76546a346b34c6e247a49429ce59a77781c042fe2ef8867a6c68bbc3b85d4a6"
    ),
    "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade.py": (
        "795372f6f0c64723077da17a98e3b9037515972ad3bf9ba0e936714a26fb5d96"
    ),
    "src/bioetl/domain/normalization/target_cascade_contract.py": (
        "a6512d70e84f22e8f6f862c0cf5907126afb66afc5f439123f43c6e5fd531d27"
    ),
}

PHYSICAL_TABLES: tuple[dict[str, object], ...] = (
    {
        "name": "15101_target_silver",
        "repo_path": (
            "data/campaigns/target-classification-15101/output/"
            "silver/chembl/target"
        ),
        "delta_id": "459c236d-0274-4fc3-9287-a092625ae9be",
        "version": 0,
        "rows": 10714,
        "sorted_ids_sha256_lf": (
            "900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4"
        ),
        "parquet_sha256": (
            "cd609fdaaaeb5bc40c4d3c651c17061991b277691d088dc62e483836f02cdebe"
        ),
        "surface": "historical_15101",
    },
    {
        "name": "15101_target_gold",
        "repo_path": (
            "data/campaigns/target-classification-15101/output/"
            "gold/chembl/target"
        ),
        "delta_id": "c7398de6-1602-4a86-a1df-894efa019ce7",
        "version": 0,
        "rows": 9142,
        "sorted_ids_sha256_lf": (
            "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
        ),
        "parquet_sha256": (
            "c95a830f2a6dce8362167181ff047637167901cece189014b1a8fdf6b08bb4ec"
        ),
        "surface": "historical_15101",
    },
    {
        "name": "15101_composite_silver_classification_projection",
        "repo_path": (
            "data/campaigns/target-classification-15101/output/"
            "silver/composite/target_classification"
        ),
        "delta_id": "8e3edebf-c5c6-4ff8-a41e-4841002051ea",
        "version": 0,
        "rows": 10714,
        "surface": "historical_15101",
    },
    {
        "name": "15101_composite_gold_classification_projection",
        "repo_path": (
            "data/campaigns/target-classification-15101/output/"
            "gold/composite/target_classification"
        ),
        "delta_id": "2743ffb3-0d59-4721-af06-5fa0983b787d",
        "version": 0,
        "rows": 9142,
        "surface": "historical_15101",
    },
    {
        "name": "control_target_silver",
        "repo_path": (
            "data/campaigns/chembl-target-1000-20261214T062439Z-verified/"
            "output/silver/chembl/target"
        ),
        "delta_id": "eff1f50c-8415-4e63-a44a-13f23697d590",
        "version": 0,
        "rows": 1000,
        "sorted_ids_sha256_lf": (
            "d52a275a088e28cfbaca191c71d0fdb2f366c8a8f60a5d775d980cec152bc42d"
        ),
        "parquet_sha256": (
            "29c8fb950b45e9f89147598bc542a75a2504d0b2cdfc3bef69206097291660f9"
        ),
        "surface": "historical_control",
    },
    {
        "name": "control_target_gold",
        "repo_path": (
            "data/campaigns/chembl-target-1000-20261214T062439Z-verified/"
            "output/gold/chembl/target"
        ),
        "delta_id": "1dac40ee-3f58-4740-a277-9fc34bfd13a4",
        "version": 0,
        "rows": 922,
        "sorted_ids_sha256_lf": (
            "e3edb3e5fb894fb5e415d9a1fbc7683768004bda0c585077b91ed204104f50cb"
        ),
        "parquet_sha256": (
            "5af58e711e1701343091e8012e1c78292d3a55ee9e9cd75b45fa9fad739eae00"
        ),
        "surface": "historical_control",
    },
)

CANDIDATE_15159_TABLES: tuple[dict[str, object], ...] = (
    {
        "name": "candidate_target_silver",
        "repo_path": "data/output/silver/chembl/target",
        "rows": 10714,
    },
    {
        "name": "candidate_target_gold",
        "repo_path": "data/output/gold/chembl/target",
        "rows": 9142,
    },
    {
        "name": "candidate_composite_silver",
        "repo_path": "data/output/silver/composite/target",
        "rows": 10714,
    },
    {
        "name": "candidate_composite_gold",
        "repo_path": "data/output/gold/composite/target",
        "rows": 9142,
    },
)

SOURCE_SNAPSHOTS: tuple[dict[str, object], ...] = (
    {
        "name": "source_gold_v13",
        "delta_id": "1ae0e175-045e-418f-b537-e6623be4aabb",
        "version": 13,
        "rows": 9142,
        "file": "part-00001-45cc172d-d7f9-4d1b-8164-3b7275a2f8c9-c000.snappy.parquet",
        "file_sha256": (
            "6189add1d1ac689e005fb7b894c7c717dc105dce1f77e39b0e7c41c292ccb50d"
        ),
        "passport_source": (
            "reports/audit-runs/etl-16-15037-20261221/restored-rf103/"
            "reports/local/gold13-0025-a58d6f14/a2/full/data/output"
        ),
    },
    {
        "name": "source_silver_v24",
        "delta_id": "74b18345-f598-419c-8141-e64b8d434076",
        "version": 24,
        "rows": 10714,
        "file": "part-00001-e137617f-7f63-4b64-8da0-d6486cacb99c-c000.snappy.parquet",
        "file_sha256": (
            "c68c77c9d78fb9722df1ee2bae5619f0b6695c58b96498160734354f6590c119"
        ),
        "passport_source": (
            "reports/audit-runs/etl-16-15037-20261221/restored-rf103/"
            "reports/local/gold13-0025-a58d6f14/a2/full/data/output"
        ),
    },
)

LATER_ISOLATED_15154_TABLES: tuple[dict[str, object], ...] = (
    {
        "name": "15154_isolated_target_silver",
        "delta_id": "e980a2b0-052f-45ff-8d40-dff8b593336c",
        "version": 22,
        "rows": 10714,
        "note": "authenticated equivalent, not a 15101 substitute",
    },
    {
        "name": "15154_isolated_target_gold",
        "delta_id": "1ec9441c-1567-4cce-abc5-048d9c1ea00f",
        "version": 11,
        "rows": 9142,
        "note": "authenticated equivalent, not a 15101 substitute",
    },
)

RF112_IDS = (
    "CHEMBL1641353",
    "CHEMBL1667666",
    "CHEMBL2364674",
    "CHEMBL2364679",
    "CHEMBL4295929",
    "CHEMBL4739666",
    "CHEMBL4888438",
    "CHEMBL5280",
    "CHEMBL5635",
    "CHEMBL6066827",
)
SLC_IDS = ("CHEMBL2865", "CHEMBL3313", "CHEMBL3770", "CHEMBL4271")
OVERLAP_71_SHA = "bc7eb2923e50378f5f70db5e42118d32a24f0ab6697937355cfe3022857c8821"
RF004_309_SHA = "b7fc5f5c6a6046d1fd95d0347aea6f703417a44e3493dcc739c42a940f87955d"


def lf_sha256(path: Path) -> str:
    """Return the LF-normalized SHA-256 of a tracked text file."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def raw_sha256(path: Path) -> str:
    """Return the SHA-256 of a physical binary file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ids_sha256_lf(keys: list[str]) -> str:
    """Hash a sorted unique ID list with LF separators."""
    payload = "".join(key + "\n" for key in sorted(keys)).encode()
    return hashlib.sha256(payload).hexdigest()


def dump_json(payload: Mapping[str, object]) -> str:
    """Serialize a receipt with stable key order."""
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def verify_tracked_pins(root: Path = ROOT) -> dict[str, str]:
    """Confirm every tracked pin matches the published LF digest."""
    observed: dict[str, str] = {}
    for relative, expected in TRACKED_PINS.items():
        digest = lf_sha256(root / relative)
        if digest != expected:
            raise ValueError(f"pin mismatch for {relative}: {digest}")
        observed[relative] = digest
    _assert_physical_pins_match_manifest(root)
    return observed


def _assert_physical_pins_match_manifest(root: Path) -> None:
    """Confirm helper table pins match the published 15153 source_pins."""
    manifest = json.loads(
        (
            root / "reports/evidence/15153/control-criterion-v1/manifest.json"
        ).read_text(encoding="utf-8")
    )
    pins = manifest["source_pins"]
    mapping = {
        "15101_target_silver": "15101_full_silver",
        "15101_target_gold": "15101_full_gold",
        "control_target_silver": "historical_control_silver",
        "control_target_gold": "historical_control_gold",
    }
    by_name = {str(spec["name"]): spec for spec in PHYSICAL_TABLES}
    for helper_name, manifest_name in mapping.items():
        spec = by_name[helper_name]
        pinned = pins[manifest_name]
        parquet = pinned["physical_files"][0]["sha256"]
        if (
            spec["delta_id"] != pinned["delta_id"]
            or spec["version"] != pinned["version"]
            or spec["rows"] != pinned["rows"]
            or spec["sorted_ids_sha256_lf"] != pinned["sorted_ids_sha256_lf"]
            or spec["parquet_sha256"] != parquet
        ):
            raise ValueError(f"{helper_name} diverges from 15153 source_pins")


def inspect_registers(root: Path = ROOT) -> dict[str, object]:
    """Reproduce compact 27/383, 309, 71 and RF-112 registers from tracked files."""
    criterion = root / "reports/evidence/15153/control-criterion-v1"
    rows27 = _csv_rows(criterion / "control-incompatible-or-unadmitted-27.csv")
    rows383 = _csv_rows(criterion / "full-incompatible-or-unadmitted-383.csv")
    ids27 = [row["target_id"] for row in rows27]
    ids383 = [row["target_id"] for row in rows383]
    if len(ids27) != len(set(ids27)) or len(ids27) != 27:
        raise ValueError("control register is not 27 unique IDs")
    if len(ids383) != len(set(ids383)) or len(ids383) != 383:
        raise ValueError("full register is not 383 unique IDs")
    if not set(ids27) <= set(ids383):
        raise ValueError("control 27 is not a subset of full 383")
    audit = _csv_rows(root / "reports/evidence/15153/rf004-baseline-audit.csv")
    gold = [row for row in audit if row["layer"] == "gold"]
    residual = [row for row in gold if row["route"] == "RF004_RESIDUAL"]
    residual_ids = [row["target_id"] for row in residual]
    if len(residual_ids) != 309 or ids_sha256_lf(residual_ids) != RF004_309_SHA:
        raise ValueError("RF-004 residual 309 digest mismatch")
    status = Counter(row["target_subclass_status"] for row in residual)
    if status != {"official": 305, "local": 4}:
        raise ValueError("RF-004 residual is not 305 official + 4 local")
    pair = next(row for row in residual if row["target_id"] == "CHEMBL1075094")
    if pair["relationship"] != "BROAD_TO_SPECIFIC_CANDIDATE":
        raise ValueError("CHEMBL1075094 lost the broad-to-specific candidate route")
    cohort = _csv_rows(root / "reports/evidence/15154/cohort-140.csv")
    overlap = sorted(
        row["target_id"] for row in cohort if row["route"] == "owner_15158"
    )
    if len(overlap) != 71 or ids_sha256_lf(overlap) != OVERLAP_71_SHA:
        raise ValueError("15154 x 15158 overlap is not the pinned 71 IDs")
    ledger = [
        json.loads(line)
        for line in (root / "reports/evidence/15158/qualification-ledger.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    by_id = {str(row["target_id"]): row for row in ledger}
    rf112 = []
    for target_id in RF112_IDS:
        row = by_id[target_id]
        if row["verdict"] not in {"HOLD", "REJECT"}:
            raise ValueError(f"{target_id} is not HOLD/REJECT")
        if not row["blocked_evidence"]:
            raise ValueError(f"{target_id} lost blocked_evidence")
        rf112.append(
            {
                "target_id": target_id,
                "verdict": row["verdict"],
                "reason": row["reason"],
                "blocked_evidence": row["blocked_evidence"],
            }
        )
    return {
        "control_27": {
            "count": 27,
            "ids_sha256_lf": ids_sha256_lf(ids27),
            "parent_conflicts": sum(
                row["known_label_parent_conflict"] == "True" for row in rows27
            ),
            "distinct_specific": sum(
                row["semantic_relationship"] == "DIFFERENT_SPECIFIC_LABEL_HOLD"
                for row in rows27
            ),
            "owner_overlap": sum(row["owner_979"] == "True" for row in rows27),
            "ids": sorted(ids27),
        },
        "full_383": {
            "count": 383,
            "ids_sha256_lf": ids_sha256_lf(ids383),
            "parent_conflicts": sum(
                row["known_label_parent_conflict"] == "True" for row in rows383
            ),
            "distinct_specific": sum(
                row["semantic_relationship"] == "DIFFERENT_SPECIFIC_LABEL_HOLD"
                for row in rows383
            ),
            "owner_overlap": sum(row["owner_979"] == "True" for row in rows383),
        },
        "rf004_309": {
            "count": 309,
            "ids_sha256_lf": RF004_309_SHA,
            "official": 305,
            "local": 4,
            "chembl1075094": pair["relationship"],
            "relationships": dict(Counter(row["relationship"] for row in residual)),
        },
        "overlap_71": {"count": 71, "ids_sha256_lf": OVERLAP_71_SHA, "ids": overlap},
        "rf112": rf112,
        "slc_controls": list(SLC_IDS),
        "historical_aud017": "MISSING_AUTHENTICATED_COHORT",
    }


def _delta_identity(path: Path) -> dict[str, object] | None:
    if not path.exists():
        return None
    from deltalake import DeltaTable

    table = DeltaTable(str(path))
    metadata = table.metadata()
    rows = table.to_pyarrow_table().num_rows
    parquet = sorted(path.rglob("*.parquet"))
    return {
        "delta_id": metadata.id,
        "version": table.version(),
        "rows": rows,
        "parquet_sha256": [raw_sha256(item) for item in parquet],
    }


def inspect_physical(root: Path = ROOT) -> dict[str, object]:
    """Read authenticated tables when present; otherwise record BLOCKED paths."""
    missing: list[str] = []
    observed: dict[str, object] = {}
    campaign = root / "data/campaigns/target-classification-15101/output"
    if not campaign.exists():
        missing.append("data/campaigns/target-classification-15101/output")
    control = (
        root / "data/campaigns/chembl-target-1000-20261214T062439Z-verified/output"
    )
    if not control.exists():
        missing.append(
            "data/campaigns/chembl-target-1000-20261214T062439Z-verified/output"
        )
    source = root / str(SOURCE_SNAPSHOTS[0]["passport_source"])
    if not source.exists():
        missing.append(str(SOURCE_SNAPSHOTS[0]["passport_source"]))
    for spec in PHYSICAL_TABLES:
        path = root / str(spec["repo_path"])
        identity = _delta_identity(path)
        if identity is None:
            missing.append(str(spec["repo_path"]))
            observed[str(spec["name"])] = {
                "status": "BLOCKED",
                "reason": "AUTHENTICATED_TABLE_ABSENT",
                "expected": spec,
            }
            continue
        same_id = identity["delta_id"] == spec["delta_id"]
        same_version = identity["version"] == spec["version"]
        if not same_id or not same_version:
            raise ValueError(
                f"{spec['name']} identity does not match the pinned receipt"
            )
        if identity["rows"] != spec["rows"]:
            raise ValueError(
                f"{spec['name']} row count does not match the pinned receipt"
            )
        expected_parquet = spec.get("parquet_sha256")
        if expected_parquet and expected_parquet not in identity["parquet_sha256"]:
            raise ValueError(
                f"{spec['name']} parquet hash does not match the pinned receipt"
            )
        observed[str(spec["name"])] = {
            "status": "PRESENT",
            **identity,
            "expected": spec,
        }
    candidate_missing = []
    for spec in CANDIDATE_15159_TABLES:
        path = root / str(spec["repo_path"])
        if not path.exists():
            candidate_missing.append(str(spec["repo_path"]))
            missing.append(str(spec["repo_path"]))
    publication = json.loads(
        (
            root
            / "reports/evidence/15153/control-criterion-v1/publication-manifest.json"
        ).read_text(encoding="utf-8")
    )
    retained_ledgers = publication["retained_full_ledgers"]
    retained_scripts = publication["retained_reproduction_scripts"]
    for name, ledger in retained_ledgers.items():
        retained = Path(str(ledger["retained_path"]))
        local = root / "reports/evidence/15230" / name
        if not retained.exists() and not local.exists():
            missing.append(str(ledger["retained_path"]))
    for script in retained_scripts.values():
        retained = Path(str(script["path"]))
        if not retained.exists():
            missing.append(str(script["path"]))
    manifest = json.loads(
        (
            root / "reports/evidence/15153/control-criterion-v1/manifest.json"
        ).read_text(encoding="utf-8")
    )
    retained_parquet = []
    for pin in manifest["source_pins"].values():
        for item in pin["physical_files"]:
            retained_parquet.append(item["path"])
            parquet_path = Path(item["path"])
            repo_rel = None
            marker = "data/campaigns/"
            if marker in item["path"].replace("\\", "/"):
                repo_rel = item["path"].replace("\\", "/").split(marker, 1)[1]
                repo_rel = "data/campaigns/" + repo_rel
            local = root / repo_rel if repo_rel else None
            if not parquet_path.exists() and (local is None or not local.exists()):
                missing.append(item["path"])
    for spec in LATER_ISOLATED_15154_TABLES:
        missing.append(
            f"{spec['name']}:{spec['delta_id']}:v{spec['version']}"
        )
    blocked = bool(missing)
    return {
        "status": "BLOCKED" if blocked else "PRESENT",
        "row_count_is_not_identity": True,
        "missing_artifacts": missing,
        "historical_tables": observed,
        "candidate_15159_tables_absent": candidate_missing,
        "source_snapshots": list(SOURCE_SNAPSHOTS),
        "retained_full_ledgers": retained_ledgers,
        "retained_reproduction_scripts": retained_scripts,
        "retained_parquet_paths": retained_parquet,
        "later_isolated_15154_tables": [
            {**spec, "status": "BLOCKED", "reason": "AUTHENTICATED_TABLE_UNLOCATED"}
            for spec in LATER_ISOLATED_15154_TABLES
        ],
        "later_isolated_15154_not_15101_substitute": True,
        "synthetic_replacement": False,
    }


def build_receipt(root: Path = ROOT) -> dict[str, object]:
    """Build the preparatory qualification receipt without rewriting history."""
    pins = verify_tracked_pins(root)
    registers = inspect_registers(root)
    physical = inspect_physical(root)
    return {
        "issue": 15230,
        "qualification_status": "PENDING",
        "physical_status": physical["status"],
        "production_cutover": False,
        "historical_passport_rewritten": False,
        "pinned_main": PINNED_MAIN,
        "pinned_registers_commit": PINNED_REGISTERS,
        "operational_default": {"target": "3.7.0", "composite": "1.7.0"},
        "candidate_contracts": {"target": "4.0.0", "composite": "2.0.0"},
        "rf117": {
            "exception": "RF117-LEGACY-GOLD-EXCEPTION-2026-12-23",
            "status": "BLOCKED",
            "pass": False,
        },
        "rollback_rehearsal": "OWNED_BY_15159_NOT_CLAIMED",
        "open_dependencies": ["#15155", "#15156"],
        "tracked_pins": pins,
        "registers": registers,
        "physical": physical,
        "thresholds_before_step8": {
            "standalone_silver_closed_gaps": "PENDING_PHYSICAL",
            "required": ">=85/103",
            "composite_gold_filled": "PENDING_PHYSICAL",
            "required_composite": ">=9121/9142",
            "fallback_hold_null_do_not_count": True,
        },
    }


def write_evidence(root: Path = ROOT) -> dict[str, object]:
    """Write the preparatory receipt files under reports/evidence/15230."""
    receipt = build_receipt(root)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    payload = dump_json(receipt)
    (EVIDENCE / "qualification-receipt.json").write_text(payload, encoding="utf-8")
    return receipt


if __name__ == "__main__":
    written = write_evidence()
    print(dump_json({"physical_status": written["physical_status"]}), end="")
