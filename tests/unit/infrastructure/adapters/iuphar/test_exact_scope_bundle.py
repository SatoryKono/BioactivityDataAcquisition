"""Synthetic bundle contract fixtures; these are not biological acceptance evidence."""

import csv
import io
import json
from dataclasses import replace

import pytest

from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
    acceptance_contract,
    validate_adapter_compatibility,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
)
from iuphar_target_class.reference_annotations import resolve_reference_projection
from tests.helpers.iuphar_snapshot import (
    synthetic_reference_receipt,
    synthetic_snapshot_bundle,
    write_fixture_json,
)


def _csv(header, fields):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerow(fields)
    return stream.getvalue().encode()


def _fixture(tmp_path):
    root, base = synthetic_snapshot_bundle(tmp_path)
    snapshot = json.loads((root / "snapshot.json").read_bytes())
    sources = {
        "_IUPHAR_target.csv": _csv(
            TARGET_HEADER,
            {
                "target_id": "1",
                "gene_name": "GENE1",
                "Type_name": "enzyme",
                "type_index": "2",
            },
        ),
        "_IUPHAR_family.csv": _csv(
            FAMILY_HEADER,
            {
                "family_id": "1",
                "family_name": "synthetic family",
                "target_id": "1",
                "parent_family_id": "2",
            },
        ),
    }
    refs = {}
    for name, raw in sources.items():
        (root / name).write_bytes(raw)
        refs[name] = {"path": name, "sha256": sha256(raw)}
    provenance = {
        "source": "_IUPHAR_family.csv",
        "origin_group": "synthetic",
        "source_row": "1",
        "source_hash": refs["_IUPHAR_family.csv"]["sha256"],
        "decision_ref": "synthetic-test-only",
    }
    review = {
        "artifact": "bioetl_iuphar_reviewed_inputs",
        "schema_version": 2,
        "source_sha256": {name: ref["sha256"] for name, ref in refs.items()},
        "limits": {"max_records": 100, "max_candidates": 10},
        "identity_edges": [],
        "family_graph": [],
        "coverage": [],
        "ledger": [],
        "memberships": [
            {
                "target_id": "1",
                "family_id": "1",
                "taxon": "9606",
                "entity": "protein",
                "component": None,
                "provenance": provenance,
            }
        ],
        "type_assertions": [],
    }
    review_hash = write_fixture_json(root / "extended-review.json", review)
    bundle = {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 1,
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_manifest_sha256": base.snapshot_sha256,
        "dictionary_version": "synthetic-v1",
        "sources": refs,
        "reviewed_inputs": {"path": "extended-review.json", "sha256": review_hash},
        "family_names": [
            {"family_id": "1", "name": "synthetic family", "provenance": provenance}
        ],
    }
    bundle_hash = write_fixture_json(root / "reference.json", bundle)
    receipt = synthetic_reference_receipt(base.snapshot_sha256, root=root)
    keys = (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    )
    receipt.update(dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)))
    receipt["reference_bundle_sha256"] = bundle_hash
    shadow_hash = write_fixture_json(root / "shadow-profile.json", {"synthetic": True})
    receipt["shadow_profile_sha256"] = shadow_hash
    receipt["reference_cases_schema_version"] = 3
    receipt["artifact_references"].extend(
        [
            {
                "kind": "reference_bundle",
                "immutable_uri": (root / "reference.json").as_uri(),
                "sha256": bundle_hash,
            },
            {
                "kind": "shadow_profile",
                "immutable_uri": (root / "shadow-profile.json").as_uri(),
                "sha256": shadow_hash,
            },
        ]
    )
    contract = acceptance_contract(2, EXTENDED_PROFILE_VERSIONS)
    receipt["checks"].update(dict.fromkeys(contract.required_checks, "PASS"))
    receipt["capabilities"] = sorted(contract.capabilities)
    receipt_hash = write_fixture_json(root / "v33-receipt.json", receipt)
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 3,
        "snapshot": {"path": "snapshot.json", "sha256": base.snapshot_sha256},
        "reference_bundle": {"path": "reference.json", "sha256": bundle_hash},
        "acceptance": {"path": "v33-receipt.json", "sha256": receipt_hash},
        **dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)),
    }
    return root, bundle, profile, receipt


