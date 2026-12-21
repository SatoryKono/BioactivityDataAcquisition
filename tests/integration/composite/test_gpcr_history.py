"""Historical RF-105 readback. No new assignments or production writes."""

from __future__ import annotations

import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest
from iuphar_target_class.addressed_profile import GOLD_FIELDS, fingerprint
from iuphar_target_class.identity_channels import candidate_business_fields
from iuphar_target_class.reviewed_profile import load_gpcr_profile

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from tests.integration.composite.test_component_role_history import (
    ROOT,
    SUBJECT,
    _gold,
    _index,
    _project,
    _sha,
    _silver,
    _snapshot,
)

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
EVIDENCE = ROOT / "reports/evidence"
OUTPUT = EVIDENCE / "14835/passport.json"
CONNECTION = EVIDENCE / "14834/connection.json"
HISTORY = EVIDENCE / "14832/passport.json"
FIELDS = target_classification_fields_for_version("3.7.0")
GPCR = "G protein-coupled receptors"
PROBES = ("GPCR", GPCR, "Hydrolase", "Nuclear receptor")
PATHS = ("plain", "composite", "silver_reference", "prewrite", "rf103")
MISSING = "absent_target_subgroup"
RUN = "905a18e0-c00d-5a04-af9b-6af60a6a8958"
START = "2026-12-16T15:55:50.712451+00:00"


def _probes(original):
    yield "original", {}
    for label in PROBES:
        labels = json.dumps([label])
        if labels == original:
            yield "remove_original", {"effective_subclasses": "[]"}
        else:
            yield label, {"effective_subclasses": labels}
    yield MISSING, {}


def _check_prewrite(adapter, item, projection, probe):
    result = TargetClassificationResult(item.input_row_id, projection)
    try:
        adapter.verify_candidate_decision(item, result, RUN, START)
    except ValueError as exc:
        expected = (
            "candidate target projection identity mismatch"
            if probe == MISSING
            else "invalid candidate target decision before write"
        )
        assert str(exc) == expected
        return False
    return True


def _check_review(profile, key, row):
    if key not in profile.reviews:
        with pytest.raises(KeyError):
            profile.project(key, row)
        return None
    try:
        result = profile.project(key, {f: row[f] for f in GOLD_FIELDS if f in row})
    except ValueError as exc:
        assert str(exc) == f"unverified RF-103 result for {key}"
        return False
    assert result.readback.l2d_admission == "DENIED"
    assert result.readback.effective_subclasses == "[]"
    return True


def _replay(profile, adapter, original, silver, published):
    key = original["target_id"]
    reference = {f: silver[f] for f in FIELDS}
    assert reference == {f: original[f] for f in FIELDS}
    assert original["target_subgroup"] == published["target_subgroup"]
    item = TargetClassificationInput(
        f"chembl.target:{key}", candidate_business_fields(silver)
    )
    assert set(FIELDS).isdisjoint(item.business_data)
    records = {}
    for probe, patch in _probes(original["effective_subclasses"]):
        row = {**original, **patch}
        short = {**published, **patch}
        if probe == MISSING:
            del row["target_subgroup"], short["target_subgroup"]
        submitted = {f: row[f] for f in FIELDS if f in row}
        passed = (
            valid_effective_subclasses(row),
            valid_projected_effective_subclasses(short),
            valid_effective_subclasses(row, accepted=reference),
            _check_prewrite(adapter, item, submitted, probe),
            _check_review(profile, key, row),
        )
        plain = probe in ("original", MISSING)
        sealed = probe == "original"
        assert passed == (
            plain,
            plain,
            sealed,
            sealed,
            sealed if key in profile.reviews else None,
        ), (key, probe, passed)
        records[probe] = {"submitted": fingerprint(submitted), "paths": passed}
    return records


