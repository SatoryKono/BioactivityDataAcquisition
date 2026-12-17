"""Portable L2A must change only the reviewed, previously unresolved protein."""

from __future__ import annotations

import csv
import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    L2A_PROFILE,
    L2C_PROFILE,
)
from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION

pytestmark = pytest.mark.unit
_REPO = Path(__file__).resolve().parents[5]
_ROOT = _REPO / "configs/reference/iuphar"
_SOURCES = _ROOT / "2026.3.1/sources"
_BASE = _ROOT / "v37-offline-005"
_NAME = "Signal peptide peptidase-like 2A"
_UNRESOLVED = '["Unresolved enzyme subclass"]'
_HYDROLASE = '["Hydrolase"]'


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Rebuild from tracked sources, with no network and no mutable registry."""
    sink = tmp_path_factory.mktemp("l2a") / "bundle"
    build_snapshot_bundle(
        acquisition=_SOURCES / "acquisition/acquisition.json",
        acquisition_sha256="bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02",
        coverage=_SOURCES / "coverage/coverage.json",
        coverage_sha256="b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e",
        output_dir=sink,
        matching_policy_version=GOLD_FAMILY_POLICY_VERSION,
        reviewed_inputs=_BASE / "reviewed-inputs.json",
        reviewed_inputs_sha256="991552b6d753127a50e5a8d9283b110d8b03a62b617a9af4a5353fd96e1b52b2",
        supplemental_csv_dir=_SOURCES / "reviewed",
        gold_family_approvals=_ROOT / "v37-offline/gold-family-approvals-v3.1.json",
        gold_family_approvals_sha256="516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce",
    )
    for source in (_ROOT / "v37-offline/evidence.json", _BASE / "evidence-005.json"):
        shutil.copyfile(source, sink / source.name)
    for folder, name in (
        (_BASE, "base"),
        (_ROOT / "v37-offline-l2a", "candidate"),
        (_ROOT / "v37-offline-l2c", "joint"),
    ):
        shutil.copyfile(folder / "profile-offline.template.json", sink / f"{name}.json")
    return sink


@pytest.fixture(
    scope="module",
    params=[("candidate.json", L2A_PROFILE), ("joint.json", L2C_PROFILE)],
)
def candidate(
    bundle: Path, request: pytest.FixtureRequest
) -> IupharTargetClassificationAdapter:
    filename, digest = request.param
    profile = load_profile(bundle / filename, digest, require_acceptance=False)
    return IupharTargetClassificationAdapter(profile, table_contract="3.7.0")


def _input() -> dict[str, object]:
    component = {
        "accession": "D3ZNG3",
        "component_description": _NAME,
        "component_id": 17765,
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
    }
    return {
        "target_id": "CHEMBL4105913",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 10116,
        "organism": "Rattus norvegicus",
        "pref_name": _NAME,
        "primary_component_id": 17765,
        "component_ids": "[17765]",
        "component_accessions": '["D3ZNG3"]',
        "component_descriptions": json.dumps([_NAME]),
        "component_types": '["PROTEIN"]',
        "component_relationships": '["SINGLE PROTEIN"]',
        "species_group_flag": False,
        "target_components": json.dumps(component),
        "target_ec_numbers": "unknown",
    }


def _classify(
    adapter: IupharTargetClassificationAdapter, **changes: object
) -> dict[str, object]:
    item = {**_input(), **changes}
    result = adapter.classify_record(
        item, input_row_id="l2a", run_id="test", run_started_at="2026-12-17T00:00:00Z"
    )
    return {**item, **result.projection}


def test_reviewed_proteolysis(candidate, bundle):
    path = bundle / "base.json"
    profile = load_profile(
        path, sha256(path.read_bytes()).hexdigest(), require_acceptance=False
    )
    before = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    )
    after = _classify(candidate)
    assert before["effective_subclasses"] == _UNRESOLVED
    assert after["effective_subclasses"] == _HYDROLASE
    assert {k for k in after if before[k] != after[k]} == {
        "target_class_profile_sha256",
        "target_subclass_evidence",
        "effective_subclasses",
    }
    assert valid_effective_subclasses(after)
    assert (
        {**after, **project_effective_subclass(after)} == after == _classify(candidate)
    )
    evidence = json.loads(after["target_subclass_evidence"])["effective_subclass"]
    assert evidence["reason"] == "reviewed_proteolysis_v1"
    ledger = _REPO / "reports/evidence/target-gold-v13/rf001a-review.csv"
    ref = (
        f"{ledger.name}@sha256:{sha256(ledger.read_bytes()).hexdigest()}#CHEMBL4105913"
    )
    assert ref in evidence["references"]
    with ledger.open(encoding="utf-8-sig", newline="") as stream:
        (decision,) = (
            r for r in csv.DictReader(stream) if r["target_id"] == "CHEMBL4105913"
        )
    assert decision["ai_review"] == "SUPPORTED"
    assert decision["prior_user_proposal"] == "Enzyme / Hydrolase"


def test_no_operational_or_v4_admission(bundle):
    path = bundle / "candidate.json"
    with pytest.raises(ValueError, match="requires an unadmitted profile"):
        load_profile(path, L2A_PROFILE, require_acceptance=True)
    profile = load_profile(path, L2A_PROFILE, require_acceptance=False)
    with pytest.raises(ValueError, match="requires unadmitted V37"):
        IupharTargetClassificationAdapter(profile, table_contract="4.0.0")


@pytest.mark.parametrize(
    "changes",
    [
        {"component_descriptions": '["Invalid"]'},
        {"component_ids": "[17765,17765]"},
        {"component_types": '["RNA"]'},
        {"component_relationships": '["SUBUNIT"]'},
        {"species_group_flag": True},
        {"species_group_flag": None},
        {"taxonomy_id": 9606},
        {"organism": "Homo sapiens"},
        {"pref_name": _NAME + "-binding protein"},
        {"pref_name": "Inactive " + _NAME},
        {"pref_name": "Anti-" + _NAME},
        {"pref_name": _NAME + " inhibitor"},
        {"pref_name": "Pseudoprotease"},
        {"target_id": "CHEMBL5280"},
        {"primary_component_id": 1},
        {"component_accessions": '["P12345"]'},
        {"component_accessions": '["D3ZNG3","P12345"]'},
        {"target_components": None},
        {
            "target_components": json.dumps(
                {
                    **json.loads(str(_input()["target_components"])),
                    "accession": "P12345",
                }
            )
        },
        {"target_type": "PROTEIN COMPLEX"},
        {"target_ec_numbers": "2.1.1.1"},
    ],
)
def test_wrong_scope_or_new_evidence(candidate, changes):
    result = _classify(candidate, **changes)
    assert "reviewed_proteolysis_v1" not in str(result["target_subclass_evidence"])


@pytest.mark.parametrize(
    "changes",
    [
        {"effective_subclasses": '["Ligase"]'},
        {"target_working_subclass": "Hydrolase"},
        {"decision_status": "requires_review"},
        {"conflict_codes": '["another_conflict"]'},
        {"iuphar_target_id": "1"},
        {"local_class": "Transporter"},
        {"target_class_profile_sha256": "0" * 64},
        {"iuphar_subclasses": '["Ligase"]'},
        {"local_subclasses": '["Ligase"]'},
    ],
)
def test_preexisting_decisions_or_conflict_cannot_acquire_review(candidate, changes):
    row = {**_classify(candidate), **changes}
    assert not valid_effective_subclasses(row)
    assert "reviewed_proteolysis_v1" not in str(project_effective_subclass(row))
