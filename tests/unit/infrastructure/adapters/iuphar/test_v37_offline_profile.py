"""Contract tests for the portable V37 research profile and its local evidence."""

from __future__ import annotations

import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5] / "configs/reference/iuphar"
_SOURCES = _ROOT / "2026.3.1/sources"
_CANDIDATE = _ROOT / "v37-offline"
_APPROVALS = "gold-family-approvals-v3.1.json"
_PROFILE = "2d8c773179eba5db2d44f7c88056a4c599bfa7ea92ca2e0ebbef550434b94e58"

_ENZYMES = _ROOT / "v37-offline-0025-enzyme"
_GOLD13 = _ROOT / "v37-offline-0025"
_EXTENSION = _ROOT / "v37-offline-005"
_EXTENSION_PROFILE = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"


@pytest.mark.parametrize(
    ("folder", "digest", "profile_digest"),
    [
        (
            _CANDIDATE,
            "5bfb31189afaaa500927c179951f103fb2ac5492594135e0ec986376b661a756",
            _PROFILE,
        ),
        (
            _EXTENSION,
            "991552b6d753127a50e5a8d9283b110d8b03a62b617a9af4a5353fd96e1b52b2",
            _EXTENSION_PROFILE,
        ),
        (
            _GOLD13,
            "7659eb2b2dd599f26f762825c96bcc19ad1a8357e9ffee1b7d0d4c3ab258e91e",
            "f3d343b48f8f18557d3348f63d69c5cd8b391a68af5031b4fe6d2e5b0c0f5527",
        ),
        (
            _ENZYMES,
            "9b80792cd9afe646b6a34041aa83ab5b3d15b234f46b7c3a2630c2b7692bbdb5",
            "fb7a8ff2e517e7a124343457c7f60610c9daba72400ccf059183d8d2109b20c4",
        ),
    ],
)
def test_rebuild_offline_profile_from_tracked_sources(
    tmp_path: Path, folder: Path, digest: str, profile_digest: str
) -> None:
    sink = tmp_path / "bundle"
    bundle = build_snapshot_bundle(
        acquisition=_SOURCES / "acquisition/acquisition.json",
        acquisition_sha256="bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02",
        coverage=_SOURCES / "coverage/coverage.json",
        coverage_sha256="b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e",
        output_dir=sink,
        matching_policy_version=GOLD_FAMILY_POLICY_VERSION,
        reviewed_inputs=folder / "reviewed-inputs.json",
        reviewed_inputs_sha256=digest,
        supplemental_csv_dir=_SOURCES / "reviewed",
        gold_family_approvals=_CANDIDATE / _APPROVALS,
        gold_family_approvals_sha256="516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce",
    )
    path = sink / "profile-offline.json"
    shutil.copyfile(folder / "profile-offline.template.json", path)
    assert bundle.snapshot_sha256 == json.loads(path.read_bytes())["snapshot"]["sha256"]
    profile = load_profile(path, profile_digest, require_acceptance=False)
    assert profile.acceptance_sha256 is None
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    assert adapter.profile_sha256 == profile_digest
    if folder == _EXTENSION:
        _check_extension_identity(adapter, _EXTENSION / "evidence-005.json")
    if folder == _ENZYMES:
        _check_extension_identity(adapter, _ENZYMES / "evidence-enzymes.json")
        _check_enzyme_scope(adapter)
        _check_complex_i_conflicts(adapter)
    if folder == _GOLD13:
        _check_extension_identity(adapter, _GOLD13 / "evidence-0025.json")
    with pytest.raises(
        ValueError, match="requires executed IUPHAR reference acceptance"
    ):
        load_profile(path, profile_digest, require_acceptance=True)