def _load(root, profile, *, required=True):
    digest = write_fixture_json(root / "v33-profile.json", profile)
    return load_profile(root / "v33-profile.json", digest, require_acceptance=required)


def test_enrich_rejects_receipt_without_executed_bundle_evidence(tmp_path):
    root, _, profile, _ = _fixture(tmp_path)
    # A syntactically valid receipt with PASS and matching bundle hashes is not
    # execution evidence: this fixture's shadow profile does not pin the bundle.
    with pytest.raises(ValueError, match="shadow profile"):
        _load(root, profile, required=True)


def test_enrich_rejects_rebound_shadow_without_reviewed_evidence(tmp_path):
    root, _, profile, receipt = _fixture(tmp_path)
    shadow = {**profile, "acceptance": None}
    shadow_hash = write_fixture_json(root / "shadow-profile.json", shadow)
    receipt["shadow_profile_sha256"] = shadow_hash
    references = {item["kind"]: item for item in receipt["artifact_references"]}
    references["shadow_profile"]["sha256"] = shadow_hash
    proof = {
        "profile_sha256": shadow_hash,
        "snapshot_manifest_sha256": receipt["snapshot_manifest_sha256"],
        **{
            key: receipt[key]
            for key in (
                "normalization_version",
                "rules_version",
                "classification_schema_version",
                "matching_policy_version",
            )
        },
    }
    proof_hash = write_fixture_json(root / "pipeline_proof.json", proof)
    references["pipeline_proof"]["sha256"] = proof_hash
    receipt["pipeline_proof_sha256"] = proof_hash
    profile["acceptance"]["sha256"] = write_fixture_json(
        root / "v33-receipt.json", receipt
    )
    # Rewriting hashes and the proof identity cannot create reviewed inputs.
    with pytest.raises(ValueError, match="reference_reviewed_inputs"):
        _load(root, profile, required=True)


def test_runtime_selector_accepts_only_compatible_extended_profile(tmp_path):
    from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
        select_target_classification_versions,
    )
    from bioetl.composition.runtime_builders.config_access import load_pipeline_config

    root, _, document, _ = _fixture(tmp_path)
    profile = _load(root, document, required=False)
    config = load_pipeline_config("chembl_target")
    config = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"mode": "enrich", "table_contract": "3.3.0"}
            )
        }
    )
    assert (
        select_target_classification_versions(config, profile).computational_schema
        == "3.3.0"
    )
    old = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"table_contract": "3.2.0"}
            )
        }
    )
    with pytest.raises(ValueError, match="V33 table contract"):
        select_target_classification_versions(old, profile)


def test_extended_receipt_binds_additional_reference_pin(tmp_path):
    root, _, profile, receipt = _fixture(tmp_path)
    digest = write_fixture_json(root / "reference-receipt.json", {"synthetic": True})
    profile["reference_receipt"] = {"path": "reference-receipt.json", "sha256": digest}
    with pytest.raises(ValueError, match="different reference pins"):
        _load(root, profile)
    receipt["reference_pins"] = {"reference_receipt": digest}
    profile["acceptance"]["sha256"] = write_fixture_json(
        root / "v33-receipt.json", receipt
    )
    loaded = _load(root, profile, required=False)
    assert loaded.reference_pins["reference_receipt"] == digest
    assert (
        loaded.reference_pins["reference_bundle"]
        == profile["reference_bundle"]["sha256"]
    )
    del profile["reference_receipt"]
    with pytest.raises(ValueError, match="different reference pins"):
        _load(root, profile)


def test_pinned_synthetic_bundle_resolves_and_admission_requires_receipt(tmp_path):
    root, _, profile, _ = _fixture(tmp_path)
    loaded = _load(root, profile, required=False)
    reference = loaded.extended_reference
    assert reference is not None
    assert loaded.snapshot.snapshot.reference_catalog is reference.catalog
    projection = resolve_reference_projection(
        reference, target_id="1", taxon="9606", entity="protein"
    )
    assert (projection.family_id, projection.family_name) == ("1", "synthetic family")
    assert projection.accepted_annotation_ids == ("synthetic-test-only",)
    validate_adapter_compatibility(loaded, table_contract="3.3.0")
    with pytest.raises(ValueError, match="requires the V33"):
        validate_adapter_compatibility(loaded, table_contract="3.2.0")
    with pytest.raises(ValueError, match="computational profile tuple"):
        validate_adapter_compatibility(
            replace(loaded, extended_reference=None), table_contract="3.3.0"
        )
    profile["acceptance"] = None
    assert _load(root, profile, required=False).acceptance_sha256 is None
    with pytest.raises(ValueError, match="requires executed"):
        _load(root, profile)