async def _tables(root):
    prior = json.loads(HISTORY.read_bytes())
    silver = _index(_snapshot("silver").to_pyarrow_table().to_pylist())
    gold = _index(_snapshot("gold").to_pyarrow_table().to_pylist())
    assert len(gold) == 9142 and len(silver) == 10714 and gold.keys() < silver.keys()
    for table in (silver, gold):
        invalid = {k for k, row in table.items() if not valid_effective_subclasses(row)}
        assert sorted(invalid) == prior["gold_rejections"]["projected_subclasses"]
    cols = set(SUBJECT) | set(FIELDS)
    joined = await _silver(root, [{k: r[k] for k in cols} for r in silver.values()])
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    projected = _project(gold.values(), schema)
    actual, rejected = await _gold(root, projected, schema)
    assert rejected == prior["gold_rejections"] and len(actual) == 9113
    for layer, rows in ((gold, actual), (silver, joined)):
        prefix = "chembl.target." if layer is silver else ""
        for key, read in rows.items():
            for field in FIELDS:
                if layer is silver or field in schema.columns:
                    assert read[prefix + field] == layer[key][field], (key, field)
    return silver, gold, actual


def _header():
    prior = json.loads(HISTORY.read_bytes())
    return {
        "issue": 14835,
        "parent": 14620,
        "base": "9d40bf916ed5ac70090a6bb11b67db061c4ca94f",
        "scope": "historical_005_chembl_only",
        "target": "3.7.0",
        "composite": "1.7.0",
        "research_profile": "RF-103/1",
        "inputs": {layer: prior["inputs"][layer] for layer in ("gold", "silver")},
        "history_sha256": _sha(HISTORY),
        "connection_sha256": _sha(CONNECTION),
        "review_sha256": _sha(EVIDENCE / "14833/review.csv"),
        "snapshot_sha256": json.loads(
            (
                ROOT
                / "configs/reference/iuphar/v37-offline-005/profile-offline.template.json"
            ).read_bytes()
        )["snapshot"]["sha256"],
        "source_run": RUN,
        "source_started_at": START,
        "prewrite_input": "candidate_business_fields from Silver v24",
        "production_admitted": False,
        "independent_review": "NOT_RUN",
        "qualification_14635": "NOT_RUN",
        "composite_silver_read": 10714,
        "composite_gold_read": 9113,
        "historical_gold_rejections": prior["gold_rejections"],
        "providers": ["chembl"],
        "paths": list(PATHS),
    }


async def _passport(root):
    report = _header()
    base = load_profile(
        Path(os.environ["RF215_PROFILE"]),
        report["inputs"]["gold"]["profile_sha256"],
        require_acceptance=False,
    )
    adapter = IupharTargetClassificationAdapter(base, table_contract="3.7.0")
    assert adapter.snapshot_manifest_sha256 == report["snapshot_sha256"]
    profile = load_gpcr_profile(ROOT)
    controls = _index(
        json.loads((EVIDENCE / "14833/manifest.json").read_bytes())["controls"]
    )
    silver, gold, published = await _tables(root)
    decisions = {}
    totals = {}
    for key in sorted(profile.reviews.keys() | controls.keys()):
        item = gold[key]
        if key in controls:
            control = controls[key]
            assert item["effective_subclasses"] == control["existing_subclasses"]
            assert item["taxonomy_id"] != gold[control["anchor_id"]]["taxonomy_id"]
            result = {"verdict": "OUTSIDE", "reason": control["control_type"]}
        else:
            review = profile.reviews[key].record
            assert item["effective_subclasses"] == item["iuphar_subclasses"] == "[]"
            assert item["iuphar_target_id"] is None
            result = {
                f: review[f] for f in ("raw", "canonical", "batch", "reason", "review")
            }
            result["verdict"] = review["disposition"]
        checks = _replay(profile, adapter, item, silver[key], published[key])
        for probe, entry in checks.items():
            group = "external" if key in controls else "cohort"
            state = totals.setdefault(group + "/" + probe, Counter())
            state["rows"] += 1
            for name, ok in zip(PATHS, entry["paths"], strict=True):
                if ok is not None:
                    state[name] += int(ok)
        decisions[key] = {
            **result,
            "subgroup": item["target_subgroup"],
            "preserved": item["effective_subclasses"],
            "checks_sha256": fingerprint(checks),
        }
    return {**report, "decisions": decisions, "accepted": totals}


