"""End-to-end binding of candidate configuration, references and storage paths."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_candidate_policy import (
    select_working_subclass,
    BASELINES,
    CandidatePolicy,
)
from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
    validate_target_write_admission,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
    assert_target_table_compatibility,
)
from bioetl.infrastructure.config.target_candidate_admission import (
    load_candidate_policy,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_qualification_destinations,
)

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[4]
_REF = _ROOT / "configs/reference/iuphar"
_POLICY = _REF / "candidate-v4/admission-v1.json"
_ACTIVE = _REF / "operational-admission.json"
_EVIDENCE = _ROOT / "reports/evidence"


@pytest.fixture(scope="module")
def active():
    config = load_pipeline_config_from_root(
        "chembl_target", configs_root=_ROOT / "configs"
    )
    params = config.target_classification
    assert params.table_contract == "3.7.0"
    profile = load_profile(
        _ROOT / params.snapshot_manifest, params.snapshot_manifest_sha256
    )
    return config, profile


def test_candidate_and_operational_admission_are_disjoint(tmp_path, active):
    config, profile = active
    validate_target_write_admission(config, profile, path=_ACTIVE)
    selected = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"table_contract": "4.0.0"}
            )
        }
    )
    IupharTargetClassificationAdapter(profile, table_contract="4.0.0")
    with pytest.raises(ValueError, match="isolated qualification"):
        validate_target_write_admission(selected, profile, path=_ACTIVE)
    root = tmp_path / "reports/local/candidate"
    root.mkdir(parents=True)
    target = (root / "silver/chembl/target", root / "gold/chembl/target")
    comp = (root / "silver/composite/target", root / "gold/composite/target")
    names = ("composite/target", "composite/target")
    with pytest.raises(ValueError, match="isolated qualification"):
        assert_target_table_compatibility(
            silver_path=target[0],
            gold_path=target[1],
            mode="enrich",
            table_contract="4.0.0",
        )
    with pytest.raises(ValueError, match="isolated qualification"):
        assert_composite_target_table_compatibility(
            silver_path=comp[0], gold_path=comp[1], gold_contract_version="2.0.0"
        )
    with isolated_target_qualification_destinations(
        workspace=tmp_path, rehearsal_root=root, standalone=target, composite=comp
    ):
        validate_target_write_admission(selected, profile, path=_ACTIVE)
        validate_target_write_admission(
            selected, profile, path=_ACTIVE, composite=names, composite_contract="2.0.0"
        )
        with pytest.raises(ValueError, match="qualification contract"):
            validate_target_write_admission(
                selected,
                profile,
                path=_ACTIVE,
                composite=names,
                composite_contract="1.7.0",
            )
        with pytest.raises(ValueError, match="contract"):
            validate_target_write_admission(config, profile, path=_ACTIVE)
        with pytest.raises(ValueError, match="verified IUPHAR profile receipt"):
            validate_target_write_admission(
                selected, replace(profile, acceptance_sha256=None), path=_ACTIVE
            )
        with pytest.raises(ValueError, match="source receipt"):
            validate_target_write_admission(
                selected, replace(profile, acceptance_sha256="e" * 64), path=_ACTIVE
            )
        with pytest.raises(ValueError, match="Missing target"):
            validate_target_write_admission(
                selected, profile, path=tmp_path / "admission.json"
            )
        assert_target_table_compatibility(
            silver_path=target[0],
            gold_path=target[1],
            mode="enrich",
            table_contract="4.0.0",
        )
        assert_composite_target_table_compatibility(
            silver_path=comp[0], gold_path=comp[1], gold_contract_version="2.0.0"
        )
        with pytest.raises(ValueError, match="bound pair"):
            assert_target_table_compatibility(
                silver_path=comp[0],
                gold_path=comp[1],
                mode="enrich",
                table_contract="4.0.0",
            )
    validate_target_write_admission(config, profile, path=_ACTIVE)


def test_pins_cannot_be_replaced_by_editing_the_reference(active, tmp_path):
    _, profile = active
    raw = _POLICY.read_bytes().replace(b"\r\n", b"\n")
    assert CandidatePolicy(raw.replace(b"\n", b"\r\n")) == load_candidate_policy(
        _REF, profile
    )
    folder = tmp_path / "candidate-v4"
    folder.mkdir()
    (folder / _POLICY.name).write_bytes(raw.replace(b"Hydrolase", b"Transferase"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_candidate_policy(tmp_path, profile)


def _rows(name):
    with (_EVIDENCE / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_reference_reproduces_all_votes_and_donor_sets():
    doc = json.loads(_POLICY.read_bytes())
    for name, digest in doc["inputs"].items():
        assert (
            hashlib.sha256(
                (_EVIDENCE / name).read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            == digest
        )
    passport = json.loads((_EVIDENCE / "15101/passport.json").read_bytes())
    assert {
        k: (v["delta_id"], v["version"]) for k, v in passport["tables"].items()
    } == {k: (v, 0) for k, v in BASELINES.items()}
    gold = _rows("15101/regression.csv")
    assignments = _rows("15051/assignments.csv")
    owner = _rows("14782/decisions-979.csv")
    assert {(r["parent"], r["approved_label"]) for r in owner} == CandidatePolicy(
        _POLICY.read_bytes()
    ).vocabulary
    source = json.loads((_EVIDENCE / "15051/passport.json").read_bytes())["donor_modes"]
    for parent, mode in doc["donor_modes"].items():
        if parent == "Other Protein Target":
            donors = [
                (r["target_id"], r["subclass"])
                for r in assignments
                if r["parent"] == parent and r["step"] in set("123456")
            ]
        else:
            donors = [
                (r["target_id"], r["subclass_before"])
                for r in gold
                if r["class_before"] == parent and r["status"] == "PRESERVED"
            ]
        assert len(donors) == len(dict(donors)) == mode["n"]
        data = "".join(f"{key}\t{label}\n" for key, label in sorted(donors)).encode()
        assert hashlib.sha256(data).hexdigest() == mode["donors_sha256"]
        counts = Counter(label for _, label in donors)
        winner = min(counts, key=lambda label: (-counts[label], label))
        assert (winner, counts[winner]) == (mode["label"], mode["votes"])
        assert source[parent].items() <= mode.items()


@pytest.mark.parametrize("size", [1, 100, 1000, 9142])
def test_mode_lookup_is_stable_for_reordered_batches_and_replay(size):
    rows = [r for r in _rows("15051/assignments.csv") if r["step"] == "7"]
    expected = {r["target_id"]: (r["subclass"], "step_7") for r in rows}
    assert len(expected) == 1694
    for run in (rows, rows[::-1]):
        policy = CandidatePolicy(_POLICY.read_bytes())
        actual = {}
        for i in range(0, len(run), size):
            for row in run[i : i + size]:
                actual[row["target_id"]] = select_working_subclass(
                    policy, row["parent"], (), composite=False
                )
        assert actual == expected


def test_v36_write_needs_profile_and_isolated_binding(
    tmp_path: Path, active: tuple[PipelineYamlConfig, LoadedIupharProfile]
) -> None:
    from bioetl.infrastructure.storage.target_classification_guard import (
        isolated_target_v36_destinations,
    )

    config, profile = active
    v36 = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"table_contract": "3.6.0"}
            )
        }
    )
    root = tmp_path / "reports/local/v36"
    root.mkdir(parents=True)
    missing = tmp_path / "missing-admission.json"
    with pytest.raises(ValueError, match="requires a loaded profile"):
        validate_target_write_admission(v36, None, path=missing)
    with pytest.raises(ValueError, match="isolated target destination binding"):
        validate_target_write_admission(v36, profile, path=missing)
    with isolated_target_v36_destinations(
        workspace=tmp_path,
        rehearsal_root=root,
        standalone=(root / "silver/chembl/target", root / "gold/chembl/target"),
    ):
        validate_target_write_admission(v36, profile, path=missing)


@pytest.mark.parametrize("version", [True, "1", 2])
def test_operational_admission_requires_integer_schema_one(
    tmp_path: Path,
    active: tuple[PipelineYamlConfig, LoadedIupharProfile],
    version: object,
) -> None:
    config, profile = active
    path = tmp_path / "admission.json"
    path.write_text(
        json.dumps(
            {
                "artifact": "bioetl_iuphar_operational_admission",
                "schema_version": version,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid IUPHAR operational admission schema"):
        validate_target_write_admission(config, profile, path=path)
