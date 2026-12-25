"""Physical readback of the pinned #15159 candidate tables for #15230."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from bioetl.domain.normalization.target_cascade_contract import (
    BROAD_WORKING_LABELS,
    CASCADE_PARENTS,
    STEP8_UNCHARACTERIZED,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    LOCAL_OTHER_PROTEIN_LABELS,
)
from bioetl.infrastructure.audit.rf005_metrics import slice_metrics

ROOT = Path(__file__).resolve().parents[3]
CANDIDATE_ROOT = ROOT / "data/campaigns/target-classification-15101/output"
HISTORICAL_15101 = {
    "silver/chembl/target": "459c236d-0274-4fc3-9287-a092625ae9be",
    "gold/chembl/target": "c7398de6-1602-4a86-a1df-894efa019ce7",
}
CANDIDATE_TABLES: tuple[dict[str, object], ...] = (
    {
        "name": "candidate_target_silver",
        "rel": "silver/chembl/target",
        "rows": 10714,
        "keys_sha256_lf": (
            "900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4"
        ),
    },
    {
        "name": "candidate_target_gold",
        "rel": "gold/chembl/target",
        "rows": 9142,
        "keys_sha256_lf": (
            "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
        ),
    },
    {
        "name": "candidate_composite_silver",
        "rel": "silver/composite/target",
        "rows": 10714,
        "keys_sha256_lf": (
            "900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4"
        ),
    },
    {
        "name": "candidate_composite_gold",
        "rel": "gold/composite/target",
        "rows": 10714,
        "keys_sha256_lf": (
            "900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4"
        ),
    },
)
CONTROL_TABLES: tuple[dict[str, object], ...] = (
    {
        "name": "control_target_silver",
        "repo_path": (
            "data/campaigns/chembl-target-1000-20261214T062439Z-verified/"
            "output/silver/chembl/target"
        ),
        "delta_id": "eff1f50c-8415-4e63-a44a-13f23697d590",
        "rows": 1000,
        "parquet_sha256": (
            "29c8fb950b45e9f89147598bc542a75a2504d0b2cdfc3bef69206097291660f9"
        ),
    },
    {
        "name": "control_target_gold",
        "repo_path": (
            "data/campaigns/chembl-target-1000-20261214T062439Z-verified/"
            "output/gold/chembl/target"
        ),
        "delta_id": "1dac40ee-3f58-4740-a277-9fc34bfd13a4",
        "rows": 922,
        "parquet_sha256": (
            "5af58e711e1701343091e8012e1c78292d3a55ee9e9cd75b45fa9fad739eae00"
        ),
    },
)
GOLD_DENOMINATOR = 9142
STEP8_THRESHOLD_COMPOSITE = 9121
STANDALONE_GAP_TOTAL = 103
STANDALONE_GAP_REQUIRED = 85
RF001_NUCLEAR = {
    "Nuclear hormone receptor": "Nuclear hormone receptors",
    "Nuclear hormone receptors": "Nuclear hormone receptor",
}
UNRESOLVED_PARENTS = {
    "Unresolved enzyme subclass": "Enzyme",
    "Unresolved transporter subclass": "Transporter",
    "Unresolved ion channel subclass": "Ion Channel",
}
CURATED_PARENTS = {
    "Transcription factors": "Other Protein Target",
}


def raw_sha256(path: Path) -> str:
    """Return the SHA-256 of a physical binary file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ids_sha256_lf(keys: Iterable[str]) -> str:
    """Return the SHA-256 of sorted ``target_id<LF>`` keys."""
    payload = "".join(f"{key}\n" for key in sorted(keys)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _none(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if str(value) in {"nan", "None", "<NA>"}:
        return None
    return value


def _filled(value: object) -> bool:
    value = _none(value)
    if value is None:
        return False
    text = str(value).strip()
    return text not in {"", "[]"}


def _labels(value: object) -> list[str]:
    value = _none(value)
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if hasattr(value, "tolist"):
        converted = value.tolist()
        if isinstance(converted, list):
            return [str(item) for item in converted]
    text = str(value).strip()
    if not text or text == "[]":
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return [text]
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return [text]


def _evidence(value: object) -> dict[str, object]:
    value = _none(value)
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _parent_of(label: str) -> str | None:
    if label in CASCADE_PARENTS:
        return str(CASCADE_PARENTS[label])
    if label in LOCAL_OTHER_PROTEIN_LABELS:
        return "Other Protein Target"
    if label == STEP8_UNCHARACTERIZED:
        return "Other Protein Target"
    if label in BROAD_WORKING_LABELS.values():
        for parent, broad in BROAD_WORKING_LABELS.items():
            if broad == label:
                return parent
    if label in RF001_NUCLEAR:
        return "Receptor"
    if label in UNRESOLVED_PARENTS:
        return UNRESOLVED_PARENTS[label]
    if label in CURATED_PARENTS:
        return CURATED_PARENTS[label]
    return None


def pair_disposition(
    parent: object, working: object, labels: Sequence[str]
) -> str:
    """Classify one physical parent/array/scalar triple."""
    parent_text = None if not _filled(parent) else str(parent)
    working_text = None if not _filled(working) else str(working)
    if parent_text is None:
        if working_text or labels:
            return "UNKNOWN_CLASS_NONEMPTY_SUBCLASS"
        return "NULL_HOLD"
    unknown = [
        label
        for label in [*labels, *([working_text] if working_text else [])]
        if _parent_of(label) is None
    ]
    if unknown:
        return "UNKNOWN_LABEL"
    if any(_parent_of(label) != parent_text for label in labels):
        return "PARENT_OR_UNADMITTED_LABEL_CONFLICT"
    if working_text is None:
        return "MISSING_SCALAR" if labels else "NULL_HOLD"
    if _parent_of(working_text) != parent_text:
        return "PARENT_OR_UNADMITTED_LABEL_CONFLICT"
    if working_text == STEP8_UNCHARACTERIZED:
        return "VARIANT_B_ACCOUNTING"
    if labels and working_text not in labels:
        mapped = RF001_NUCLEAR.get(working_text)
        if mapped and labels == [mapped]:
            return "RF001_NOMENCLATURE"
        if any(label in UNRESOLVED_PARENTS for label in labels):
            return "UNRESOLVED_ARRAY_SCALAR"
        return "DIFFERENT_SPECIFIC_LABEL_HOLD"
    if labels and labels != [working_text]:
        return "ARRAY_SCALAR_MISMATCH"
    if BROAD_WORKING_LABELS.get(parent_text) == working_text:
        return "GENERIC_OFFICIAL"
    return "COMPATIBLE_PAIR"


def _normalize_row(row: Mapping[str, object]) -> dict[str, object]:
    return {key: _none(value) for key, value in row.items()}


def read_delta_table(path: Path) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Read one Delta table identity and normalized rows."""
    from deltalake import DeltaTable

    table = DeltaTable(str(path))
    frame = table.to_pandas()
    rows = [_normalize_row(record) for record in frame.to_dict("records")]
    files = []
    for uri in table.file_uris():
        file_path = Path(uri)
        files.append(
            {
                "path": str(file_path.relative_to(ROOT)).replace("\\", "/"),
                "sha256": raw_sha256(file_path),
                "bytes": file_path.stat().st_size,
            }
        )
    files.sort(key=lambda item: str(item["path"]))
    identity = {
        "delta_id": table.metadata().id,
        "version": table.version(),
        "rows": len(rows),
        "unique_target_id": len({str(row["target_id"]) for row in rows}),
        "keys_sha256_lf": ids_sha256_lf(str(row["target_id"]) for row in rows),
        "active_parquet": files,
        "active_parquet_sha256_concat": hashlib.sha256(
            "".join(f"{item['sha256']}\n" for item in files).encode("utf-8")
        ).hexdigest(),
    }
    return identity, rows


def _index(rows: Sequence[Mapping[str, object]]) -> dict[str, Mapping[str, object]]:
    return {str(row["target_id"]): row for row in rows}


def _before_step8(row: Mapping[str, object]) -> tuple[object, object, bool]:
    evidence = _evidence(row.get("target_subclass_evidence"))
    step8 = evidence.get("candidate_step8")
    assigned = False
    if isinstance(step8, dict) and step8.get("decision") == "variant_b_fallback":
        assigned = True
    if evidence.get("reason") == "candidate_step_8":
        assigned = True
    if assigned:
        return None, None, True
    return row.get("effective_class"), row.get("target_working_subclass"), False


def _coverage(rows: Sequence[Mapping[str, object]], *, before_step8: bool) -> dict[str, int]:
    filled_class = filled_working = filled_both = 0
    for row in rows:
        if before_step8:
            klass, working, _assigned = _before_step8(row)
        else:
            klass, working = row.get("effective_class"), row.get("target_working_subclass")
        has_class = _filled(klass)
        has_working = _filled(working)
        filled_class += int(has_class)
        filled_working += int(has_working)
        filled_both += int(has_class and has_working)
    return {
        "rows": len(rows),
        "effective_class": filled_class,
        "target_working_subclass": filled_working,
        "both": filled_both,
    }


def inspect_candidate_surfaces(root: Path = ROOT) -> dict[str, object]:
    """Pin the four published candidate tables or fail closed."""
    campaign = root / "data/campaigns/target-classification-15101/output"
    observed: dict[str, object] = {}
    missing: list[str] = []
    tables: dict[str, list[dict[str, object]]] = {}
    if not campaign.exists():
        return {
            "status": "BLOCKED",
            "reason": "CANDIDATE_CAMPAIGN_ABSENT",
            "missing_artifacts": [
                "data/campaigns/target-classification-15101/output"
            ],
            "tables": {},
            "rows": {},
        }
    for spec in CANDIDATE_TABLES:
        path = campaign / str(spec["rel"])
        if not path.exists():
            missing.append(str(path.relative_to(root)).replace("\\", "/"))
            observed[str(spec["name"])] = {
                "status": "BLOCKED",
                "reason": "AUTHENTICATED_TABLE_ABSENT",
                "expected": spec,
            }
            continue
        identity, rows = read_delta_table(path)
        historical = HISTORICAL_15101.get(str(spec["rel"]))
        if identity["rows"] != spec["rows"]:
            raise ValueError(f"{spec['name']} row count {identity['rows']}")
        if identity["unique_target_id"] != spec["rows"]:
            raise ValueError(f"{spec['name']} duplicate target_id")
        if identity["keys_sha256_lf"] != spec["keys_sha256_lf"]:
            raise ValueError(f"{spec['name']} key digest mismatch")
        observed[str(spec["name"])] = {
            "status": "PRESENT",
            "surface": "candidate_15159",
            "historical_15101_delta_id": historical,
            "historical_15101_identity_match": identity["delta_id"] == historical,
            **identity,
            "expected_rows": spec["rows"],
            "expected_keys_sha256_lf": spec["keys_sha256_lf"],
        }
        tables[str(spec["name"])] = rows
    csv_path = campaign / "gold/composite.target.csv"
    csv_info: dict[str, object]
    if csv_path.exists():
        csv_info = {
            "status": "PRESENT",
            "path": "data/campaigns/target-classification-15101/output/gold/composite.target.csv",
            "sha256": raw_sha256(csv_path),
            "rows": sum(1 for _ in csv_path.open(encoding="utf-8")) - 1,
        }
    else:
        missing.append(
            "data/campaigns/target-classification-15101/output/gold/composite.target.csv"
        )
        csv_info = {"status": "BLOCKED", "reason": "CSV_ABSENT"}
    return {
        "status": "BLOCKED" if missing else "PRESENT",
        "missing_artifacts": missing,
        "tables": observed,
        "csv": csv_info,
        "rows": tables,
        "classification_projections_are_not_full_composite": True,
        "synthetic_replacement": False,
        "row_count_is_not_identity": True,
    }


def inspect_historical_and_control(root: Path = ROOT) -> dict[str, object]:
    """Record historical #15101 and native control surfaces without substitution."""
    campaign = root / "data/campaigns/target-classification-15101/output"
    historical: dict[str, object] = {}
    missing: list[str] = []
    for rel, expected_id in HISTORICAL_15101.items():
        path = campaign / rel
        name = "15101_target_silver" if "silver" in rel else "15101_target_gold"
        if not path.exists():
            missing.append(f"historical:{rel}")
            historical[name] = {
                "status": "BLOCKED",
                "reason": "AUTHENTICATED_TABLE_ABSENT",
                "expected_delta_id": expected_id,
            }
            continue
        identity, _rows = read_delta_table(path)
        if identity["delta_id"] != expected_id:
            historical[name] = {
                "status": "BLOCKED",
                "reason": "CANDIDATE_SURFACE_IS_NOT_HISTORICAL_15101",
                "expected_delta_id": expected_id,
                "observed_delta_id": identity["delta_id"],
                "observed_version": identity["version"],
                "observed_rows": identity["rows"],
            }
            missing.append(f"historical:{rel}:{expected_id}")
        else:
            historical[name] = {"status": "PRESENT", **identity}
    for spec in (
        {
            "name": "15101_composite_silver_classification_projection",
            "rel": "silver/composite/target_classification",
            "delta_id": "8e3edebf-c5c6-4ff8-a41e-4841002051ea",
        },
        {
            "name": "15101_composite_gold_classification_projection",
            "rel": "gold/composite/target_classification",
            "delta_id": "2743ffb3-0d59-4721-af06-5fa0983b787d",
        },
    ):
        path = campaign / str(spec["rel"])
        if not path.exists():
            historical[str(spec["name"])] = {
                "status": "BLOCKED",
                "reason": "CLASSIFICATION_PROJECTION_ABSENT",
                "expected_delta_id": spec["delta_id"],
            }
            missing.append(str(spec["rel"]))
    control: dict[str, object] = {}
    for spec in CONTROL_TABLES:
        path = root / str(spec["repo_path"])
        if not path.exists():
            control[str(spec["name"])] = {
                "status": "BLOCKED",
                "reason": "AUTHENTICATED_TABLE_ABSENT",
                "expected": spec,
            }
            missing.append(str(spec["repo_path"]))
            continue
        identity, _rows = read_delta_table(path)
        hashes = [item["sha256"] for item in identity["active_parquet"]]  # type: ignore[index]
        if identity["delta_id"] != spec["delta_id"] or spec["parquet_sha256"] not in hashes:
            raise ValueError(f"{spec['name']} control identity mismatch")
        control[str(spec["name"])] = {"status": "PRESENT", **identity}
    source = (
        root
        / "reports/audit-runs/etl-16-15037-20261221/restored-rf103/"
        "reports/local/gold13-0025-a58d6f14/a2/full/data/output"
    )
    if not source.exists():
        missing.append(str(source.relative_to(root)).replace("\\", "/"))
    return {
        "historical_15101": historical,
        "control": control,
        "source_snapshots_present": source.exists(),
        "missing_artifacts": missing,
        "native_composite_control_tables": {
            "status": "BLOCKED",
            "reason": "NATIVE_COMPOSITE_CONTROL_UUID_UNBOUND",
            "required_scope": "1000/922/1000/1000",
        },
    }


def _write_csv(path: Path, fieldnames: Sequence[str], rows: Sequence[Mapping[str, object]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _id_snapshot(row: Mapping[str, object] | None) -> dict[str, object]:
    if row is None:
        return {
            "present": False,
            "effective_class": "",
            "effective_subclasses": "",
            "target_working_subclass": "",
            "target_subclass_status": "",
            "decision_status": "",
            "disposition": "MISSING",
        }
    labels = _labels(row.get("effective_subclasses"))
    return {
        "present": True,
        "effective_class": row.get("effective_class") or "",
        "effective_subclasses": json.dumps(labels, ensure_ascii=False),
        "target_working_subclass": row.get("target_working_subclass") or "",
        "target_subclass_status": row.get("target_subclass_status") or "",
        "decision_status": row.get("decision_status") or "",
        "effective_source": row.get("effective_source") or "",
        "disposition": pair_disposition(
            row.get("effective_class"),
            row.get("target_working_subclass"),
            labels,
        ),
        "iuphar_class": row.get("iuphar_class") or "",
        "reason": _evidence(row.get("target_subclass_evidence")).get("reason") or "",
        "owner_disposition": (
            (_evidence(row.get("target_subclass_evidence")).get("owner_review_disposition") or {})
            if isinstance(
                _evidence(row.get("target_subclass_evidence")).get(
                    "owner_review_disposition"
                ),
                dict,
            )
            else {}
        ).get("disposition")
        or "",
        "step8_reason": (
            (_evidence(row.get("target_subclass_evidence")).get("candidate_step8") or {})
            if isinstance(
                _evidence(row.get("target_subclass_evidence")).get("candidate_step8"),
                dict,
            )
            else {}
        ).get("reason")
        or "",
    }


def run_physical_qualification(
    root: Path = ROOT, *, write_artifacts: bool = True
) -> dict[str, object]:
    """Read candidate tables and emit per-ID physical qualification evidence."""
    candidate = inspect_candidate_surfaces(root)
    historical = inspect_historical_and_control(root)
    evidence_dir = root / "reports/evidence/15230"
    tables = candidate.get("rows")
    if not isinstance(tables, dict) or len(tables) != 4:
        return {
            "status": "BLOCKED",
            "candidate": {k: v for k, v in candidate.items() if k != "rows"},
            "historical_and_control": historical,
            "physical_gate": "NOT_RUN_TABLES_ABSENT",
        }

    silver = tables["candidate_target_silver"]
    gold = tables["candidate_target_gold"]
    csilver = tables["candidate_composite_silver"]
    cgold = tables["candidate_composite_gold"]
    indexes = {
        "target_silver": _index(silver),
        "target_gold": _index(gold),
        "composite_silver": _index(csilver),
        "composite_gold": _index(cgold),
    }
    gold_ids = set(indexes["target_gold"])
    composite_gold_9142 = [row for row in cgold if str(row["target_id"]) in gold_ids]

    thresholds = {
        "standalone_control_103": {
            "status": "BLOCKED",
            "reason": "NATIVE_CONTROL_SILVER_1000_ABSENT",
            "required": f">={STANDALONE_GAP_REQUIRED}/{STANDALONE_GAP_TOTAL}",
        },
        "composite_gold_before_step8": {
            **_coverage(composite_gold_9142, before_step8=True),
            "required_both_or_class": STEP8_THRESHOLD_COMPOSITE,
            "denominator": GOLD_DENOMINATOR,
            "fallback_hold_null_counted": False,
        },
        "target_gold_before_step8": _coverage(gold, before_step8=True),
        "target_silver_after": _coverage(silver, before_step8=False),
        "target_gold_after": _coverage(gold, before_step8=False),
        "composite_gold_9142_after": _coverage(composite_gold_9142, before_step8=False),
    }
    before = thresholds["composite_gold_before_step8"]
    assert isinstance(before, dict)
    thresholds["composite_gold_before_step8_pass"] = (
        int(before["effective_class"]) >= STEP8_THRESHOLD_COMPOSITE
        or int(before["both"]) >= STEP8_THRESHOLD_COMPOSITE
    )

    metrics = {
        "full_silver": slice_metrics(
            [
                {
                    "effective_class": row.get("effective_class"),
                    "target_working_subclass": row.get("target_working_subclass"),
                    "effective_subclasses": row.get("effective_subclasses"),
                }
                for row in silver
            ]
        ),
        "full_gold": slice_metrics(
            [
                {
                    "effective_class": row.get("effective_class"),
                    "target_working_subclass": row.get("target_working_subclass"),
                    "effective_subclasses": row.get("effective_subclasses"),
                }
                for row in gold
            ]
        ),
        "control_silver": {
            "status": "BLOCKED",
            "reason": "NATIVE_CONTROL_SILVER_1000_ABSENT",
        },
        "control_gold": {
            "status": "BLOCKED",
            "reason": "NATIVE_CONTROL_GOLD_922_ABSENT",
        },
        "tier_note": "Uncharacterized proteins is unresolved, never specific",
    }
    # slice_metrics uses truthiness; pandas-normalized None is already applied.
    for name, rows in (
        ("full_silver", silver),
        ("full_gold", gold),
        ("composite_silver", csilver),
        ("composite_gold", cgold),
    ):
        counts: Counter[str] = Counter()
        for row in rows:
            labels = set(_labels(row.get("effective_subclasses")))
            if not labels:
                counts["empty"] += 1
            elif any(
                label
                not in {
                    "Enzymes",
                    "Other protein targets",
                    "Uncharacterized proteins",
                }
                and not str(label).startswith("Unresolved ")
                for label in labels
            ):
                counts["specific"] += 1
            elif labels == {"Other protein targets"}:
                counts["generic"] += 1
            else:
                counts["unresolved"] += 1
        metrics[f"{name}_tiers_recomputed"] = dict(counts)

    criterion = root / "reports/evidence/15153/control-criterion-v1"
    rows27 = _csv_rows(criterion / "control-incompatible-or-unadmitted-27.csv")
    rows383 = _csv_rows(criterion / "full-incompatible-or-unadmitted-383.csv")
    per_id_fields = [
        "target_id",
        "layer",
        "present",
        "effective_class",
        "effective_subclasses",
        "target_working_subclass",
        "target_subclass_status",
        "decision_status",
        "effective_source",
        "disposition",
        "reason",
        "iuphar_class",
        "owner_disposition",
        "step8_reason",
    ]

    def collect(ids: Sequence[str], layer: str) -> list[dict[str, object]]:
        index = indexes[layer]
        out = []
        for target_id in ids:
            snap = _id_snapshot(index.get(target_id))
            out.append({"target_id": target_id, "layer": layer, **snap})
        return out

    ids27 = [row["target_id"] for row in rows27]
    ids383 = [row["target_id"] for row in rows383]
    physical_27 = collect(ids27, "target_silver")
    physical_383 = []
    for layer in indexes:
        physical_383.extend(collect(ids383, layer))

    audit = _csv_rows(root / "reports/evidence/15153/rf004-baseline-audit.csv")
    residual = [
        row
        for row in audit
        if row["layer"] == "gold" and row["route"] == "RF004_RESIDUAL"
    ]
    physical_309 = []
    for row in residual:
        snap = _id_snapshot(indexes["target_gold"].get(row["target_id"]))
        physical_309.append(
            {
                "target_id": row["target_id"],
                "historical_relationship": row["relationship"],
                "historical_working": row["target_working_subclass"],
                "historical_labels": row["effective_subclasses"],
                **snap,
            }
        )

    slc_rows = []
    for target_id in ("CHEMBL2865", "CHEMBL3313", "CHEMBL3770", "CHEMBL4271"):
        for layer, index in indexes.items():
            slc_rows.append({"target_id": target_id, "layer": layer, **_id_snapshot(index.get(target_id))})

    global_conflicts: dict[str, object] = {}
    incompatible_names = {
        "PARENT_OR_UNADMITTED_LABEL_CONFLICT",
        "UNKNOWN_LABEL",
        "UNKNOWN_CLASS_NONEMPTY_SUBCLASS",
        "DIFFERENT_SPECIFIC_LABEL_HOLD",
        "ARRAY_SCALAR_MISMATCH",
        "UNRESOLVED_ARRAY_SCALAR",
    }
    for layer, rows in (
        ("target_silver", silver),
        ("target_gold", gold),
        ("composite_silver", csilver),
        ("composite_gold", cgold),
    ):
        counts: Counter[str] = Counter()
        bad: list[str] = []
        for row in rows:
            disposition = pair_disposition(
                row.get("effective_class"),
                row.get("target_working_subclass"),
                _labels(row.get("effective_subclasses")),
            )
            counts[disposition] += 1
            if disposition in incompatible_names:
                bad.append(str(row["target_id"]))
        global_conflicts[layer] = {
            "counts": dict(counts),
            "incompatible_or_unknown": len(bad),
            "incompatible_ids_sha256_lf": ids_sha256_lf(bad),
        }

    cohort = _csv_rows(root / "reports/evidence/15154/cohort-140.csv")
    overlap_ids = sorted(
        row["target_id"] for row in cohort if row["route"] == "owner_15158"
    )
    ledger = [
        json.loads(line)
        for line in (root / "reports/evidence/15158/qualification-ledger.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    ledger_by_id = {str(row["target_id"]): row for row in ledger}
    physical_71 = []
    apply_count = hold_count = other_count = 0
    for target_id in overlap_ids:
        signed = ledger_by_id[target_id]
        snap = _id_snapshot(indexes["target_silver"].get(target_id))
        verdict = str(signed.get("verdict"))
        approved = signed.get("approved_label")
        working = snap["target_working_subclass"]
        physical_disp = str(snap.get("owner_disposition") or "")
        if physical_disp == "CONFLICT_HOLD":
            outcome = "CONFLICT_HOLD"
            hold_count += 1
        elif verdict == "APPLY" and working == approved:
            outcome = "APPLY"
            apply_count += 1
        else:
            outcome = "OTHER"
            other_count += 1
        physical_71.append(
            {
                "target_id": target_id,
                "signed_verdict": verdict,
                "approved_label": approved or "",
                "previous_working_subclass": signed.get("previous_working_subclass")
                or "",
                "outcome": outcome,
                "owner_disposition": physical_disp,
                "step8_reason": snap.get("step8_reason") or "",
                **snap,
            }
        )

    rf112_ids = (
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
    physical_rf112 = []
    for target_id in rf112_ids:
        signed = ledger_by_id[target_id]
        snap = _id_snapshot(indexes["target_silver"].get(target_id))
        signed_blocked = signed.get("blocked_evidence") or []
        physical_blocked = []
        evidence = _evidence(
            indexes["target_silver"].get(target_id, {}).get("target_subclass_evidence")
        )
        owner = evidence.get("owner_review_disposition")
        if isinstance(owner, dict):
            physical_blocked = owner.get("blocked_evidence") or []
        physical_rf112.append(
            {
                "target_id": target_id,
                "signed_verdict": signed.get("verdict"),
                "signed_reason": signed.get("reason"),
                "blocked_evidence": json.dumps(signed_blocked, ensure_ascii=False),
                "physical_blocked_evidence": json.dumps(
                    physical_blocked, ensure_ascii=False
                ),
                "blocked_evidence_preserved": physical_blocked == signed_blocked,
                "owner_disposition": snap.get("owner_disposition") or "",
                "working_equals_approved": snap["target_working_subclass"]
                == (signed.get("approved_label") or ""),
                "owner_apply_reapplied": snap.get("owner_disposition") == "APPLY",
                **snap,
            }
        )

    step7 = _csv_rows(root / "reports/evidence/15155/step7-1694-post-15158.csv")
    physical_1694 = []
    step7_counts: Counter[str] = Counter()
    parent_conflicts_1694 = 0
    current_step7 = 0
    for row in step7:
        snap = _id_snapshot(indexes["target_silver"].get(row["target_id"]))
        evidence = _evidence(
            indexes["target_silver"].get(row["target_id"], {}).get(
                "target_subclass_evidence"
            )
        )
        cascade = evidence.get("candidate_cascade")
        step = cascade.get("step") if isinstance(cascade, dict) else ""
        if step == 7:
            current_step7 += 1
        if snap["disposition"] in incompatible_names:
            parent_conflicts_1694 += 1
        step7_counts[str(step or evidence.get("reason") or "")] += 1
        physical_1694.append(
            {
                "target_id": row["target_id"],
                "historical_parent": row["parent"],
                "historical_mode": row["old_mode"],
                "post_15158_status": row["post_15158_status"],
                "owner_overlap": row["owner_overlap"],
                "current_step": step,
                **snap,
            }
        )
    historical_step7_share = 1694 / 10714
    current_step7_share = current_step7 / 10714

    gold43 = _csv_rows(root / "reports/evidence/15156/rf005-gold-43-disposition.csv")
    physical_43 = []
    mismatch_43 = 0
    for row in gold43:
        snap = _id_snapshot(indexes["target_gold"].get(row["target_id"]))
        expected = row["disposition"]
        observed_ok = False
        if expected == "RETAIN_15101_ASSIGNMENT":
            observed_ok = snap["target_working_subclass"] == row["historical_subclass"]
        elif expected == "VARIANT_B_FALLBACK":
            observed_ok = (
                snap["target_working_subclass"] == STEP8_UNCHARACTERIZED
                and snap["target_subclass_status"] == "fallback"
            )
        elif expected == "MAPPED_CANDIDATE_COMPOSITE":
            composite = _id_snapshot(indexes["composite_gold"].get(row["target_id"]))
            observed_ok = composite["disposition"] not in {
                "VARIANT_B_ACCOUNTING",
                "NULL_HOLD",
            }
            snap = {**snap, "composite_gold_working": composite["target_working_subclass"]}
        if not observed_ok:
            mismatch_43 += 1
        physical_43.append(
            {
                "target_id": row["target_id"],
                "expected_disposition": expected,
                "historical_class": row["historical_class"],
                "historical_subclass": row["historical_subclass"],
                "matches_register_expectation": observed_ok,
                **snap,
            }
        )

    silver1572 = _csv_rows(
        root / "reports/evidence/15156/rf005-silver-1572-disposition.csv"
    )
    physical_1572 = []
    mismatch_1572 = 0
    for row in silver1572:
        snap = _id_snapshot(indexes["target_silver"].get(row["target_id"]))
        expected = row["disposition"]
        observed_ok = False
        if expected == "PRESERVE_WORKING_SUBCLASS":
            observed_ok = bool(snap["target_working_subclass"])
        elif expected == "VARIANT_B_FALLBACK":
            observed_ok = (
                snap["target_working_subclass"] == STEP8_UNCHARACTERIZED
                and snap["target_subclass_status"] == "fallback"
            )
        elif expected == "MAPPED_CANDIDATE":
            observed_ok = bool(snap["target_working_subclass"])
        elif expected == "KNOWN_PARENT_NULL_SUBCLASS":
            observed_ok = bool(snap["effective_class"]) and not snap[
                "target_working_subclass"
            ]
        elif expected == "INCOMPLETE_IDENTITY_KEY":
            observed_ok = snap["target_subclass_status"] in {
                "unassigned",
                "fallback",
            } or not snap["target_working_subclass"]
        if not observed_ok:
            mismatch_1572 += 1
        physical_1572.append(
            {
                "target_id": row["target_id"],
                "expected_disposition": expected,
                "matches_register_expectation": observed_ok,
                **snap,
            }
        )

    criterion_15156 = root / "reports/evidence/15156/replacement-criterion-v1"
    physical_431 = []
    physical_401 = []
    for target_id in [
        row["target_id"]
        for row in _csv_rows(criterion_15156 / "silver-only-scalar-missing-431.csv")
    ]:
        snap = _id_snapshot(indexes["target_silver"].get(target_id))
        physical_431.append({"target_id": target_id, **snap})
    for target_id in [
        row["target_id"]
        for row in _csv_rows(criterion_15156 / "silver-only-missing-both-401.csv")
    ]:
        snap = _id_snapshot(indexes["target_silver"].get(target_id))
        physical_401.append({"target_id": target_id, **snap})

    boundary = {}
    for target_id in (
        "CHEMBL5500294",
        "CHEMBL5500295",
        "CHEMBL3390824",
        "CHEMBL2065",
        "CHEMBL2669",
        "CHEMBL6067278",
        "CHEMBL1075094",
    ):
        boundary[target_id] = {
            layer: _id_snapshot(index.get(target_id))
            for layer, index in indexes.items()
        }

    xlsx_readback = _xlsx_readback(root, indexes)

    artifacts: dict[str, str] = {}
    if write_artifacts:
        evidence_dir.mkdir(parents=True, exist_ok=True)
        artifacts["physical-27-target-silver.csv"] = _write_csv(
            evidence_dir / "physical-27-target-silver.csv",
            per_id_fields,
            physical_27,
        )
        artifacts["physical-383.csv"] = _write_csv(
            evidence_dir / "physical-383.csv",
            per_id_fields,
            physical_383,
        )
        artifacts["physical-309.csv"] = _write_csv(
            evidence_dir / "physical-309.csv",
            [
                "target_id",
                "historical_relationship",
                "historical_working",
                "historical_labels",
                "present",
                "effective_class",
                "effective_subclasses",
                "target_working_subclass",
                "target_subclass_status",
                "decision_status",
                "disposition",
                "reason",
            ],
            physical_309,
        )
        artifacts["physical-71.csv"] = _write_csv(
            evidence_dir / "physical-71.csv",
            [
                "target_id",
                "signed_verdict",
                "approved_label",
                "previous_working_subclass",
                "outcome",
                "owner_disposition",
                "step8_reason",
                "effective_class",
                "target_working_subclass",
                "target_subclass_status",
                "decision_status",
                "disposition",
                "reason",
            ],
            physical_71,
        )
        artifacts["physical-1694.csv"] = _write_csv(
            evidence_dir / "physical-1694.csv",
            [
                "target_id",
                "historical_parent",
                "historical_mode",
                "post_15158_status",
                "owner_overlap",
                "current_step",
                "effective_class",
                "target_working_subclass",
                "target_subclass_status",
                "disposition",
                "reason",
            ],
            physical_1694,
        )
        artifacts["physical-gold-43.csv"] = _write_csv(
            evidence_dir / "physical-gold-43.csv",
            [
                "target_id",
                "expected_disposition",
                "historical_class",
                "historical_subclass",
                "matches_register_expectation",
                "effective_class",
                "target_working_subclass",
                "target_subclass_status",
                "disposition",
                "reason",
            ],
            physical_43,
        )
        artifacts["physical-431.csv"] = _write_csv(
            evidence_dir / "physical-431.csv",
            per_id_fields,
            physical_431,
        )
        artifacts["physical-401.csv"] = _write_csv(
            evidence_dir / "physical-401.csv",
            per_id_fields,
            physical_401,
        )
        artifacts["physical-silver-1572.csv"] = _write_csv(
            evidence_dir / "physical-silver-1572.csv",
            [
                "target_id",
                "expected_disposition",
                "matches_register_expectation",
                "effective_class",
                "target_working_subclass",
                "target_subclass_status",
                "disposition",
                "reason",
            ],
            physical_1572,
        )

    remaining = [
        "HISTORICAL_15101_DELTA_IDENTITY",
        "NATIVE_CONTROL_1000_922",
        "STANDALONE_85_OF_103_CONTROL_GAPS",
        "ISOLATED_BATCH_ORDER_REPLAY_ON_AUTHENTIC_INPUTS",
        "REPLAY_370_SAME_INPUT_RECEIPT",
        "CONTROL_SLICE_FOUR_METRICS",
        "INDEPENDENT_SCIENTIFIC_CONCLUSION_15159",
    ]
    if not thresholds["composite_gold_before_step8_pass"]:
        remaining.append("COMPOSITE_GOLD_9121_OF_9142_BEFORE_STEP8")
    if mismatch_43:
        remaining.append("RF005_GOLD_43_REGISTER_EXPECTATIONS")
    if mismatch_1572:
        remaining.append("RF005_SILVER_1572_REGISTER_EXPECTATIONS")
    if apply_count == 0 and hold_count == 71:
        remaining.append("PHYSICAL_71_SIGNED_APPLY_ABSENT_ALL_CONFLICT_HOLD")
    if any(not row["blocked_evidence_preserved"] for row in physical_rf112) or any(
        row["owner_apply_reapplied"] for row in physical_rf112
    ):
        remaining.append("RF112_HOLD_REJECT_PRESERVATION")
    if any(
        int(global_conflicts[layer]["incompatible_or_unknown"])  # type: ignore[index]
        for layer in global_conflicts
    ):
        remaining.append("GLOBAL_RF004_ZERO_INCOMPATIBLE")
    disp27 = Counter(str(row["disposition"]) for row in physical_27)
    disp383 = Counter(
        str(row["disposition"])
        for row in physical_383
        if row["layer"] == "target_silver"
    )

    return {
        "status": "PHYSICAL_READBACK_COMPLETE_ACCEPTANCE_OPEN",
        "physical_gate": "CANDIDATE_TABLES_READ",
        "candidate": {k: v for k, v in candidate.items() if k != "rows"},
        "historical_and_control": historical,
        "thresholds_before_step8": thresholds,
        "four_metrics": metrics,
        "registers_physical": {
            "control_27_on_full_silver_not_native_control": {
                "count": 27,
                "dispositions": dict(disp27),
                "native_control_slice": "BLOCKED",
            },
            "full_383_target_silver": {
                "count": 383,
                "dispositions": dict(disp383),
            },
            "rf004_309": {
                "count": len(physical_309),
                "chembl1075094": boundary["CHEMBL1075094"]["target_gold"],
            },
            "overlap_71": {
                "count": 71,
                "apply": apply_count,
                "conflict_hold": hold_count,
                "other": other_count,
            },
            "rf112": [
                {
                    "target_id": row["target_id"],
                    "signed_verdict": row["signed_verdict"],
                    "signed_reason": row["signed_reason"],
                    "blocked_evidence_preserved": row["blocked_evidence_preserved"],
                    "owner_disposition": row["owner_disposition"],
                    "owner_apply_reapplied": row["owner_apply_reapplied"],
                    "target_working_subclass": row["target_working_subclass"],
                    "target_subclass_status": row["target_subclass_status"],
                    "reason": row["reason"],
                }
                for row in physical_rf112
            ],
            "step7_1694": {
                "count": 1694,
                "current_step7": current_step7,
                "historical_share": historical_step7_share,
                "current_share": current_step7_share,
                "share_reduced": current_step7_share < historical_step7_share,
                "parent_subclass_conflicts": parent_conflicts_1694,
                "current_reasons": dict(step7_counts),
                "batch_invariance": "BLOCKED_AUTHENTIC_INPUTS_ABSENT",
            },
            "rf005_gold_43": {
                "count": 43,
                "register_mismatches": mismatch_43,
            },
            "rf005_silver_1572": {
                "count": 1572,
                "register_mismatches": mismatch_1572,
            },
            "rf005_431": {
                "count": 431,
                "working_filled": sum(
                    1 for row in physical_431 if row["target_working_subclass"]
                ),
                "both_null": sum(
                    1
                    for row in physical_431
                    if not row["effective_class"] and not row["target_working_subclass"]
                ),
            },
            "rf005_401": {
                "count": 401,
                "working_filled": sum(
                    1 for row in physical_401 if row["target_working_subclass"]
                ),
                "both_null": sum(
                    1
                    for row in physical_401
                    if not row["effective_class"] and not row["target_working_subclass"]
                ),
            },
            "rf112_preserved": {
                "count": 10,
                "blocked_evidence_preserved": sum(
                    1 for row in physical_rf112 if row["blocked_evidence_preserved"]
                ),
                "owner_apply_reapplied": sum(
                    1 for row in physical_rf112 if row["owner_apply_reapplied"]
                ),
            },
            "boundary_ids": boundary,
            "slc_and_regression": slc_rows,
            "global_rf004": global_conflicts,
        },
        "xlsx_readback": xlsx_readback,
        "artifacts": artifacts,
        "replay_370": {
            "status": "BLOCKED",
            "reason": "AUTHENTIC_SAME_INPUT_BRONZE_AND_RECEIPT_ABSENT",
        },
        "rf117": {
            "exception": "RF117-LEGACY-GOLD-EXCEPTION-2026-12-23",
            "status": "BLOCKED",
            "pass": False,
        },
        "batch_order_replay": {
            "status": "BLOCKED",
            "reason": "AUTHENTIC_CASCADE_INPUTS_AND_BRONZE_ABSENT",
        },
        "remaining_acceptance": remaining,
        "qualification_status": "PENDING",
        "production_cutover": False,
    }


def _xlsx_readback(
    root: Path, indexes: Mapping[str, Mapping[str, Mapping[str, object]]]
) -> dict[str, object]:
    """Export candidate classification columns to XLSX and restore them."""
    try:
        import pyarrow as pa
        from bioetl.infrastructure.export.xlsx_text_parts import write_arrow_xlsx
        from bioetl.infrastructure.export.xlsx_workbook import restore_xlsx_table
    except Exception as exc:  # pragma: no cover - import environment
        return {"status": "BLOCKED", "reason": f"XLSX_EXPORT_UNAVAILABLE:{exc}"}

    columns = [
        "target_id",
        "effective_class",
        "effective_subclasses",
        "target_working_subclass",
        "target_subclass_status",
        "decision_status",
        "iuphar_class",
        "iuphar_target_id",
    ]
    out_dir = root / "reports/local/15230-xlsx"
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, object] = {}
    for layer, index in indexes.items():
        rows = [index[key] for key in sorted(index)]
        arrays = {
            column: [row.get(column) for row in rows]
            for column in columns
            if any(column in row for row in rows)
        }
        table = pa.table(arrays)
        path = out_dir / f"{layer}.xlsx"
        write_arrow_xlsx(table, path, table_name=layer, layer=layer.split("_")[0])
        restored = restore_xlsx_table(str(path))
        restored_ids = [str(value) for value in restored.column("target_id").to_pylist()]
        source_ids = [str(row["target_id"]) for row in rows]
        equal = restored_ids == source_ids and restored.num_rows == len(rows)
        working_equal = True
        if "target_working_subclass" in restored.column_names:
            restored_working = [
                None if value in (None, "") else str(value)
                for value in restored.column("target_working_subclass").to_pylist()
            ]
            source_working = [
                None
                if row.get("target_working_subclass") in (None, "")
                else str(row.get("target_working_subclass"))
                for row in rows
            ]
            working_equal = restored_working == source_working
        results[layer] = {
            "path": str(path.relative_to(root)).replace("\\", "/"),
            "rows": restored.num_rows,
            "ids_round_trip": equal,
            "working_subclass_round_trip": working_equal,
            "workbook_bytes_are_not_identity": True,
        }
    status = (
        "PASS"
        if all(
            item["ids_round_trip"] and item["working_subclass_round_trip"]
            for item in results.values()  # type: ignore[union-attr]
        )
        else "FAIL"
    )
    return {"status": status, "tables": results, "committed": False}