def test_every_extension_reference_resolves_to_one_matching_decision() -> None:
    raw = (_CANDIDATE / "evidence.json").read_bytes()
    prefix = f"evidence.json@sha256:{sha256(raw).hexdigest()}#"
    decisions = json.loads(raw)
    evidence = {prefix + item["evidence_id"]: item for item in decisions}
    assert len(evidence) == len(decisions) == 644
    assert len({item["target_id"] for item in decisions}) == len(evidence)
    for item in decisions:
        assert item["verdict"] == "CONFIRMED"
        assert item["reviewer"] == "AI review"
        assert item["scope"] == "AI review / offline qualification only"
        assert item["source"] and item["reason"] and item["limitation"]

    registry = json.loads((_CANDIDATE / _APPROVALS).read_bytes())["approved"]
    original = json.loads((_ROOT / "2026.3.1" / _APPROVALS).read_bytes())["approved"]
    assert all(item in registry for item in original)
    for row in registry:
        if row in original:
            continue
        item = evidence.pop(row["reference"])
        for field in ("target_id", "accession", "component_id", "taxon"):
            assert row[field] == item[field]
        assert row["rule_id"] == item["rule"]
        assert row["input_sha256"] == item["prior_review"]["input_sha256"]
        assert row["proposed_class"] == item["approved_class"]
    assert len(evidence) == 628

    reviewed = json.loads((_CANDIDATE / "reviewed-inputs.json").read_bytes())
    for row in reviewed["local_classes"]:
        if not row["review_reference"].startswith("evidence.json@"):
            continue
        item = evidence.pop(row["review_reference"])
        assert row["target_chembl_id"] == item["target_id"]
        assert row["primary_uniprot"] == item["accession"]
        assert row["taxon"] == item["taxon"]
        assert row["effective_class"] == item["approved_class"]
    assert not evidence


def test_offline_extension_keeps_inherited_anchors_and_provider_fields() -> None:
    def registry(folder: Path) -> dict[str, dict[str, str]]:
        data = json.loads((folder / "reviewed-inputs.json").read_bytes())
        entries = data.pop("local_classes")
        baseline = json.loads((_CANDIDATE / "reviewed-inputs.json").read_bytes())
        baseline.pop("local_classes")
        assert data == baseline
        by_target = {x["target_chembl_id"]: x for x in entries}
        assert len(by_target) == len(entries)
        return by_target

    before = registry(_CANDIDATE)
    after = registry(_EXTENSION)
    raw = (_EXTENSION / "evidence-005.json").read_bytes()
    prefix = f"evidence-005.json@sha256:{sha256(raw).hexdigest()}#"
    decisions = json.loads(raw)
    additions = {v["target_id"] for v in decisions}
    assert len(additions) == len(decisions) == 41
    assert set(after) == set(before) | additions
    # Both prior nuclear receptor proposals were rejected by the V37 policy.
    assert additions.intersection(before) == {"CHEMBL3308996", "CHEMBL5069362"}
    for key, entry in before.items():
        if key in additions:
            assert entry["effective_class"] == "Receptor.Nuclear receptor"
            assert after[key]["effective_class"] == "Other Protein Target"
            assert entry["primary_uniprot"] == after[key]["primary_uniprot"]
            assert entry["taxon"] == after[key]["taxon"]
        else:
            assert after[key] == entry
    for item in decisions:
        key = item["target_id"]
        assert item["verdict"] == item["independent_review"] == "CONFIRMED"
        assert item["scope"] == "AI review / offline qualification only"
        assert item["reviewer"] == "AI review"
        assert item["reason"] and item["limitation"] and item["evidence"]
        assert item["source"] in item["sources"]
        assert item["approved_class"] in {"Enzyme", "Other Protein Target"}
        assert item["evidence_id"] == f"V37-005-{key}-v1"
        assert after[key] == {
            "target_chembl_id": key,
            "taxon": item["taxon"],
            "primary_uniprot": item["accession"],
            "effective_class": item["approved_class"],
            "origin": "ortholog" if key == "CHEMBL3600278" else "manual_review",
            "review_reference": prefix + item["evidence_id"],
        }
    assert after["CHEMBL3600278"]["primary_uniprot"] == "P56950"
    assert after["CHEMBL3600278"]["taxon"] == "9615"
    assert after["CHEMBL3600278"]["effective_class"] == "Enzyme"
    # The ovine COX2 ligand change precludes a family-wide COX2 assignment.
    assert additions.isdisjoint({"CHEMBL1250404", "CHEMBL6066916"})


