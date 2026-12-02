"""Offline reviewed candidate indexing and admission boundaries."""

import json

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from iuphar_target_class.reference_catalog import Scope
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.unit.infrastructure.adapters.iuphar.test_extended_snapshot_candidate import (
    candidate_inputs as candidate_inputs,
)

pytestmark = pytest.mark.unit


def test_reviewed_candidate_exposes_index_without_admitting_profile(
    candidate_inputs, tmp_path
):
    evidence, kwargs = candidate_inputs
    review = json.loads(kwargs["reviewed_inputs"])
    source = "_IUPHAR_target.csv"
    provenance = {
        "source": source,
        "origin_group": "reviewed",
        "source_row": "1",
        "source_hash": sha256(kwargs["supplemental_csvs"][source]),
        "decision_ref": "synthetic-review",
    }
    scope = {
        "namespace": "text",
        "field": "synonym",
        "taxon": "9606",
        "entity": "target",
        "component": None,
    }
    review["identity_edges"] = [
        {"target_id": "1", "scope": scope, "value": "alias", "provenance": provenance}
    ]
    review["coverage"] = [{"scope": scope, "complete": True, "provenance": provenance}]
    kwargs["reviewed_inputs"] = canonical_json_bytes(review)
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    root = tmp_path / "candidate"
    publish_extended_snapshot_bundle(bundle, root)
    candidate = load_extended_candidate(root / "profile.json", bundle.profile_sha256)
    snapshot = candidate.snapshot
    result = snapshot.reference_shortlist(Scope(**scope), "alias")
    assert result is not None
    assert (result.status, result.candidates) == ("matched", ("1",))
    assert snapshot.reference_catalog is candidate.reference_catalog
    assert candidate.base.snapshot.reference_catalog is None
    assert snapshot.lookup == candidate.base.snapshot.lookup
    assert snapshot.catalog == candidate.base.snapshot.catalog
    with pytest.raises(ValueError, match="schema"):
        load_profile(
            root / "profile.json", bundle.profile_sha256, require_acceptance=False
        )
    (root / "reviewed-inputs.json").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        load_extended_candidate(root / "profile.json", bundle.profile_sha256)
