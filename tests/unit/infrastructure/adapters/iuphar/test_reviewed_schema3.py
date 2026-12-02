"""Schema 3 reviewed facts remain pinned and qualification-only."""

import json

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate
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
from tests.unit.infrastructure.adapters.iuphar.test_extended_snapshot_candidate import (
    candidate_inputs as candidate_inputs,
)

pytestmark = pytest.mark.unit


def test_schema3_bundle_roundtrip_and_tamper(candidate_inputs, tmp_path):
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
    doc.update(
        schema_version=3,
        family_definitions=[
            {"family_id": "f", "name": "family", "provenance": provenance}
        ],
        type_pairs=[
            {"type_name": "one", "type_index": "1", "provenance": provenance},
            {"type_name": "two", "type_index": "1", "provenance": provenance},
        ],
    )
    kwargs["reviewed_inputs"] = canonical_json_bytes(doc)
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
    catalog = candidate.reference_catalog
    assert isinstance(catalog, ReviewedReferenceCatalog)
    assert catalog.family_definitions[0].name == "family"
    assert {pair.type_name for pair in catalog.type_pairs} == {"one", "two"}
    assert candidate.snapshot.reference_catalog is catalog
    assert candidate.snapshot.accepted_reference is None
    (root / "reviewed-inputs.json").write_bytes(b"modified")
    with pytest.raises(ValueError):
        load_extended_candidate(root / "profile.json", bundle.profile_sha256)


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