def _check_extension_identity(
    adapter: IupharTargetClassificationAdapter, ledger: Path
) -> None:
    decisions = json.loads(ledger.read_bytes())
    for item in decisions:
        key = item["target_id"]
        accession = item["accession"]
        record = {
            "target_id": key,
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": int(item["taxon"]),
            "organism": item["organism"],
            "pref_name": item["name"]
            if ledger.parent == _GOLD13
            else item["pref_name"],
            "component_accessions": json.dumps([accession]),
        }
        variants = [
            {},
            {"target_id": "CHEMBL9999999999"},
            {"taxonomy_id": 99999999},
            {"component_accessions": None},
            {"component_accessions": json.dumps([accession + "-42"])},
            {"component_accessions": json.dumps([accession, "Q99999"])},
        ]
        batch = tuple(
            TargetClassificationInput(f"target:{key}:{i}", {**record, **overrides})
            for i, overrides in enumerate(variants)
        )
        result = adapter.classify_batch(
            batch, run_id="reviewed-identity", run_started_at="2026-12-17T00:00:00Z"
        )
        if ledger.parent == _GOLD13:
            replay = adapter.classify_batch(
                batch, run_id="reviewed-identity", run_started_at="2026-12-17T00:00:00Z"
            )
            assert replay.results == result.results
            assert result.results[0].projection["decision_status"] == "resolved"
        exact, *controls = result.results
        assert len(controls) == len(variants) - 1
        assert exact.projection["effective_class"] == item["approved_class"]
        assert exact.projection["effective_source"] == "local_rule"
        assert exact.projection["iuphar_class"] is None
        marker = item["evidence_id"].encode()
        assert any(marker in entry.payload for entry in exact.artifacts)
        for control in controls:
            assert all(marker not in entry.payload for entry in control.artifacts)


def test_gold13_research_decisions_are_exhaustive_and_scope_bound() -> None:
    """Only the 15 reviewed keys may differ from the previous local registry."""
    before = json.loads((_EXTENSION / "reviewed-inputs.json").read_bytes())
    after = json.loads((_GOLD13 / "reviewed-inputs.json").read_bytes())
    prior = before.pop("local_classes")
    current = after.pop("local_classes")
    assert before == after
    raw = (_GOLD13 / "evidence-0025.json").read_bytes()
    prefix = f"evidence-0025.json@sha256:{sha256(raw).hexdigest()}#"
    decisions = json.loads(raw)
    reviewed = {row["target_id"]: row for row in decisions}
    assert len(reviewed) == len(decisions) == 15
    old = {row["target_chembl_id"]: row for row in prior}
    new = {row["target_chembl_id"]: row for row in current}
    assert len(new) == len(current)
    assert set(new) == set(old) | set(reviewed)
    assert set(reviewed) & set(old) == {"CHEMBL4096", "CHEMBL4296006"}
    for key, row in old.items():
        if key in reviewed:
            assert row["effective_class"] == "Receptor.Nuclear receptor"
            assert new[key]["primary_uniprot"] == row["primary_uniprot"]
            assert new[key]["taxon"] == row["taxon"]
        else:
            assert new[key] == row
    # Conflicting assay identities and unresolved catalytic roles stay on hold.
    assert not {"Q30155", "P17096", "Q3ZCQ8", "O78750", "Q99719"} & {
        row["accession"] for row in decisions
    }
    for key, item in reviewed.items():
        assert item["verdict"] == "CONFIRMED"
        assert item["assessment"] == "AI review"
        assert item["independent"].startswith("AI review / ")
        assert item["approval"] == "research_only_no_human_approval"
        assert item["source"] and item["reason"] and item["limitation"]
        assert item["evidence_id"] == f"{item['rule']}-{key}"
        assert len(item["sequence_sha256"]) == 64
        ortholog = item["accession"] in {"Q56D22", "Q6QHH1"}
        expected_class = "Enzyme" if ortholog else "Other Protein Target"
        assert item["approved_class"] == expected_class
        assert new[key] == {
            "target_chembl_id": key,
            "primary_uniprot": item["accession"],
            "taxon": item["taxon"],
            "origin": "ortholog" if ortholog else "manual_review",
            "effective_class": expected_class,
            "review_reference": prefix + item["evidence_id"],
        }


