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
PINNED_MAIN = "610bd38fdbdfaad26616c744f0400fd925e35b8e"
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
    "configs/reference/iuphar/candidate-v4/chembl-protein-class-l1-l5-v1.json": (
        "1dc4f95f5e6fa97494e2c0258279b26614ff710e14ee098cbea3d2bb08e00a1c"
    ),
    "reports/evidence/15155/step7-1694.csv": (
        "e27f6db6fc0febc22c91780afa701a5356682f4d4a44e3ea4cb6f88742346bd1"
    ),
    "reports/evidence/15155/step7-1694-post-15158.csv": (
        "d733bcaadaa5a11421ab08f73152c22f9a28c05db4e9b8f753118c7f6e43e22f"
    ),
    "reports/evidence/15156/gold-remaining-21.csv": (
        "2fa568a4bd4cbda878ce9844e97fd52b6520e16bf3db6209f0412fdea3cac0bc"
    ),
    "reports/evidence/15156/silver-only-1572.csv": (
        "b6ab27956da2f670e299e63124c17ac4c4e7f835aff1c7526e926404f30b5a12"
    ),
    "reports/evidence/15156/rf005-gold-43-disposition.csv": (
        "a44663ca50aeae7dc259de9cee7f6aecf613434b430cc7b4b0426d8320c0af78"
    ),
    "reports/evidence/15156/rf005-silver-1572-disposition.csv": (
        "ab114623836f8a835a44bddff708de145082904545e1d88455361b121eb94054"
    ),
    (
        "reports/evidence/15156/replacement-criterion-v1/"
        "silver-only-scalar-missing-431.csv"
    ): "390a247617be8fb04881645efe9b972074f06a4368af80a803974cc52b985432",
    (
        "reports/evidence/15156/replacement-criterion-v1/"
        "silver-only-missing-both-401.csv"
    ): "92ffe590d05bf3ff1082e90b6c8ecb860fdf47ab57ac1505ca2a00f9ac93a06c",
    (
        "reports/evidence/15156/replacement-criterion-v1/silver-only-no-component-2.csv"
    ): "6046b0d0740546656c67f4dac292a6c46004bd107d1e4cf78f48083b2c557cff",
    "reports/evidence/15156/replacement-criterion-v1/proposal-manifest.json": (
        "c657d5d3878d4496236aa57cee28058c17e86add906a506ecdd83ce189b2eac7"
    ),
    "reports/evidence/14343/admission-and-archived-xlsx.json": (
        "f8a0768f2d56725d4c1ab2633886042701ca75f28181a76d49ebeff7310979a8"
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
        "647637ca6870569fe12443a46f52a0b3aaee27eff599dd752b258f96f616d2b7"
    ),
    "src/iuphar_target_class/cascade_catalog.py": (
        "c673d500007b09a84afa00d5339f190b338879222fe5541334cf3a67f0b9d367"
    ),
    "src/iuphar_target_class/candidate_protein_class.py": (
        "666e25dd35ba2b733374eb186756fad107964a5aef7cda662b158af5a7b2b5b2"
    ),
    "src/iuphar_target_class/rf005_admitted_rules.py": (
        "7e07e3a1b897747c6c08d2bec7fca7ca3e1dd262f1f75495fb14cf5b726083dd"
    ),
    "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade.py": (
        "e5ff0017ddf07fea6430df579b677c45b820d6fdd4089f0dfb1d82462f85f9af"
    ),
    "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade_step8.py": (
        "1a521f429730904d8aa3c0d69f107316130e79e0212d70cf4623fe646cbc7390"
    ),
    "src/bioetl/domain/normalization/target_cascade_contract.py": (
        "60564b69a4fed40d15c8c3a559a72468ccc5f7ea9091a278b9b9d4890de6276c"
    ),
}