def test_acceptance_cli_uses_the_loaded_v33_bundle(tmp_path, monkeypatch):
    from scripts.engineering.qa import iuphar_target_acceptance

    root, _, profile, _ = _fixture(tmp_path)
    profile["acceptance"] = None
    digest = write_fixture_json(root / "candidate.json", profile)
    requests = []

    def capture(request, **_kwargs):
        requests.append(request)
        return {"status": "PASS"}

    monkeypatch.setattr(iuphar_target_acceptance, "run_integration_acceptance", capture)
    monkeypatch.setattr(
        iuphar_target_acceptance, "publish_acceptance_reports", lambda *_a, **_kw: None
    )
    result = iuphar_target_acceptance.main(
        [
            "--profile",
            str(root / "candidate.json"),
            "--profile-sha256",
            digest,
            "--stage0-manifest",
            "stage0.json",
            "--expected-labels",
            "labels.json",
            "--expected-labels-sha256",
            "b" * 64,
            "--run-id",
            "synthetic",
            "--run-started-at",
            "2026-11-16T00:00:00Z",
            "--output-dir",
            "unused",
        ]
    )
    assert result == 0
    reference = requests[0].extended_reference
    assert reference is not None
    projection = resolve_reference_projection(
        reference, target_id="1", taxon="9606", entity="protein"
    )
    assert (projection.family_id, projection.family_name) == ("1", "synthetic family")


@pytest.mark.asyncio
async def test_loaded_profile_drives_adapter_projection_and_evidence(tmp_path):
    from deltalake import DeltaTable

    from bioetl.infrastructure.adapters.iuphar.adapter import (
        IupharTargetClassificationAdapter,
    )
    from bioetl.infrastructure.observability.noop_logger import NoOpLogger
    from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
        CHEMBL_TARGET_SCHEMA_V33,
    )
    from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
    from bioetl.infrastructure.storage.silver.runtime_helpers import (
        SilverWriterRuntimeServicesRequest,
    )
    from bioetl.infrastructure.storage.silver_writer import SilverWriter
    from tests.helpers.clock import fixed_test_clock

    root, _, profile, _ = _fixture(tmp_path)
    loaded = _load(root, profile, required=False)
    adapter = IupharTargetClassificationAdapter(loaded, table_contract="3.3.0")
    result = adapter.classify_record(
        {
            "target_id": "CHEMBL1",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "organism": "Homo sapiens",
            "component_accessions": '["P12345"]',
            "pref_name": "known enzyme",
        },
        input_row_id="target:1",
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )
    assert result.projection["iuphar_family_id"] == "1"
    artifacts = {artifact.name: artifact.payload for artifact in result.artifacts}
    assert json.loads(artifacts["classification.json"])[0]["iuphar_family_name"] == (
        "synthetic family"
    )
    writer = SilverWriter(
        runtime_request=SilverWriterRuntimeServicesRequest(clock=fixed_test_clock()),
        base_path=str(tmp_path / "silver"),
        logger=NoOpLogger(),
    )
    await writer.write_silver(
        table_name="chembl.target",
        records=[
            {
                "entity_id": "chembl:CHEMBL1",
                "target_id": "CHEMBL1",
                "pref_name": "known enzyme",
                "organism": "Homo sapiens",
                **result.projection,
            }
        ],
        primary_keys=["entity_id"],
        schema=CHEMBL_TARGET_SCHEMA_V33,
        mode="merge",
        on_schema_mismatch="evolve",
    )
    rows = read_delta_records(DeltaTable(str(tmp_path / "silver/chembl/target")))
    assert len(rows) == 1
    assert rows[0]["iuphar_family_id"] == "1"
    assert rows[0]["iuphar_family_name"] == "synthetic family"


