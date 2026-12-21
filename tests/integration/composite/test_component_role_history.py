"""Re-run the complete TC-RF-215 ChEMBL-only projection on pinned offline tables."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import polars as pl
import pyarrow.dataset as ds
import pytest
from deltalake import DeltaTable

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.types.gold_contracts_rejects import GoldContractValidationError
from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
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
from iuphar_target_class.component_role_profile import (
    load_component_role_profile,
    verify_connection,
)
from iuphar_target_class.component_role_readback import IDENTITY, restore_links
from tests.integration.composite.test_target_candidate_post_join import _candidate

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "reports/evidence/14832/passport.json"
SOURCE = ROOT / "reports/evidence/14831/connection.json"
MANIFEST = ROOT / "reports/evidence/14830/manifest.json"
SUBJECT = (*IDENTITY, "target_type", "target_components", "content_hash")
PARTIAL = {"_source_providers": '["chembl"]', "_enrichment_status": "partial"}


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _index(rows, field="target_id"):
    indexed = {row[field]: row for row in rows}
    assert len(indexed) == len(rows)
    return indexed


def _snapshot(layer):
    path = Path(os.environ["RF215_" + layer.upper()])
    pin = json.loads(MANIFEST.read_bytes())["inputs"][layer]
    table = DeltaTable(path, version=pin["version"])
    assert table.metadata().id == pin["delta_id"]
    (uri,) = table.file_uris()
    data = Path(uri).resolve()
    assert data.is_relative_to(path.resolve()) and data.name == pin["file"]
    assert _sha(data) == pin["file_sha256"]
    return table


async def _silver(root, rows):
    writer = SilverWriter(
        base_path=root / "silver",
        logger=NoOpLogger(),
        runtime_request=SilverWriterRuntimeServicesRequest(
            silver_validator=PanderaSilverValidator(),
            clock=SystemClock(),
            merge_resilience_policy=replace(
                build_default_silver_merge_policy(), plain_write_process_isolation=False
            ),
        ),
    )
    forward = [
        {
            **{"chembl.target." + k: v for k, v in row.items()},
            **PARTIAL,
            **{k: row[k] for k in (*IDENTITY[1:], "content_hash")},
        }
        for row in rows
    ]
    await writer.write_silver_merged(
        "composite/target", forward, primary_keys=["chembl.target.target_id"]
    )
    table = DeltaTable(root / "silver/composite/target")
    actual = _index(
        table.to_pyarrow_dataset().to_table().to_pylist(), "chembl.target.target_id"
    )
    assert len(actual) == len(rows)
    for row in forward:
        restored = actual[row["chembl.target.target_id"]]
        assert {k: restored[k] for k in row} == row
    return actual


def _project(rows, schema):
    projected = []
    for row in rows:
        acc = json.loads(row["component_accessions"])
        projected.append(
            {
                **{k: v for k, v in row.items() if k in schema.columns},
                **PARTIAL,
                "uniprot_accession": acc[0] if len(acc) == 1 else None,
            }
        )
    frame = pl.DataFrame(projected, infer_schema_length=None)
    return project_gold_classification_frame(frame, schema).to_dicts()


async def _gold(root, rows, schema):
    groups = {
        "channel_priority": [
            r for r in rows if r["effective_source"] == "channel_priority"
        ],
        "projected_subclasses": [
            r for r in rows if not valid_projected_effective_subclasses(r)
        ],
    }
    rejected = {r["target_id"] for batch in groups.values() for r in batch}
    assert len(rejected) == sum(map(len, groups.values())) == 29
    for name, batch in groups.items():
        writer = GoldWriter(base_path=root / name, logger=NoOpLogger())
        with pytest.raises(GoldContractValidationError):
            await writer.write_gold_merged("composite/target", batch, schema=schema)
    writer = GoldWriter(base_path=root / "gold", logger=NoOpLogger())
    await writer.write_gold_merged(
        "composite/target",
        [r for r in rows if r["target_id"] not in rejected],
        schema=schema,
    )
    table = DeltaTable(root / "gold/composite/target")
    actual = _index(table.to_pyarrow_dataset().to_table().to_pylist())
    assert actual.keys() == {r["target_id"] for r in rows} - rejected
    return actual, {
        name: sorted(r["target_id"] for r in batch) for name, batch in groups.items()
    }


REPLAY_FAILURES = ("CHEMBL3879864", "CHEMBL4523281", "CHEMBL6066961")


def _replay_failures(table, digest):
    profile = load_profile(
        Path(os.environ["RF215_PROFILE"]), digest, require_acceptance=False
    )
    columns = json.loads(
        (ROOT / "reports/evidence/target-gold-v13/rf004c-regression.json").read_bytes()
    )["input_fields"]
    failures = list(REPLAY_FAILURES)
    for row in (
        table.to_pyarrow_dataset()
        .to_table(columns=columns, filter=ds.field("target_id").isin(failures))
        .to_pylist()
    ):
        with pytest.raises(
            ValueError, match="invalid candidate target decision before write"
        ):
            _candidate(profile, [row])
        failures.remove(row["target_id"])
    assert not failures


async def _passport(root):
    connection = json.loads(SOURCE.read_bytes())
    assert verify_connection(ROOT, Path(os.environ["RF215_GOLD"])) == connection
    profile = load_component_role_profile(ROOT)
    silver = _snapshot("silver")
    gold = _snapshot("gold")
    _replay_failures(gold, profile.base_profile_sha256)
    standalone = _index(
        silver.to_pyarrow_dataset().to_table(columns=list(SUBJECT)).to_pylist()
    )
    joined = await _silver(root, standalone.values())
    assert len(joined) == 10714
    assert joined.keys() == {
        k for k, d in profile.decisions.items() if d.stage in ("silver", "gold")
    }
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    columns = {f.name for f in gold.schema().fields if f.name in schema.columns}
    targets = _index(
        gold.to_pyarrow_dataset()
        .to_table(columns=sorted(columns | set(SUBJECT) | {"component_accessions"}))
        .to_pylist()
    )
    assert len(targets) == 9142
    for key, row in targets.items():
        assert all(row[k] == standalone[key][k] for k in SUBJECT if k != "content_hash")
    projected = _project(targets.values(), schema)
    for row in projected:
        key = row["target_id"]
        assert restore_links(profile, targets[key], joined[key], row) == {}
    actual, denied = await _gold(root, projected, schema)
    for key, row in actual.items():
        assert restore_links(profile, targets[key], joined[key], row) == {}
    return {
        "issue": 14832,
        "parent": 14662,
        "research_profile": profile.version,
        "profile_sha256": connection["profile_sha256"],
        "review_sha256": _sha(MANIFEST),
        "connection_sha256": _sha(SOURCE),
        "inputs": json.loads(MANIFEST.read_bytes())["inputs"],
        "composite_gold_contract": "1.7.0",
        "providers": ["chembl"],
        "composite_silver_read": len(joined),
        "silver_only": len(joined) - len(targets),
        "gold_projection_checked": len(projected),
        "composite_gold_read": len(actual),
        "read_ids_sha256": hashlib.sha256(
            "".join(k + "\n" for k in sorted(actual)).encode()
        ).hexdigest(),
        "gold_rejections": denied,
        "role_transfers": 0,
        "candidate_replay_rejections": list(REPLAY_FAILURES),
        "production_admitted": False,
    }


@pytest.mark.asyncio
async def test_role_history(tmp_path):
    if not any(os.getenv("RF215_" + name) for name in ("GOLD", "SILVER", "PROFILE")):
        pytest.skip("requires pinned offline Target and profile 005")
    assert await _passport(tmp_path) == json.loads(OUTPUT.read_bytes())


def test_passport_partitions_the_complete_versioned_review():
    """Verify the complete ID partition in CI without distributing source tables."""
    passport = json.loads(OUTPUT.read_bytes())
    connection = json.loads(SOURCE.read_bytes())
    assert passport["connection_sha256"] == _sha(SOURCE)
    assert passport["review_sha256"] == _sha(MANIFEST)
    assert passport["inputs"] == json.loads(MANIFEST.read_bytes())["inputs"]
    profile = load_component_role_profile(ROOT)
    assert passport["research_profile"] == profile.version
    assert passport["profile_sha256"] == connection["profile_sha256"]
    assert passport["production_admitted"] is False
    assert not any(d.reviews for d in profile.decisions.values())
    assert (
        passport["role_transfers"]
        == connection["projection"]["reviewed_role_targets"]
        == 0
    )
    ids = {k for k, d in profile.decisions.items() if d.stage == "gold"}
    assert len(ids) == passport["gold_projection_checked"] == 9142
    assert (
        sum(d.stage == "silver" for d in profile.decisions.values())
        == passport["silver_only"]
        == 1572
    )
    assert passport["composite_silver_read"] == len(ids) + passport["silver_only"]
    groups = passport["gold_rejections"]
    assert {k: len(v) for k, v in groups.items()} == {
        "channel_priority": 4,
        "projected_subclasses": 25,
    }
    rejected = {k for values in groups.values() for k in values}
    assert len(rejected) == 29 and rejected < ids
    admitted = ids - rejected
    assert len(admitted) == passport["composite_gold_read"] == 9113
    payload = "".join(k + "\n" for k in sorted(admitted)).encode()
    assert hashlib.sha256(payload).hexdigest() == passport["read_ids_sha256"]
    assert (
        set(passport["candidate_replay_rejections"]) == set(REPLAY_FAILURES) < admitted
    )
