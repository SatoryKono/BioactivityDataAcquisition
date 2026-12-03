"""Schema 3 reviewed facts remain pinned and qualification-only."""

import json
from dataclasses import replace

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar._snapshot_extended_review import (
    ReviewedReferenceCatalog,
    parse_extended_reviewed_inputs,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from iuphar_target_class.reference_annotations import resolve_reference_projection
from tests.unit.infrastructure.adapters.iuphar.test_extended_snapshot_candidate import (
    candidate_inputs as candidate_inputs,
)

pytestmark = pytest.mark.unit


def test_schema3_bundle_roundtrip_and_tamper(candidate_inputs, tmp_path):
    evidence, kwargs = candidate_inputs
    doc = json.loads(kwargs["reviewed_inputs"])
    source = "_IUPHAR_family.csv"
    raw_source = "acquisition:targets_csv"
    doc["source_sha256"][raw_source] = sha256(evidence.raw_artifacts["targets_csv"])
    provenance = {
        "source": source,
        "origin_group": "reviewed",
        "source_row": "1",
        "source_hash": sha256(kwargs["supplemental_csvs"][source]),
        "decision_ref": "review-1",
    }
    doc.update(
        schema_version=3,
        identity_edges=[
            {
                "target_id": "1",
                "scope": {
                    "namespace": "uniprot",
                    "field": "accession",
                    "taxon": "9606",
                    "entity": "target",
                    "component": None,
                },
                "value": "P12345",
                "provenance": {
                    "source": raw_source,
                    "origin_group": "reviewed",
                    "source_row": "1",
                    "source_hash": doc["source_sha256"][raw_source],
                    "decision_ref": "review-raw-1",
                },
            }
        ],
        family_definitions=[
            {"family_id": "f", "name": "family", "provenance": provenance}
        ],
        type_pairs=[
            {"type_name": "one", "type_index": "1", "provenance": provenance},
            {"type_name": "two", "type_index": "1", "provenance": provenance},
        ],
        memberships=[
            {
                "target_id": "1",
                "family_id": "f",
                "taxon": "9606",
                "entity": "target",
                "component": None,
                "provenance": provenance,
            }
        ],
        type_assertions=[
            {
                "target_id": "1",
                "type_name": "one",
                "type_index": "1",
                "taxon": "9606",
                "entity": "target",
                "component": None,
                "provenance": provenance,
            }
        ],
    )
    kwargs["reviewed_inputs"] = canonical_json_bytes(doc)
    policy = json.loads(kwargs["admission_policy"])
    policy["status"] = "APPROVED"
    kwargs["admission_policy"] = canonical_json_bytes(policy)
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    changed = json.loads(kwargs["reviewed_inputs"])
    changed["family_definitions"][0]["name"] = "different"
    other = compile_extended_snapshot_bundle(
        evidence, **{**kwargs, "reviewed_inputs": canonical_json_bytes(changed)}
    )
    assert other.snapshot_sha256 != bundle.snapshot_sha256
    root = tmp_path / "candidate"
    publish_extended_snapshot_bundle(bundle, root)
    candidate = load_extended_candidate(root / "profile.json", bundle.profile_sha256)
    assert candidate.admission_policy.status == "APPROVED"
    with pytest.raises(ValueError):
        load_profile(root / "profile.json", bundle.profile_sha256)
    catalog = candidate.reference_catalog
    assert isinstance(catalog, ReviewedReferenceCatalog)
    assert catalog.identity_edges[0].value == "P12345"
    assert catalog.identity_edges[0].provenance.decision_ref == "review-raw-1"
    assert catalog.family_definitions[0].name == "family"
    assert {pair.type_name for pair in catalog.type_pairs} == {"one", "two"}
    assert candidate.snapshot.reference_catalog is catalog
    assert candidate.snapshot.accepted_reference is None
    reference = candidate.to_exact_scope_reference()
    assert reference.snapshot_id == candidate.snapshot.snapshot_id
    assert reference.dictionary_version == candidate.snapshot_sha256
    assert reference.catalog is catalog
    assert (
        reference.family_names[0].provenance == catalog.family_definitions[0].provenance
    )
    projection = resolve_reference_projection(
        reference, target_id="1", taxon="9606", entity="target"
    )
    assert (projection.family_id, projection.family_name) == ("f", "family")
    assert (projection.type_name, projection.type_index) == ("one", "1")
    with pytest.raises(ValueError, match="reviewed schema 3"):
        replace(
            candidate,
            admission_policy=replace(candidate.admission_policy, status="DRAFT"),
        ).to_exact_scope_reference()
    (root / "reviewed-inputs.json").write_bytes(b"modified")
    with pytest.raises(ValueError):
        load_extended_candidate(root / "profile.json", bundle.profile_sha256)


def test_schema2_candidate_cannot_be_converted(candidate_inputs, tmp_path):
    evidence, kwargs = candidate_inputs
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    publish_extended_snapshot_bundle(bundle, tmp_path / "candidate")
    candidate = load_extended_candidate(
        tmp_path / "candidate" / "profile.json", bundle.profile_sha256
    )
    with pytest.raises(ValueError, match="reviewed schema 3"):
        candidate.to_exact_scope_reference()


@pytest.mark.parametrize("field", ["family_definitions", "type_pairs"])
def test_draft_rejects_each_new_fact(candidate_inputs, field):
    evidence, kwargs = candidate_inputs
    doc = json.loads(kwargs["reviewed_inputs"])
    source = "_IUPHAR_family.csv"
    provenance = {
        "source": source,
        "origin_group": "reviewed",
        "source_row": "1",
        "source_hash": sha256(kwargs["supplemental_csvs"][source]),
        "decision_ref": "review-1",
    }
    doc.update(schema_version=3, family_definitions=[], type_pairs=[])
    doc[field] = [
        {
            "provenance": provenance,
            **(
                {"family_id": "f", "name": "family"}
                if field == "family_definitions"
                else {"type_name": "type", "type_index": "1"}
            ),
        }
    ]
    kwargs["reviewed_inputs"] = canonical_json_bytes(doc)
    policy = json.loads(kwargs["admission_policy"])
    policy["status"] = "DRAFT"
    kwargs["admission_policy"] = canonical_json_bytes(policy)
    with pytest.raises(ValueError, match="draft policy"):
        compile_extended_snapshot_bundle(evidence, **kwargs)


def test_schema3_rejects_incomplete_type_assertion(candidate_inputs):
    _, kwargs = candidate_inputs
    doc = json.loads(kwargs["reviewed_inputs"])
    source = "_IUPHAR_target.csv"
    provenance = {
        "source": source,
        "origin_group": "reviewed",
        "source_row": "1",
        "source_hash": sha256(kwargs["supplemental_csvs"][source]),
        "decision_ref": "review-1",
    }
    doc.update(
        schema_version=3,
        family_definitions=[],
        type_pairs=[],
        type_assertions=[
            {
                "target_id": "1",
                "type_name": "type",
                "type_index": None,
                "taxon": "9606",
                "entity": "target",
                "component": None,
                "provenance": provenance,
            }
        ],
    )
    with pytest.raises(ValueError, match="atomic"):
        parse_extended_reviewed_inputs(
            canonical_json_bytes(doc), sources=kwargs["supplemental_csvs"]
        )


@pytest.mark.parametrize("field", ["family_definitions", "type_pairs"])
def test_schema3_rejects_unpinned_provenance(candidate_inputs, field):
    _, kwargs = candidate_inputs
    doc = json.loads(kwargs["reviewed_inputs"])
    provenance = {
        "source": "_IUPHAR_family.csv",
        "origin_group": "reviewed",
        "source_row": "1",
        "source_hash": "a" * 64,
        "decision_ref": "review-1",
    }
    doc.update(schema_version=3, family_definitions=[], type_pairs=[])
    doc[field] = [
        {
            "provenance": provenance,
            **(
                {"family_id": "f", "name": "family"}
                if field == "family_definitions"
                else {"type_name": "type", "type_index": "1"}
            ),
        }
    ]
    with pytest.raises(ValueError, match="unpinned"):
        parse_extended_reviewed_inputs(
            canonical_json_bytes(doc), sources=kwargs["supplemental_csvs"]
        )