@pytest.mark.parametrize(
    "field,value",
    [
        ("target_id", "999"),
        ("family_id", "999"),
        ("source_row", "2"),
        ("source_row", "01"),
    ],
)
def test_membership_must_match_cited_record(tmp_path, field, value):
    root, bundle, profile, _ = _fixture(tmp_path)
    review = json.loads((root / "extended-review.json").read_bytes())
    membership = review["memberships"][0]
    if field == "source_row":
        membership["provenance"][field] = value
    else:
        membership[field] = value
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "extended-review.json", review
    )
    profile["reference_bundle"]["sha256"] = write_fixture_json(
        root / "reference.json", bundle
    )
    profile["acceptance"] = None
    with pytest.raises(ValueError, match="source row"):
        _load(root, profile, required=False)


@pytest.mark.parametrize(
    "kind,field",
    [
        ("identity_edges", "value"),
        ("family_graph", "parent_family_id"),
        ("type_assertions", "type_name"),
    ],
)
def test_other_assertions_match_cited_record(tmp_path, kind, field):
    root, bundle, profile, _ = _fixture(tmp_path)
    review = json.loads((root / "extended-review.json").read_bytes())
    family_provenance = review["memberships"][0]["provenance"]
    target_provenance = {
        **family_provenance,
        "source": "_IUPHAR_target.csv",
        "source_hash": bundle["sources"]["_IUPHAR_target.csv"]["sha256"],
    }
    scope = {
        "namespace": "gene",
        "field": "gene_name",
        "taxon": "9606",
        "entity": "protein",
        "component": None,
    }
    facts = {
        "identity_edges": {
            "target_id": "1",
            "scope": scope,
            "value": "GENE1",
            "provenance": target_provenance,
        },
        "family_graph": {
            "child_family_id": "1",
            "parent_family_id": "2",
            "provenance": family_provenance,
        },
        "type_assertions": {
            "target_id": "1",
            "type_name": "enzyme",
            "type_index": "2",
            "taxon": "9606",
            "entity": "protein",
            "component": None,
            "provenance": target_provenance,
        },
    }
    review[kind].append(facts[kind])
    profile["acceptance"] = None
    for tampered in (False, True):
        if tampered:
            facts[kind][field] = "invented"
        bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
            root / "extended-review.json", review
        )
        profile["reference_bundle"]["sha256"] = write_fixture_json(
            root / "reference.json", bundle
        )
        if tampered:
            with pytest.raises(ValueError, match="source row"):
                _load(root, profile, required=False)
        else:
            _load(root, profile, required=False)


@pytest.mark.parametrize(
    "mutation",
    [
        "snapshot",
        "snapshot_hash",
        "name",
        "source_row",
        "provenance",
        "source",
        "review",
        "receipt",
        "check",
        "tuple",
        "receipt_version",
        "traversal",
    ],
)
def test_bundle_and_receipt_fail_closed(tmp_path, mutation):
    root, bundle, profile, receipt = _fixture(tmp_path)
    if mutation == "snapshot":
        bundle["snapshot_id"] = "wrong"
    elif mutation == "snapshot_hash":
        bundle["snapshot_manifest_sha256"] = "a" * 64
    elif mutation == "name":
        bundle["family_names"][0]["name"] = "invented"
    elif mutation == "source_row":
        bundle["family_names"][0]["provenance"]["source_row"] = "2"
    elif mutation == "provenance":
        bundle["family_names"][0]["provenance"]["source_hash"] = "a" * 64
    elif mutation == "source":
        (root / "_IUPHAR_family.csv").write_bytes(b"tampered")
    elif mutation == "review":
        (root / "extended-review.json").write_bytes(b"tampered")
    elif mutation == "receipt":
        receipt["reference_bundle_sha256"] = "a" * 64
    elif mutation == "check":
        receipt["checks"].pop("extended_reference")
    elif mutation == "receipt_version":
        receipt["schema_version"] = 1
    elif mutation == "tuple":
        profile["matching_policy_version"] = "unknown"
    elif mutation == "traversal":
        bundle["sources"]["_IUPHAR_family.csv"]["path"] = "../escape.csv"
    if mutation in {
        "snapshot",
        "snapshot_hash",
        "name",
        "source_row",
        "provenance",
        "traversal",
    }:
        profile["reference_bundle"]["sha256"] = write_fixture_json(
            root / "reference.json", bundle
        )
    if mutation in {"receipt", "check", "receipt_version"}:
        profile["acceptance"]["sha256"] = write_fixture_json(
            root / "v33-receipt.json", receipt
        )
    with pytest.raises(ValueError):
        _load(root, profile)
