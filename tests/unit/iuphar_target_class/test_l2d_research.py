"""RF-109 research regressions adapted to the published L2D candidate API."""

from __future__ import annotations

import csv
import io
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.composition.runtime_builders.config_access import (
    load_pipeline_config,
    validate_target_write_admission,
)
from bioetl.domain.normalization.target_effective_subclass_scope import L2C_PROFILE
from bioetl.infrastructure.adapters.iuphar import load_profile
from iuphar_target_class.addressed_profile import GOLD_FIELDS, fingerprint
from iuphar_target_class.l2d_candidate import (
    L2D_PROFILE,
    TEMPLATE,
    _INPUTS,
    assemble,
    digest,
    fixture_transition,
    read_pinned,
    recheck_14803_blobs,
    refuse_l2d_operation,
)
from tests.unit.iuphar_target_class import test_l2d_candidate

pytestmark = pytest.mark.unit
bundle = test_l2d_candidate.bundle
_ROOT = Path(__file__).resolve().parents[3]
_MANIFEST = "reports/evidence/14803/input-manifest.json"
_SUMMARY = "reports/evidence/14812/summary.json"


def test_inputs_and_membership_are_pinned() -> None:
    inputs = {name: read_pinned(_ROOT, name, pin) for name, pin in _INPUTS.items()}
    assert len(recheck_14803_blobs(_ROOT)) == 21
    cases = json.loads(inputs[_MANIFEST])["cases"]
    planned = {case["target_id"]: case["packet"] for case in cases}
    assert len(planned) == len(cases) == 979
    result = assemble(_ROOT)
    rows = list(csv.DictReader(io.StringIO(result["decisions.csv"].decode("utf-8"))))
    assert {row["target_id"]: row["packet"] for row in rows} == planned
    assert len(rows) == len(planned)
    assert (
        Counter(planned.values())
        == json.loads(result["summary.json"])["counts"]["packets"]
    )
    assert json.loads(inputs[TEMPLATE.as_posix()])["acceptance"] is None


@pytest.mark.parametrize(
    "name", ["../research.json", "/root", "C:/data", "dir\\name", "x//y", "a/./b", ""]
)
def test_invalid_references_are_rejected_before_opening(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(ValueError, match="escapes"):
        read_pinned(tmp_path, name, "0" * 64)


def test_synthetic_parent_hold_changes_only_the_dependent_hash() -> None:
    before = {name: digest(_ROOT / name) for name in _INPUTS}
    supported = fixture_transition("SUPPORTED")
    held = fixture_transition("HOLD")
    assert supported == fixture_transition("SUPPORTED")
    assert supported["sha256"] != held["sha256"]
    assert supported["target_id"] == held["target_id"]
    assert supported["l2d_admission"] == held["l2d_admission"] == "DENIED"
    assert supported["activation"] == held["activation"] == "EXCLUDED"
    assert {name: digest(_ROOT / name) for name in _INPUTS} == before


@pytest.mark.parametrize("composite", [False, True])
@pytest.mark.parametrize(
    "name,pin", [("l2c.json", L2C_PROFILE), ("l2d.json", L2D_PROFILE)]
)
def test_operational_writer_rejects_offline_profile(
    bundle: Path, composite: bool, name: str, pin: str
) -> None:
    loaded = load_profile(bundle / name, pin, require_acceptance=False)
    assert loaded.acceptance_sha256 is None
    config = load_pipeline_config("chembl_target")
    assert config.target_classification.mode == "enrich"
    with pytest.raises(ValueError, match="operational admission does not match"):
        validate_target_write_admission(
            config,
            loaded,
            composite=("composite/target", "composite/target") if composite else None,
            composite_contract="1.7.0" if composite else None,
        )


def test_complete_research_assembly() -> None:
    source = os.getenv("RF109_GOLD")
    if not source:
        pytest.skip("Set RF109_GOLD to the archived Gold v13 directory")
    from deltalake import DeltaTable

    pin = json.loads((_ROOT / _SUMMARY).read_bytes())["delta"]
    table = DeltaTable(source, version=pin["version"])
    assert table.metadata().id == pin["id"]
    assert [digest(Path(path)) for path in table.file_uris()] == pin[
        "active_files_sha256"
    ]
    raw = table.to_pyarrow_table(columns=list(GOLD_FIELDS)).to_pylist()
    gold = {row["target_id"]: row for row in raw if row["_is_current"]}
    assert len(gold) == len(raw) == 9142
    assert (
        sha256("".join(key + "\n" for key in sorted(gold)).encode()).hexdigest()
        == pin["sorted_ids_sha256"]
    )
    first = assemble(_ROOT)
    assert first == assemble(_ROOT, reverse=True)
    rows = list(csv.DictReader(io.StringIO(first["decisions.csv"].decode("utf-8"))))
    assert len(rows) == len({row["target_id"] for row in rows}) == 979
    for row in rows:
        assert fingerprint(gold[row["target_id"]]) == row["prior_sha256"]
        assert row["l2d_admission"] == "DENIED"
    summary = json.loads(first["summary.json"])
    assert summary["production_admitted"] == summary["writes"] == 0
    assert json.loads(first["rf008-input.json"])["acceptance"] is None


@pytest.mark.parametrize(
    "change",
    [
        "CORRECT_PARENT",
        "CORRECT_SUBCLASS",
        "false_allow",
        "foreign_receipt",
        "rule",
        "omission",
        "snapshot",
        "catalog",
    ],
)
def test_research_pin_rejects_a_single_substitution(
    monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    template_path = TEMPLATE.as_posix()
    path = template_path
    if change == "false_allow":
        path = "reports/evidence/14812/eligibility.csv"
    elif change == "omission":
        path = _MANIFEST
    elif change == "catalog":
        path = "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
    target = _ROOT / path
    original = target.read_bytes()
    if change == "false_allow":
        modified = original.replace(b"DENIED", b"ALLOWED", 1)
    elif change == "catalog":
        modified = original + b"\n"
    else:
        document = json.loads(original)
        if change in {"CORRECT_PARENT", "CORRECT_SUBCLASS"}:
            refuse_l2d_operation(change)
            document["operation"] = change
        elif change == "foreign_receipt":
            document["acceptance"] = {"path": "l2c.json", "sha256": L2C_PROFILE}
        elif change == "rule":
            document["rules_version"] = "unverified"
        elif change == "snapshot":
            document["snapshot"]["sha256"] = "0" * 64
        else:
            document["cases"].pop()
        modified = json.dumps(document).encode("utf-8")
    assert modified != original
    read_bytes = Path.read_bytes

    def substitute(candidate: Path) -> bytes:
        return modified if candidate == target else read_bytes(candidate)

    monkeypatch.setattr(Path, "read_bytes", substitute)
    with pytest.raises(ValueError, match="checksum mismatch"):
        assemble(_ROOT)
