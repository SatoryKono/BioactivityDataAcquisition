"""Exact local family projection using the unadmitted ChEMBL 37 profile."""

from __future__ import annotations

import csv
import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    L2B_PROFILE,
    L2C_PROFILE,
)
from bioetl.domain.normalization.target_subclass_provenance import (
    SPECIES_GROUP_COMPONENTS,
    REVIEWED_ENTRY_VERSIONS,
)
from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION
from iuphar_target_class.other_protein_groups import reviewed_other_group
from iuphar_target_class.other_protein_review import REVIEWED_PROTEINS

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[5]
_CONFIG = _ROOT / "configs/reference/iuphar"
_SOURCES = _CONFIG / "2026.3.1/sources"
_BASE = _CONFIG / "v37-offline-005"
_LEDGER = _ROOT / "reports/evidence/target-gold-v13/rf001b-review.csv"
_WHEN = "2026-12-17T00:00:00Z"


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Reconstruct the shared V37 snapshot and load the immutable profiles."""
    sink = tmp_path_factory.mktemp("l2b") / "bundle"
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
        gold_family_approvals=_CONFIG / "v37-offline/gold-family-approvals-v3.1.json",
        gold_family_approvals_sha256="516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce",
    )
    for src in (_BASE / "evidence-005.json", _CONFIG / "v37-offline/evidence.json"):
        shutil.copyfile(src, sink / src.name)
    for folder, file in (
        (_BASE, "base.json"),
        (_CONFIG / "v37-offline-l2a", "l2a.json"),
        (_CONFIG / "v37-offline-l2b", "l2b.json"),
        (_CONFIG / "v37-offline-l2c", "l2c.json"),
    ):
        shutil.copyfile(folder / "profile-offline.template.json", sink / file)
    return sink


@pytest.fixture(
    scope="module", params=[("l2b.json", L2B_PROFILE), ("l2c.json", L2C_PROFILE)]
)
def candidate(bundle, request):
    filename, digest = request.param
    profile = load_profile(bundle / filename, digest, require_acceptance=False)
    return IupharTargetClassificationAdapter(profile, table_contract="3.7.0")


@pytest.mark.parametrize(
    ("filename", "digest"), [("l2b.json", L2B_PROFILE), ("l2c.json", L2C_PROFILE)]
)
def test_family_profiles_are_research_only(bundle, filename, digest):
    path = bundle / filename
    with pytest.raises(
        ValueError, match="effective-class candidate requires an unadmitted profile"
    ):
        load_profile(path, digest, require_acceptance=True)
    profile = load_profile(path, digest, require_acceptance=False)
    assert profile.acceptance_sha256 is None
    with pytest.raises(ValueError, match="unadmitted V37"):
        IupharTargetClassificationAdapter(profile, table_contract="4.0.0")


def _input(target: str) -> tuple[dict[str, object], str]:
    with _LEDGER.open(encoding="utf-8-sig", newline="") as stream:
        record = next(r for r in csv.DictReader(stream) if r["target_id"] == target)
    name = record["name"]
    form = name.removesuffix(" 1") if target == "CHEMBL5045" else name
    component = {
        "accession": record["uniprot"],
        "component_description": form,
        "component_id": int(record["component_id"]),
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
    }
    return {
        "target_id": target,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": int(record["taxon"]),
        "organism": record["organism"],
        "pref_name": name,
        "primary_component_id": component["component_id"],
        "component_ids": json.dumps([component["component_id"]]),
        "component_accessions": json.dumps([component["accession"]]),
        "component_descriptions": json.dumps([form]),
        "component_types": '["PROTEIN"]',
        "component_relationships": '["SINGLE PROTEIN"]',
        "species_group_flag": False,
        "target_components": json.dumps(component),
        "target_ec_numbers": "unknown",
    }, record["prior_user_proposal"]


def _classify(adapter, item):
    result = adapter.classify_record(
        item, input_row_id="opt", run_id="case", run_started_at=_WHEN
    )
    adapter.verify_candidate_decision(
        TargetClassificationInput("opt", item), result, "case", _WHEN
    )
    return {**item, **result.projection}


@pytest.mark.parametrize(
    "target",
    ["CHEMBL1250349", "CHEMBL2311237", "CHEMBL4630804", "CHEMBL4680035", "CHEMBL5045"],
)
@pytest.mark.parametrize("control", ["base.json", "l2a.json"])
def test_only_scoped_local_proposals_project(bundle, candidate, target, control):
    item, label = _input(target)
    path = bundle / control
    profile = load_profile(
        path, sha256(path.read_bytes()).hexdigest(), require_acceptance=False
    )
    old = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.7.0"), item
    )
    new = _classify(candidate, item)
    assert old["effective_subclasses"] == "[]"
    assert json.loads(new["effective_subclasses"]) == [label]
    assert {k for k in new if new[k] != old[k]} == {
        "effective_subclasses",
        "target_subclass_evidence",
        "target_class_profile_sha256",
    }
    assert valid_effective_subclasses(new)
    assert (
        {**new, **project_effective_subclass(new)} == new == _classify(candidate, item)
    )
    proof = json.loads(new["target_subclass_evidence"])["effective_subclass"]
    assert proof["reason"] == "reviewed_other_protein_family_v1"
    assert (
        f"rf001b-review.csv@sha256:{sha256(_LEDGER.read_bytes()).hexdigest()}#{target}"
        in proof["references"]
    )


@pytest.fixture(scope="module")
def hmgb1(candidate):
    return _classify(candidate, _input("CHEMBL2311237")[0])


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("target_id", "CHEMBL4630804"),
        ("taxonomy_id", 10116),
        ("species_group_flag", True),
        ("organism", "Rattus norvegicus"),
        ("component_accessions", '["P07155"]'),
        ("component_accessions", '["P63159"]'),
        ("component_accessions", '["P63158","P63159"]'),
        ("component_ids", "[7223,7224]"),
        ("target_type", "PROTEIN COMPLEX"),
        ("component_types", '["DNA"]'),
        ("component_relationships", '["AUXILIARY"]'),
        ("target_components", "{}"),
        ("primary_component_id", None),
        ("component_descriptions", "[]"),
        ("pref_name", "High mobility group protein B1-binding protein"),
        ("conflict_codes", '["direct_local_conflict"]'),
        ("decision_status", "requires_review"),
        ("iuphar_family_ids", '["1098","949"]'),
        ("iuphar_subclasses", '["Other protein targets"]'),
        ("iuphar_target_id", "3279"),
        ("target_class_profile_sha256", "0" * 64),
        ("target_working_subclass", "Cyclins"),
        ("target_subclass_status", "conflicting"),
        ("target_subgroup", "unverified"),
        ("ec_evidence", None),
        ("effective_subclasses", '["Cyclins"]'),
    ],
)
def test_reject_changed_identity_and_stale_projection(hmgb1, key, replacement):
    row = {**hmgb1, key: replacement}
    assert "effective_subclasses" not in project_effective_subclass(row)
    assert not valid_effective_subclasses(row)
    original = json.loads(hmgb1["target_subclass_evidence"])
    original.pop("effective_subclass")
    raw = {
        **hmgb1,
        "effective_subclasses": "[]",
        "target_subclass_evidence": json.dumps(original),
        key: replacement,
    }
    assert "effective_subclasses" not in project_effective_subclass(raw)


def test_no_implicit_promotion_or_forged_provenance(hmgb1):
    evidence = json.loads(hmgb1["target_subclass_evidence"])
    evidence["effective_subclass"]["references"] = []
    forged = {**hmgb1, "target_subclass_evidence": json.dumps(evidence)}
    assert not valid_effective_subclasses(forged)
    assert "effective_subclasses" not in project_effective_subclass(forged)
    evidence.pop("effective_subclass")
    assert not valid_effective_subclasses(
        {**hmgb1, "target_subclass_evidence": json.dumps(evidence)}
    )


@pytest.mark.parametrize(
    "target",
    [
        "CHEMBL2108",
        "CHEMBL2120",
        "CHEMBL2139",
        "CHEMBL2157",
        "CHEMBL2165",
        "CHEMBL2582",
    ],
)
def test_existing_working_groups_are_not_promoted(target):
    # Exercise projection given the RF-001b parent. Reproducing the upstream
    # parent fingerprint requires the complete GO input in the Gold replay.
    item, proposal = _input(target)
    assert not proposal
    with _LEDGER.open(encoding="utf-8-sig", newline="") as stream:
        source = next(r for r in csv.DictReader(stream) if r["target_id"] == target)
    assert source["ai_review"] == "CHECK_PROJECTION"
    scope = {
        "target_id": target,
        "taxon": source["taxon"],
        "accession": source["uniprot"],
        "entity": item["target_type"],
        "component_id": source["component_id"],
        "profile_sha256": L2B_PROFILE,
    }
    reviewed = reviewed_other_group(
        item, scope, {"status": "unassigned"}, source["parent"]
    )
    assert reviewed is not None
    label, facts = reviewed
    assert label == source["gold_working_subclass"]
    row = {
        **item,
        "target_class_profile_sha256": L2B_PROFILE,
        "effective_class": source["parent"],
        "target_subclass_status": source["gold_status"],
        "target_working_subclass": label,
        "target_subclass_evidence": json.dumps({**scope, **facts}),
        "effective_subclasses": source["gold_effective_subclasses"],
    }
    assert "effective_subclasses" not in project_effective_subclass(row)
    assert json.loads(row["effective_subclasses"]) == []


@pytest.mark.parametrize(
    ("target", "field", "value"),
    [
        ("CHEMBL1250349", "pref_name", "Myc-nick"),
        ("CHEMBL4680035", "component_accessions", '["P70282"]'),
        ("CHEMBL4680035", "pref_name", "TEAD3"),
        ("CHEMBL4630804", "target_type", "PROTEIN FAMILY"),
        (
            "CHEMBL5045",
            "component_descriptions",
            '["Signal transducer and activator of transcription 1"]',
        ),
    ],
)
def test_no_inference_from_a_related_form(candidate, target, field, value):
    item, _ = _input(target)
    projected = _classify(candidate, item)
    assert not valid_effective_subclasses({**projected, field: value})


@pytest.mark.parametrize(
    ("target", "peer"),
    [
        ("CHEMBL1250348", "CHEMBL1250349"),
        ("CHEMBL4105894", "CHEMBL1250349"),
        ("CHEMBL1667670", "CHEMBL5045"),
        ("CHEMBL1795085", "CHEMBL4630804"),
        ("CHEMBL2311236", "CHEMBL2311237"),
        ("CHEMBL4295828", "CHEMBL4680035"),
    ],
)
def test_same_name_other_species_retains_official_membership(candidate, target, peer):
    item, proposal = _input(target)
    approved, label = _input(peer)
    assert not proposal and label
    assert item["pref_name"] == approved["pref_name"]
    assert item["taxonomy_id"] != approved["taxonomy_id"]
    assert item["component_accessions"] != approved["component_accessions"]
    row = _classify(candidate, item)
    with _LEDGER.open(encoding="utf-8-sig", newline="") as stream:
        source = next(r for r in csv.DictReader(stream) if r["target_id"] == target)
    assert str(row["iuphar_target_id"]) == source["raw_target"]
    assert json.loads(row["iuphar_family_ids"]) == [source["raw_node"]]
    assert row["target_subclass_status"] == "official"
    assert row["target_working_subclass"] == "Other protein targets"
    assert row["effective_subclasses"] == '["Other protein targets"]'
    assert valid_effective_subclasses(row)
    assert not valid_effective_subclasses(
        {**row, "effective_subclasses": json.dumps([label])}
    )
    assert not valid_effective_subclasses({**row, "effective_subclasses": "[]"})


@pytest.mark.parametrize(
    ("target", "label"),
    [
        ("CHEMBL1075142", "Basic helix-loop-helix (BHLH) TFs"),
        ("CHEMBL6196076", "Annexins"),
        ("CHEMBL6103", "Zinc finger TFs"),
    ],
)
def test_unreviewed_row_cannot_acquire_a_label_without_a_decision(
    candidate, target, label
):
    item, proposal = _input(target)
    assert not proposal
    row = _classify(candidate, item)
    assert row["effective_class"] == "Other Protein Target"
    assert row["target_subclass_status"] == "unassigned"
    assert row["effective_subclasses"] == "[]"
    assert valid_effective_subclasses(row)
    assert not valid_effective_subclasses(
        {**row, "effective_subclasses": json.dumps([label])}
    )


def test_joint_candidate_preserves_separate_control_panel(bundle):
    """Use RF-002 controls only for stability of the already fixed decisions."""
    fixture = _ROOT / "tests/fixtures/iuphar/target-classification-rf002/business.jsonl"
    rows = [
        json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()
    ]
    ids = {row["target_id"] for row in rows}
    assert len(rows) == len(ids) > 0
    with _LEDGER.open(encoding="utf-8-sig", newline="") as stream:
        reviewed = {
            r["target_id"] for r in csv.DictReader(stream) if r["prior_user_proposal"]
        }
    assert ids.isdisjoint(reviewed | {"CHEMBL4105913"})
    batch = tuple(TargetClassificationInput(r["target_id"], r) for r in rows)
    baseline = bundle / "base.json"
    previous = _control_projection(
        baseline, sha256(baseline.read_bytes()).hexdigest(), batch
    )
    assert previous.keys() == ids
    assert _control_projection(bundle / "l2c.json", L2C_PROFILE, batch) == previous


def _control_projection(path, digest, batch):
    profile = load_profile(path, digest, require_acceptance=False)
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    result = adapter.classify_batch(batch, run_id="controls", run_started_at=_WHEN)
    observed = {}
    for item, row in zip(batch, result.results, strict=True):
        assert item.input_row_id == row.input_row_id
        fields = dict(row.projection)
        evidence = json.loads(fields.pop("target_subclass_evidence"))
        assert (
            fields.pop("target_class_profile_sha256")
            == evidence.pop("profile_sha256")
            == digest
        )
        observed[row.input_row_id] = (fields, evidence)
    return observed


@pytest.mark.parametrize("target", ["CHEMBL1785", "CHEMBL1075094"])
def test_subclass_provenance_is_checked_without_accepted(candidate, target):
    if target == "CHEMBL1785":
        controls = (
            _ROOT / "tests/fixtures/iuphar/target-classification-rf002/business.jsonl"
        )
        item = next(
            row
            for row in map(json.loads, controls.read_text("utf-8").splitlines())
            if row["target_id"] == target
        )
    else:
        item, _ = _input(target)
    row = _classify(candidate, item)
    compact = {k: v for k, v in row.items() if k not in item or k == "target_id"}
    original = json.loads(row["target_subclass_evidence"])
    assert valid_effective_subclasses(row)
    assert valid_projected_effective_subclasses(compact)
    without_version = compact.copy()
    del without_version["effective_subclass_projection_version"]
    assert not valid_projected_effective_subclasses(without_version)
    for key, replacement in (
        ("component_id", "99999999"),
        ("component_id", None),
        ("accession", None),
        ("accession", "Q00001"),
        ("release", "2020.1.1"),
        ("snapshot_id", "gtopdb:2026.3.1:" + "0" * 64),
        ("rule_version", "target-subclass-9.9.9"),
    ):
        changed = serialize_json_canonical({**original, key: replacement})
        assert not valid_effective_subclasses(
            {**row, "target_subclass_evidence": changed}
        ), key
        assert not valid_projected_effective_subclasses(
            {**compact, "target_subclass_evidence": changed}
        ), key
    assert json.loads(row["target_subclass_evidence"]) == original


def test_reviewed_release_and_species_group_scope_match_sources():
    assert REVIEWED_ENTRY_VERSIONS == {
        key: review.entry_version for key, review in REVIEWED_PROTEINS.items()
    }
    groups = {}
    for path in (_ROOT / "reports/evidence/14830").glob("batch-*.csv"):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["flags"] == "ec_unbound|species_group":
                    groups[row["target_id"]] = (
                        row["component_id"],
                        row["accession"],
                        row["taxon"],
                    )
    assert len(groups) == 18
    assert SPECIES_GROUP_COMPONENTS == groups


def test_compact_species_group_without_ec_accession(candidate):
    # Gold v13, component 7860. EC cannot bind an accession at genus level.
    name = "1,3-beta-glucan synthase"
    component = {
        "accession": "Q4WLT4",
        "component_description": name,
        "component_id": 7860,
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "target_component_synonyms": [
            {"component_synonym": "2.4.1.34", "syn_type": "EC_NUMBER"}
        ],
    }
    item = {
        "target_id": "CHEMBL2364674",
        "target_type": "SINGLE PROTEIN",
        "pref_name": name,
        "organism": "Aspergillus",
        "taxonomy_id": 5052,
        "primary_component_id": 7860,
        "component_ids": "[7860]",
        "component_accessions": '["Q4WLT4"]',
        "component_descriptions": json.dumps([name]),
        "component_types": '["PROTEIN"]',
        "component_relationships": '["SINGLE PROTEIN"]',
        "species_group_flag": True,
        "target_ec_numbers": "2.4.1.34",
        "target_components": json.dumps(component),
    }
    row = _classify(candidate, item)
    ec = json.loads(row["ec_evidence"])
    assert ec["accession"] is None
    assert ec["reason"] == "target_taxon_not_specific"
    compact = {k: v for k, v in row.items() if k not in item or k == "target_id"}
    assert valid_projected_effective_subclasses(compact)
    evidence = json.loads(compact["target_subclass_evidence"])
    assert evidence["accession"] == "Q4WLT4"
    evidence["accession"] = "Q4JEY0"
    compact["target_subclass_evidence"] = serialize_json_canonical(evidence)
    assert not valid_projected_effective_subclasses(compact)