@pytest.mark.asyncio
async def test_physical_history(tmp_path):
    if not any(os.getenv("RF215_" + name) for name in ("GOLD", "SILVER", "PROFILE")):
        pytest.skip("requires pinned Target archive and profile 005")
    assert await _passport(tmp_path) == json.loads(OUTPUT.read_bytes())


def test_historical_gpcr_passport():
    data = json.loads(OUTPUT.read_bytes())
    assert {key: data[key] for key in _header()} == _header()
    profile = load_gpcr_profile(ROOT)
    controls = _index(
        json.loads((EVIDENCE / "14833/manifest.json").read_bytes())["controls"]
    )
    decisions = data["decisions"]
    assert (
        len(decisions) == 88
        and decisions.keys() == profile.reviews.keys() | controls.keys()
    )
    assert len(profile.reviews) == 86 and len(controls) == 2
    for key, decision in decisions.items():
        assert len(bytes.fromhex(decision["checks_sha256"])) == 32
        if key in controls:
            assert decision["verdict"] == "OUTSIDE"
            assert decision["reason"] == controls[key]["control_type"]
            assert decision["preserved"] == controls[key]["existing_subclasses"]
            continue
        review = profile.reviews[key].record
        assert decision["verdict"] == review["disposition"] == "HOLD"
        assert decision["preserved"] == "[]" and decision["subgroup"] is None
        for field in ("batch", "raw", "canonical", "reason", "review"):
            assert decision[field] == review[field]
    assert decisions["CHEMBL4892"]["review"] == "REVIEW_DISAGREEMENT"
    assert decisions["CHEMBL3071"]["subgroup"] == "A"
    assert decisions["CHEMBL4401"]["subgroup"] is None
    totals = {}
    for key, decision in decisions.items():
        cohort = key in profile.reviews
        group = "cohort" if cohort else "external"
        for probe, _ in _probes(decision["preserved"]):
            expected = totals.setdefault(group + "/" + probe, Counter())
            expected["rows"] += 1
            for path in PATHS:
                if cohort or path != "rf103":
                    expected[path] += int(
                        probe == "original"
                        or (probe == MISSING and path in ("plain", "composite"))
                    )
    assert data["accepted"] == totals


def test_all_archived_gpcr_readers_without_delta():
    """The archived slice contains all 32 decision fields, not all RF-103 inputs."""
    raw = (EVIDENCE / "14818/gold-slice.jsonl").read_bytes().replace(b"\r\n", b"\n")
    manifest = json.loads((EVIDENCE / "14818/manifest.json").read_bytes())
    assert sha256(raw).hexdigest() == manifest["evidence_lf_sha256"]["gold-slice.jsonl"]
    gold = _index([json.loads(line) for line in raw.splitlines()])
    profile = load_gpcr_profile(ROOT)
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    records = json.loads(OUTPUT.read_bytes())["decisions"]
    for key in profile.reviews:
        original = gold[key]
        reference = {f: original[f] for f in FIELDS}
        digest_rows = {}
        for probe, patch in _probes(original["effective_subclasses"]):
            row = {**original, **patch}
            if probe == MISSING:
                del row["target_subgroup"]
            short = {k: v for k, v in row.items() if k in schema.columns}
            expected = probe in ("original", MISSING)
            assert valid_effective_subclasses(row) == expected, (key, probe)
            assert valid_projected_effective_subclasses(short) == expected, (key, probe)
            assert valid_effective_subclasses(row, accepted=reference) == (
                probe == "original"
            ), (key, probe)
            submitted = {f: row[f] for f in FIELDS if f in row}
            sealed = probe == "original"
            digest_rows[probe] = {
                "submitted": fingerprint(submitted),
                "paths": (expected, expected, sealed, sealed, sealed),
            }
        assert fingerprint(digest_rows) == records[key]["checks_sha256"], key
