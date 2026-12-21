"""Isolated RF-103 historical writer and readback. No online inputs or L2D claims."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import polars as pl
import pytest
from deltalake import DeltaTable

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.types.gold_contracts_rejects import GoldContractValidationError
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.delta.resilience import (
    build_default_silver_merge_policy,
)
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.silver.runtime_helpers import (
    SilverWriterRuntimeServicesRequest,
)
from bioetl.infrastructure.storage.silver_writer import SilverWriter
from bioetl.infrastructure.time import SystemClock
from bioetl.infrastructure.validation.pandera_validator import PanderaSilverValidator
from iuphar_target_class.addressed_profile import GOLD_FIELDS, fingerprint

_PARTIAL = {"_source_providers": '["chembl"]', "_enrichment_status": "partial"}
_PREFIX = "chembl.target."
_TABLE = "composite/target"
_PUBLIC = (set(GOLD_FIELDS) - {"_is_current"}).intersection(
    CompositeTargetGoldSchemaV170.to_schema().columns
)


def _index(rows, field="target_id"):
    index = {row[field]: row for row in rows}
    if len(index) != len(rows) or not all(index):
        raise ValueError("duplicate or missing ID")
    return index


def snapshot(path, pin, layer):
    """Pin table, active data and key set before evaluating any projection."""
    table = DeltaTable(str(path), version=pin["version"])
    assert table.version() == pin["version"] and table.metadata().id == pin["delta_id"]
    (uri,) = table.file_uris()
    part = Path(uri).resolve()
    assert part.is_relative_to(path.resolve()) and part.name == pin["file"]
    assert sha256(part.read_bytes()).hexdigest() == pin["file_sha256"]
    names = set(GOLD_FIELDS) | {"content_hash"}
    if layer == "silver":
        names.remove("_is_current")
    else:
        names.update(
            {c.name for c in table.schema().fields}
            & set(CompositeTargetGoldSchemaV170.to_schema().columns)
        )
    rows = _index(
        table.to_pyarrow_dataset().to_table(columns=sorted(names)).to_pylist()
    )
    assert len(rows) == pin["rows"]
    assert (
        sha256("".join(k + "\n" for k in sorted(rows)).encode()).hexdigest()
        == pin["sorted_ids_lf"]
    )
    assert all(
        r["target_class_profile_sha256"] == pin["profile_sha256"] for r in rows.values()
    )
    if layer == "gold":
        assert all(r["_is_current"] is True for r in rows.values())
    return rows


def _read_new(path, expected, *, field):
    table = DeltaTable(str(path), version=0)
    assert table.version() == 0
    rows = _index(table.to_pyarrow_dataset().to_table().to_pylist(), field)
    assert rows.keys() == expected.keys()
    for key, source in expected.items():
        assert {name: rows[key][name] for name in source} == source, key
    return rows


async def roundtrip_silver(root, rows):
    """Keep the entire qualified source for comparison after Arrow conversion."""
    writer = SilverWriter(
        base_path=root,
        logger=NoOpLogger(),
        runtime_request=SilverWriterRuntimeServicesRequest(
            silver_validator=PanderaSilverValidator(),
            clock=SystemClock(),
            merge_resilience_policy=replace(
                build_default_silver_merge_policy(), plain_write_process_isolation=False
            ),
        ),
    )
    expected = {
        key: {
            **{_PREFIX + k: v for k, v in row.items()},
            **_PARTIAL,
            "entity_id": row["entity_id"],
            "content_hash": row["content_hash"],
        }
        for key, row in rows.items()
    }
    await writer.write_silver_merged(
        _TABLE, list(expected.values()), primary_keys=[_PREFIX + "target_id"]
    )
    return _read_new(root / _TABLE, expected, field=_PREFIX + "target_id")


def restore(target, silver, composite):
    """Only checked fields may be rejoined to the pinned Target context."""
    common = set(GOLD_FIELDS) - {"_is_current"}
    for name in common:
        if _PREFIX + name not in silver or target[name] != silver[_PREFIX + name]:
            raise ValueError("Silver source mismatch")
    public = _PUBLIC
    if any(k not in composite or target[k] != composite[k] for k in public):
        raise ValueError("Composite Gold mismatch")
    return {k: composite[k] if k in public else target[k] for k in GOLD_FIELDS}


async def roundtrip_gold(root, gold):
    """Reject bad cohorts with the real writer, then reread the accepted subset."""
    import json

    schema = CompositeTargetGoldSchemaV170.to_schema()
    rows = []
    for r in gold.values():
        acc = json.loads(r["component_accessions"])
        rows.append(
            {
                **{k: v for k, v in r.items() if k in schema.columns},
                **_PARTIAL,
                "uniprot_accession": acc[0] if len(acc) == 1 else None,
            }
        )
    frame = project_gold_classification_frame(
        pl.DataFrame(rows, infer_schema_length=None), schema
    )
    batches = {"channel_priority": [], "subclass": []}
    accepted = {}
    for row in frame.to_dicts():
        if row["effective_source"] == "channel_priority":
            batches["channel_priority"].append(row)
        elif not valid_projected_effective_subclasses(row):
            batches["subclass"].append(row)
        else:
            accepted[row["target_id"]] = row
    for name, batch in batches.items():
        assert batch
        writer = GoldWriter(base_path=root / name, logger=NoOpLogger())
        for rejected in batch:
            with pytest.raises(GoldContractValidationError):
                await writer.write_gold_merged(_TABLE, [rejected], schema=schema)
        assert not (root / name / _TABLE / "_delta_log").exists()
    dest = root / "accepted"
    writer = GoldWriter(base_path=dest, logger=NoOpLogger())
    await writer.write_gold_merged(_TABLE, list(accepted.values()), schema=schema)
    actual = _read_new(dest / _TABLE, accepted, field="target_id")
    denied = {
        name: sorted(row["target_id"] for row in batch)
        for name, batch in batches.items()
    }
    assert len(actual) + sum(map(len, denied.values())) == len(gold)
    return actual, denied


async def exercise(root, source, profile, pins):
    silver = snapshot(source / "silver/chembl/target", pins["silver"], "silver")
    gold = snapshot(source / "gold/chembl/target", pins["gold"], "gold")
    assert silver.keys() >= gold.keys() >= profile.entries.keys()
    for key, row in gold.items():
        assert all(v == row[k] for k, v in silver[key].items() if k != "content_hash")
    joined = await roundtrip_silver(root / "silver", silver)
    actual, denied = await roundtrip_gold(root / "gold", gold)
    traces = {}
    for key in sorted(profile.entries):
        row = {f: gold[key][f] for f in GOLD_FIELDS}
        before = profile.project(key, row)
        assert before.identity == "MATCHED" and before.l2d_admission == "DENIED"
        if key in actual:
            seen = restore(row, joined[key], actual[key])
            assert before == profile.project(key, seen)
            for field in (
                "effective_subclasses",
                "target_subclass_evidence",
                "target_id",
                "taxonomy_id",
                "target_class_profile_sha256",
            ):
                with pytest.raises(ValueError, match="Composite Gold mismatch"):
                    restore(row, joined[key], {**actual[key], field: "invalid"})
            traces[key] = fingerprint(seen)
        else:
            assert key in denied["subclass"] and before.projection_changed
    return {
        "source_silver": len(silver),
        "source_gold": len(gold),
        "composite_silver": len(joined),
        "composite_gold": len(actual),
        "rejected": denied,
        "addressed_gold": len(traces),
        "addressed_sha256": fingerprint(traces),
        "read_ids_sha256": sha256(
            "".join(k + "\n" for k in sorted(actual)).encode()
        ).hexdigest(),
    }