PHYSICAL_TABLES: tuple[dict[str, object], ...] = (
    {
        "name": "15101_target_silver",
        "repo_path": (
            "data/campaigns/target-classification-15101/output/silver/chembl/target"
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
            "data/campaigns/target-classification-15101/output/gold/chembl/target"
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
        (root / "reports/evidence/15153/control-criterion-v1/manifest.json").read_text(
            encoding="utf-8"
        )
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
        "step7_1694": _inspect_step7_1694(root),
        "rf005_gold_43": _inspect_gold_43(root),
        "rf005_silver_1572": _inspect_silver_1572(root),
        "physical_gate": "NOT_RUN_TABLES_ABSENT",
    }


def _inspect_step7_1694(root: Path) -> dict[str, object]:
    historical = _csv_rows(root / "reports/evidence/15155/step7-1694.csv")
    joined = _csv_rows(root / "reports/evidence/15155/step7-1694-post-15158.csv")
    ids = [row["target_id"] for row in historical]
    joined_ids = [row["target_id"] for row in joined]
    if len(ids) != 1694 or len(set(ids)) != 1694:
        raise ValueError("step-7 historical register is not 1694 unique IDs")
    if set(ids) != set(joined_ids):
        raise ValueError("post-15158 step-7 join lost historical IDs")
    status = Counter(row["post_15158_status"] for row in joined)
    expected = {
        "REMAINS_FOR_CASCADE": 1594,
        "OWNER_APPLY": 95,
        "MAPPED_CANDIDATE": 3,
        "OWNER_REJECT": 2,
    }
    if status != expected:
        raise ValueError("post-15158 step-7 status counts drifted")
    overlap = sum(row["owner_overlap"] == "True" for row in joined)
    if overlap != 97:
        raise ValueError("step-7 owner overlap is not 97")
    return {
        "count": 1694,
        "ids_sha256_lf": ids_sha256_lf(ids),
        "owner_overlap": 97,
        "post_15158_status": dict(status),
        "physical_replay": "BLOCKED",
        "mode_share_reduction": "PENDING_PHYSICAL",
    }


def _inspect_gold_43(root: Path) -> dict[str, object]:
    rows = _csv_rows(root / "reports/evidence/15156/rf005-gold-43-disposition.csv")
    ids = [row["target_id"] for row in rows]
    if len(ids) != 43 or len(set(ids)) != 43:
        raise ValueError("RF-005 Gold disposition is not 43 unique IDs")
    status = Counter(row["disposition"] for row in rows)
    expected = {
        "RETAIN_15101_ASSIGNMENT": 22,
        "VARIANT_B_FALLBACK": 20,
        "MAPPED_CANDIDATE_COMPOSITE": 1,
    }
    if status != expected:
        raise ValueError("RF-005 Gold 43 disposition counts drifted")
    by_id = {row["target_id"]: row["disposition"] for row in rows}
    if by_id.get("CHEMBL2669") != "MAPPED_CANDIDATE_COMPOSITE":
        raise ValueError("CHEMBL2669 lost the Composite mapped candidate")
    if by_id.get("CHEMBL6067278") != "VARIANT_B_FALLBACK":
        raise ValueError("CHEMBL6067278 lost Variant B fallback")
    return {
        "count": 43,
        "ids_sha256_lf": ids_sha256_lf(ids),
        "disposition": dict(status),
        "physical_replay": "BLOCKED",
    }


def _inspect_silver_1572(root: Path) -> dict[str, object]:
    rows = _csv_rows(root / "reports/evidence/15156/rf005-silver-1572-disposition.csv")
    ids = [row["target_id"] for row in rows]
    if len(ids) != 1572 or len(set(ids)) != 1572:
        raise ValueError("RF-005 Silver-only disposition is not 1572 unique IDs")
    status = Counter(row["disposition"] for row in rows)
    expected = {
        "PRESERVE_WORKING_SUBCLASS": 1141,
        "VARIANT_B_FALLBACK": 269,
        "MAPPED_CANDIDATE": 148,
        "KNOWN_PARENT_NULL_SUBCLASS": 11,
        "INCOMPLETE_IDENTITY_KEY": 3,
    }
    if status != expected:
        raise ValueError("RF-005 Silver-only disposition counts drifted")
    by_id = {row["target_id"]: row["disposition"] for row in rows}
    for target_id in ("CHEMBL5500294", "CHEMBL5500295", "CHEMBL3390824"):
        if by_id.get(target_id) != "INCOMPLETE_IDENTITY_KEY":
            raise ValueError(f"{target_id} lost INCOMPLETE_IDENTITY_KEY")
    if by_id.get("CHEMBL2065") != "PRESERVE_WORKING_SUBCLASS":
        raise ValueError("CHEMBL2065 lost PRESERVE_WORKING_SUBCLASS on full Silver")
    criterion = root / "reports/evidence/15156/replacement-criterion-v1"
    missing_431 = [
        row["target_id"]
        for row in _csv_rows(criterion / "silver-only-scalar-missing-431.csv")
    ]
    missing_401 = [
        row["target_id"]
        for row in _csv_rows(criterion / "silver-only-missing-both-401.csv")
    ]
    no_component = [
        row["target_id"]
        for row in _csv_rows(criterion / "silver-only-no-component-2.csv")
    ]
    if len(missing_431) != 431 or len(set(missing_431)) != 431:
        raise ValueError("Silver-only scalar-missing register is not 431 unique IDs")
    if len(missing_401) != 401 or len(set(missing_401)) != 401:
        raise ValueError("Silver-only missing-both register is not 401 unique IDs")
    if len(no_component) != 2 or len(set(no_component)) != 2:
        raise ValueError("Silver-only NO_COMPONENT register is not 2 unique IDs")
    idset = set(ids)
    if not set(missing_401) <= set(missing_431) <= idset:
        raise ValueError("Silver-only 401 is not nested in 431 inside 1572")
    if not set(no_component) <= set(missing_401):
        raise ValueError("NO_COMPONENT IDs are not a subset of missing-both 401")
    return {
        "count": 1572,
        "ids_sha256_lf": ids_sha256_lf(ids),
        "disposition": dict(status),
        "scalar_missing_431": {
            "count": 431,
            "ids_sha256_lf": ids_sha256_lf(missing_431),
        },
        "missing_both_401": {
            "count": 401,
            "ids_sha256_lf": ids_sha256_lf(missing_401),
        },
        "no_component_2": sorted(no_component),
        "chembl2065_full_silver_disposition": "PRESERVE_WORKING_SUBCLASS",
        "physical_replay": "BLOCKED",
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
        expected_parquet = spec.get("parquet_sha256")
        parquet_ok = (
            not expected_parquet or expected_parquet in identity["parquet_sha256"]
        )
        if not same_id or not same_version or identity["rows"] != spec["rows"] or not parquet_ok:
            missing.append(str(spec["repo_path"]))
            observed[str(spec["name"])] = {
                "status": "BLOCKED",
                "reason": "IDENTITY_MISMATCH_NOT_HISTORICAL_PIN",
                "expected": spec,
                "observed": identity,
            }
            continue
        observed[str(spec["name"])] = {
            "status": "PRESENT",
            **identity,
            "expected": spec,
        }
    candidate_missing = []
    candidate_campaign = (
        root / "data/campaigns/target-classification-15101/output"
    )
    candidate_paths = {
        "candidate_target_silver": candidate_campaign / "silver/chembl/target",
        "candidate_target_gold": candidate_campaign / "gold/chembl/target",
        "candidate_composite_silver": candidate_campaign / "silver/composite/target",
        "candidate_composite_gold": candidate_campaign / "gold/composite/target",
    }
    for spec in CANDIDATE_15159_TABLES:
        path = candidate_paths[str(spec["name"])]
        if not path.exists():
            candidate_missing.append(str(path.relative_to(root)).replace("\\", "/"))
            missing.append(str(path.relative_to(root)).replace("\\", "/"))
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
        (root / "reports/evidence/15153/control-criterion-v1/manifest.json").read_text(
            encoding="utf-8"
        )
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
        missing.append(f"{spec['name']}:{spec['delta_id']}:v{spec['version']}")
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
        "classification_projections_are_not_full_composite": True,
        "native_composite_control_tables": {
            "status": "BLOCKED",
            "reason": "NATIVE_COMPOSITE_CONTROL_UUID_UNBOUND",
            "required_scope": "1000/922/1000/1000",
            "rf005b_1000_1000_is_not_approved_rollback": True,
        },
        "synthetic_replacement": False,
    }


def build_receipt(root: Path = ROOT) -> dict[str, object]:
    """Build the qualification receipt without rewriting history."""
    from tests.unit.iuphar_target_class._physical_qualification_15230_readback import (
        run_physical_qualification,
    )

    pins = verify_tracked_pins(root)
    registers = inspect_registers(root)
    physical = inspect_physical(root)
    qualification = run_physical_qualification(root, write_artifacts=True)
    candidate_present = qualification.get("physical_gate") == "CANDIDATE_TABLES_READ"
    if candidate_present:
        registers = {
            **registers,
            "physical_gate": "CANDIDATE_TABLES_READ",
            "step7_1694": {
                **registers["step7_1694"],  # type: ignore[dict-item]
                "physical_replay": "READBACK_ONLY",
                "mode_share_reduction": qualification["registers_physical"][  # type: ignore[index]
                    "step7_1694"
                ],
            },
            "rf005_gold_43": {
                **registers["rf005_gold_43"],  # type: ignore[dict-item]
                "physical_replay": qualification["registers_physical"]["rf005_gold_43"],  # type: ignore[index]
            },
            "rf005_silver_1572": {
                **registers["rf005_silver_1572"],  # type: ignore[dict-item]
                "physical_replay": qualification["registers_physical"][  # type: ignore[index]
                    "rf005_silver_1572"
                ],
            },
        }
    remaining = (
        list(qualification.get("remaining_acceptance", []))
        if candidate_present
        else [
            "PINNED_PHYSICAL_SURFACES_AND_BATCH_REPLAY",
            "THRESHOLDS_BEFORE_STEP8_85_103_AND_9121_9142",
            "PHYSICAL_27_383_309_SLC_GLOBAL_RF004",
            "PHYSICAL_71_AND_RF112_IUPHAR_DECISION_STATUS",
            "REPLAY_370_RF117_BLOCKED_NOT_PASS",
            "PHYSICAL_STEP7_1694_MODE_SHARE_AND_INVARIANCE",
            "PHYSICAL_GOLD_43_AND_SILVER_1572_431_401",
            "FOUR_METRICS_SPECIFIC_GENERIC_EMPTY_UNRESOLVED",
            "IUPHAR_V37_RF112_HOLD_REJECT_SCIENTIFIC_15159",
            "QUALIFICATION_RECEIPT_PENDING_UNTIL_ACCEPTANCE",
        ]
    )
    if "QUALIFICATION_RECEIPT_PENDING_UNTIL_ACCEPTANCE" not in remaining:
        remaining.append("QUALIFICATION_RECEIPT_PENDING_UNTIL_ACCEPTANCE")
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
        "implementation_merged": {
            "#15155": "09961517a10e3da9341ca65d8ff6c7860faa720e",
            "#15156": "c6297c9c1245db67ad52a254610103681b6c76c7",
        },
        "transferred_physical_remainders": ["#15155", "#15156"],
        "open_dependencies": ["#15159"],
        "adr068_candidate_step8": "VARIANT_B_ACCOUNTING_FALLBACK",
        "final_candidate_run": (
            "PHYSICAL_READBACK_COMPLETE_ACCEPTANCE_OPEN"
            if candidate_present
            else "BLOCKED_PHYSICAL_INPUTS_ABSENT"
        ),
        "tracked_pins": pins,
        "registers": registers,
        "physical": physical,
        "candidate_qualification": {
            key: value
            for key, value in qualification.items()
            if key != "candidate" or True
        },
        "thresholds_before_step8": qualification.get(
            "thresholds_before_step8",
            {
                "standalone_silver_closed_gaps": "PENDING_PHYSICAL",
                "required": ">=85/103",
                "composite_gold_filled": "PENDING_PHYSICAL",
                "required_composite": ">=9121/9142",
                "fallback_hold_null_do_not_count": True,
                "variant_b_fallback_is_not_specific": True,
            },
        ),
        "four_metrics": qualification.get(
            "four_metrics",
            {
                "status": "PENDING_PHYSICAL",
                "slices": ["1000", "922", "10714", "9142"],
                "groups": ["specific", "generic", "empty", "unresolved"],
            },
        ),
        "remaining_acceptance": remaining,
    }


def write_evidence(root: Path = ROOT) -> dict[str, object]:
    """Write the qualification receipt files under reports/evidence/15230."""
    receipt = build_receipt(root)
    evidence = root / "reports/evidence/15230"
    evidence.mkdir(parents=True, exist_ok=True)
    payload = dump_json(receipt)
    (evidence / "qualification-receipt.json").write_text(payload, encoding="utf-8")
    lines = []
    for path in sorted(evidence.iterdir()):
        if path.name == "SHA256SUMS" or not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.name}")
    (evidence / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return receipt


if __name__ == "__main__":
    written = write_evidence()
    print(dump_json({"physical_status": written["physical_status"]}), end="")