def test_enzyme_review_only_extends_the_six_scoped_identities() -> None:
    before = json.loads((_GOLD13 / "reviewed-inputs.json").read_bytes())
    after = json.loads((_ENZYMES / "reviewed-inputs.json").read_bytes())
    prior = before.pop("local_classes")
    current = after.pop("local_classes")
    assert before == after
    old = {row["target_chembl_id"]: row for row in prior}
    new = {row["target_chembl_id"]: row for row in current}
    assert len(new) == len(current) == len(prior) + 6
    assert old.items() <= new.items()
    raw = (_ENZYMES / "evidence-enzymes.json").read_bytes()
    prefix = f"evidence-enzymes.json@sha256:{sha256(raw).hexdigest()}#"
    expected = {
        "CHEMBL2112": ("9913", "P03892", "454"),
        "CHEMBL4498": ("9913", "P03898", "2815"),
        "CHEMBL4499": ("9606", "P03905", "2816"),
        "CHEMBL6066946": ("9606", "P19404", "7404"),
        "CHEMBL4295842": ("9606", "Q3ZCQ8", "18261"),
        "CHEMBL5724678": ("9606", "P17096", "23069"),
    }
    entries = json.loads(raw)
    assert len(entries) == 6
    assert set(new) - set(old) == {row["target_id"] for row in entries} == set(expected)
    for item in entries:
        key = item["target_id"]
        assert (item["taxon"], item["accession"], item["component_id"]) == expected[key]
        assert item["approved_class"] == "Enzyme"
        assert item["assessment"] == "AI review"
        assert item["approval"] == "research_only_no_human_approval"
        assert item["verdict"] == "CONFIRMED"
        assert item["source"] and item["reason"] and item["limitation"]
        assert item["evidence_id"] == f"{item['rule']}-{key}"
        if item["accession"] in {"P17096", "Q3ZCQ8"}:
            assert item["rule"] == "V37-CATALYSIS-IDA-v1"
            assert item["pmid"] in {"15044455", "19465398"}
            assert item["assay_go"] and "complex_ec" not in item
        else:
            assert item["rule"] == "V37-CI-CORE-v1"
            assert item["complex_ec"] == "7.1.1.2"
            assert item["chembl_classes"] == [10]
            assert item["pdb"] in {"5LDW", "5XTD"} and item["chain"]
        assert new[key] == {
            "target_chembl_id": key,
            "primary_uniprot": item["accession"],
            "taxon": item["taxon"],
            "origin": "manual_review",
            "effective_class": "Enzyme",
            "review_reference": prefix + item["evidence_id"],
        }


def _check_enzyme_scope(adapter: IupharTargetClassificationAdapter) -> None:
    """Names and kinase-like annotations alone must not activate the enzyme rules."""
    controls = (
        (
            "CHEMBL4105789",
            "A4QPH2",
            "Putative phosphatidylinositol 4-kinase alpha-like protein P2",
        ),
        ("CHEMBL9999999999", "Q99999", "NADH-ubiquinone oxidoreductase chain 4"),
        ("CHEMBL9999999998", "Q99998", "NADH dehydrogenase assembly factor"),
        ("CHEMBL9999999997", "Q99997", "Phosphatidylinositol 4-kinase inhibitor"),
    )
    batch = tuple(
        TargetClassificationInput(
            key,
            {
                "target_id": key,
                "target_type": "SINGLE PROTEIN",
                "taxonomy_id": 9606,
                "organism": "Homo sapiens",
                "pref_name": name,
                "component_accessions": json.dumps([accession]),
            },
        )
        for key, accession, name in controls
    )
    result = adapter.classify_batch(
        batch, run_id="enzyme-scope", run_started_at="2026-12-17T00:00:00Z"
    )
    assert result.results[0].projection["effective_class"] is None
    for row in result.results:
        assert all(b"evidence-enzymes.json" not in e.payload for e in row.artifacts)


def _check_complex_i_conflicts(adapter: IupharTargetClassificationAdapter) -> None:
    # Supply a bound ChEMBL EC just as in Silver. A bare target_ec_numbers
    # string lacks its component identity and would miss the conflict path.
    for entry in json.loads((_ENZYMES / "evidence-enzymes.json").read_bytes()):
        if entry["rule"] != "V37-CI-CORE-v1":
            continue
        component = {
            "accession": entry["accession"],
            "component_id": int(entry["component_id"]),
            "component_type": "PROTEIN",
            "component_description": entry["pref_name"],
            "relationship": "SINGLE PROTEIN",
            "target_component_synonyms": [
                {"component_synonym": "7.1.1.2", "syn_type": "EC_NUMBER"}
            ],
        }
        record = {
            "target_id": entry["target_id"],
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": int(entry["taxon"]),
            "organism": entry["organism"],
            "pref_name": entry["pref_name"],
            "component_accessions": json.dumps([entry["accession"]]),
            "primary_component_id": int(entry["component_id"]),
            "target_ec_numbers": "7.1.1.2",
            "target_components": json.dumps(component),
        }
        result = (
            adapter.classify_batch(
                (TargetClassificationInput(entry["target_id"], record),),
                run_id="complex-i",
                run_started_at="2026-12-17T00:00:00Z",
            )
            .results[0]
            .projection
        )
        assert result["effective_class"] == result["local_class"] == "Enzyme"
        assert result["effective_source"] == "local_rule"
        assert result["iuphar_class"] is None
        assert result["decision_status"] == "requires_review"
        assert result["ec_assignment_status"] == "conflicting_activity_name"
        assert "conflicting_activity_name" in json.loads(result["conflict_codes"])
