"""RF-209: reconstruct the reviewed decisions from a real Composite Gold table."""

from __future__ import annotations

import json
import os
from hashlib import sha256
from pathlib import Path

import polars as pl
import pytest
from deltalake import DeltaTable

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from iuphar_target_class.receptor_decision_profile import (
    connect_receptors,
    load_receptor_profile,
    verify_connection,
)

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
PARTIAL = {"_source_providers": '["chembl"]', "_enrichment_status": "partial"}


def _digest(rows):
    payload = "".join(
        json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
        for r in sorted(rows, key=lambda row: row["target_id"])
    )
    return sha256(payload.encode()).hexdigest()


def _physical(root, layer, profile):
    pin = json.loads((EVIDENCE / "14830/manifest.json").read_bytes())["inputs"][layer]
    path = root / layer / "chembl/target"
    table = DeltaTable(path, version=pin["version"])
    assert table.metadata().id == pin["delta_id"]
    (uri,) = table.file_uris()
    data = Path(uri).resolve()
    assert data.is_relative_to(path.resolve()) and data.name == pin["file"]
    assert sha256(Path(uri).read_bytes()).hexdigest() == pin["file_sha256"]
    rows = table.to_pyarrow_dataset().to_table(
        columns=list(profile.gold["projection_fields"])
    )
    assert rows.num_rows == pin["rows"]
    keys = rows.column("target_id").to_pylist()
    assert len(set(keys)) == len(keys)
    assert (
        sha256("".join(k + "\n" for k in sorted(keys)).encode()).hexdigest()
        == pin["sorted_ids_lf"]
    )
    return [r for r in rows.to_pylist() if r["target_id"] in profile.reference]


def _project(rows, schema):
    records = []
    for row in rows:
        accessions = json.loads(row["component_accessions"])
        records.append(
            {
                **{k: v for k, v in row.items() if k in schema.columns},
                **PARTIAL,
                "uniprot_accession": accessions[0] if len(accessions) == 1 else None,
            }
        )
    frame = pl.DataFrame(records, infer_schema_length=None)
    return project_gold_classification_frame(frame, schema).to_dicts()


def _restore(profile, rows, fields):
    # Read every shared field from Delta. Only omitted Target fields come from
    # the sealed review. In particular, never fill a missing Composite value.
    restored = []
    for row in rows:
        prior = profile.reference[row["target_id"]]
        detail = {k: v for k, v in prior.items() if k not in fields}
        restored.append({**detail, **{k: row[k] for k in fields}})
    return connect_receptors(profile, restored)


def _check_corruption(profile, actual, fields):
    for row in actual:
        if probe := profile.controls.get(row["target_id"]):
            tampered = dict(
                row, effective_subclasses=json.dumps([probe["substitution"]])
            )
            with pytest.raises(ValueError, match="unverified Gold projection"):
                _restore(profile, [tampered], fields)
    for change in (
        {"taxonomy_id": -1},
        {"target_class_profile_sha256": "wrong"},
        {"iuphar_class": "wrong"},
    ):
        with pytest.raises(ValueError, match="unverified Gold projection"):
            _restore(profile, [{**actual[0], **change}], fields)
    with pytest.raises(ValueError, match="incomplete"):
        _restore(profile, actual[1:], fields)
    with pytest.raises(ValueError, match="duplicate"):
        _restore(profile, [*actual, actual[0]], fields)
    with pytest.raises(KeyError, match="target_subgroup"):
        _restore(
            profile,
            [{k: v for k, v in actual[0].items() if k != "target_subgroup"}],
            fields,
        )


@pytest.mark.asyncio
async def test_receptor_gold_readback(tmp_path: Path) -> None:
    profile = load_receptor_profile(ROOT)
    connection = EVIDENCE / "14819/connection.json"
    expected = json.loads(connection.read_bytes())
    passport = json.loads((EVIDENCE / "14820/passport.json").read_bytes())
    source = list(profile.reference.values())
    if archive := os.environ.get("RF209_OUTPUT"):
        root = Path(archive)
        assert verify_connection(ROOT, root / "gold/chembl/target") == expected
        silver = _physical(root, "silver", profile)
        source = _physical(root, "gold", profile)
        assert _digest(silver) == passport["silver_sha256"]
        for row in silver:
            taxon = row["taxonomy_id"]
            assert type(taxon) is int and float(taxon) == taxon
            assert type(profile.reference[row["target_id"]]["taxonomy_id"]) is float
        normalized = [dict(r, taxonomy_id=float(r["taxonomy_id"])) for r in silver]
        assert connect_receptors(profile, normalized) == expected
    assert connect_receptors(profile, source) == expected
    assert len(source) == 176
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    fields = sorted(set(profile.gold["projection_fields"]) & schema.columns.keys())
    assert len(fields) == 28
    projected = _project(reversed(source), schema)
    assert _restore(profile, projected, fields) == expected
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    await writer.write_gold_merged("composite/target", projected, schema=schema)
    table = DeltaTable(tmp_path / "composite/target")
    rows = table.to_pyarrow_dataset().to_table().to_pylist()
    assert len(rows) == len({r["target_id"] for r in rows}) == 176
    assert all(all(row[k] == v for k, v in PARTIAL.items()) for row in rows)
    actual = [{k: row[k] for k in fields} for row in rows]
    assert _restore(profile, actual, fields) == expected
    assert _digest(actual) == _digest([{k: row[k] for k in fields} for row in source])
    assert len(expected["rejected_controls"]) == 106
    assert len(expected["decisions"]) == 90
    _check_corruption(profile, actual, fields)
    assert passport == {
        "issue": 14820,
        "parent": 14656,
        "profile": profile.version,
        "inputs_sha256": {
            name: sha256(
                (EVIDENCE / name).read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for name in (
                "14830/manifest.json",
                "14818/manifest.json",
                "14819/connection.json",
            )
        },
        "composite_gold": "1.7.0",
        "status": "partial",
        "providers": ["chembl"],
        "fields": fields,
        "shared_sha256": _digest(actual),
        "target_sha256": expected["after_sha256"],
        "silver_sha256": _digest(
            [
                dict(r, taxonomy_id=int(r["taxonomy_id"]))
                for r in profile.reference.values()
            ]
        ),
        "verdicts": expected["verdicts"],
        "decisions": sorted(expected["decisions"]),
        "controls": sorted(profile.controls),
        "read_back": sorted(r["target_id"] for r in actual),
        "new_assignments": expected["new_subclass_admissions"],
        "unaccounted": expected["unaccounted_ids"],
        "production_admitted": False,
    }
