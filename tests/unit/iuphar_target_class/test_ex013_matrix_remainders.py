"""EX-013 named engineering bindings for previously unbound T-IDs.

These tests close the T01–T80 *node-id* gaps: each ``test_tXX_*`` exercises a
real code path. They are not biological PASS receipts, method admission, or
authorization to publish a final profile. Source observations remain
unreviewed unless an existing owner-authorized fixture says otherwise.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.admission_policy import (
    validate_admission_policy,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    parse_extended_reviewed_inputs,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from bioetl.infrastructure.storage.composite_replay_bundle import (
    digest_bytes,
    publish_bytes,
)
from bioetl.infrastructure.storage.target_migration_row_ops import scoped_target_hash
from bioetl.infrastructure.storage.target_migration_validation import (
    _verify_v33_closed_gold_history,
    classification_fields,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v33_normalization_profile,
)
from iuphar_target_class import pipeline
from iuphar_target_class.hierarchy import normalize_approved_provider_class
from iuphar_target_class.matching import CatalogTarget, MatchQuery, resolve_match
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
    resolve_reference_annotations,
    validate_reference_projection,
)
from iuphar_target_class.reference_catalog import (
    Coverage,
    FamilyEdge,
    IdentityEdge,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    Scope,
    TypeAssertion,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
REVIEWED = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
EXTENDED_V1 = ROOT / "configs/reference/iuphar/extended-v1"
OWNER_ADMISSION_APPROVAL = (
    "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13518"
    "#issuecomment-7345174774"
)
P = Provenance("fixture", "row", "hash", "engineering")


def _load_sources() -> tuple[object, object]:
    target = parse_supplemental_csv(
        (REVIEWED / "_IUPHAR_target.csv").read_bytes(), "_IUPHAR_target.csv"
    )
    family = parse_supplemental_csv(
        (REVIEWED / "_IUPHAR_family.csv").read_bytes(), "_IUPHAR_family.csv"
    )
    return target, family


def _reference(*, memberships=(), graph=(), types=(), families=()):
    catalog = ReferenceCatalog((), memberships, graph, types, (), (), Limits(100, 10))
    return AcceptedReference("ex013-engineering", catalog, families)


def _resolve(ref: AcceptedReference, *ids: str):
    return resolve_reference_annotations(ids, ref, taxon="human", entity="target")


# --- T36–T51: family graph / memberships / source regressions -------------


def test_t36_source_backed_membership_projects_family_id() -> None:
    """T36: source membership for target 2435 / family 0104 is projectable."""
    targets, families = _load_sources()
    target_row = next(
        row
        for row in targets.records
        if row.fields["target_id"] == "2435" and row.fields["family_id"] == "0104"
    )
    family_row = next(
        row for row in families.records if row.fields["family_id"] == "0104"
    )
    provenance = Provenance(
        "_IUPHAR_target.csv",
        str(target_row.record_number),
        target_row.sha256,
        "unreviewed",
    )
    family_provenance = Provenance(
        "_IUPHAR_family.csv",
        str(family_row.record_number),
        family_row.sha256,
        "unreviewed",
    )
    ref = _reference(
        memberships=(Membership("2435", "0104", "human", "target", None, provenance),),
        families=(
            FamilyDefinition(
                "0104", family_row.fields["family_name"], family_provenance
            ),
        ),
    )
    result = _resolve(ref, "2435")
    assert result.iuphar_family_id == "0104"
    assert result.iuphar_family_name == family_row.fields["family_name"]
    validate_reference_projection(result, ref)


def test_t37_incomparable_memberships_yield_no_family_consensus() -> None:
    """T37: disjoint sibling memberships do not invent a consensus family."""
    ref = _reference(
        memberships=(
            Membership("a", "1", "human", "target", None, P),
            Membership("a", "2", "human", "target", None, P),
        ),
        families=(
            FamilyDefinition("1", "one", P),
            FamilyDefinition("2", "two", P),
        ),
    )
    assert _resolve(ref, "a").iuphar_family_id is None


def test_t38_cyclic_family_graph_fails_closed() -> None:
    """T38: cyclic edges mark the projection invalid instead of picking a winner."""
    ref = _reference(
        memberships=(
            Membership("a", "1", "human", "target", None, P),
            Membership("a", "2", "human", "target", None, P),
        ),
        graph=(FamilyEdge("1", "2", P), FamilyEdge("2", "1", P)),
        families=(
            FamilyDefinition("1", "one", P),
            FamilyDefinition("2", "two", P),
        ),
    )
    assert _resolve(ref, "a").status == "invalid_graph"


def test_t40_hyphenated_synthetic_family_keys_remain_source_distinct() -> None:
    """T40: hyphenated family_id keys stay distinct source facts."""
    _, families = _load_sources()
    hyphenated = [row for row in families.records if "-" in row.fields["family_id"]]
    assert hyphenated
    ids = [row.fields["family_id"] for row in hyphenated]
    assert len(ids) == len(set(ids))
    assert "0690-1" in ids
    # Synthetic-looking keys are not rewritten into zero-padded official IDs.
    assert all(
        row.fields["family_id"] != row.fields["family_id"].replace("-", "")
        for row in hyphenated
    )


def test_t41_kinases_homonym_keeps_distinct_family_ids() -> None:
    """T41: identical family_name 'Kinases' does not collapse distinct IDs."""
    _, families = _load_sources()
    kinases = [
        row for row in families.records if row.fields["family_name"] == "Kinases"
    ]
    assert {row.fields["family_id"] for row in kinases} == {"0698", "1054"}
    ref = _reference(
        memberships=(
            Membership("a", "0698", "human", "target", None, P),
            Membership("a", "1054", "human", "target", None, P),
        ),
        families=tuple(
            FamilyDefinition(row.fields["family_id"], "Kinases", P) for row in kinases
        ),
    )
    result = _resolve(ref, "a")
    assert (result.iuphar_family_id, result.iuphar_family_name) == (None, None)


def test_t42_type_pair_is_target_specific_for_shared_index() -> None:
    """T42: shared type_index does not leak type_name across targets."""
    ref = _reference(
        types=(
            TypeAssertion(
                "2435", "Enzyme.Transferase", "3-02", "human", "target", None, P
            ),
            TypeAssertion(
                "other", "Enzyme.Isomerase", "3-02", "human", "target", None, P
            ),
        ),
    )
    result = _resolve(ref, "2435")
    assert (result.iuphar_type_name, result.iuphar_type_index) == (
        "Enzyme.Transferase",
        "3-02",
    )
    validate_reference_projection(result, ref)


def test_t43_family_membership_does_not_override_target_type() -> None:
    """T43: membership family evidence does not replace target-specific type."""
    ref = _reference(
        memberships=(Membership("2435", "0104", "human", "target", None, P),),
        types=(
            TypeAssertion(
                "2435", "Enzyme.Transferase", "3-02", "human", "target", None, P
            ),
        ),
        families=(FamilyDefinition("0104", "Lanosterol biosynthesis pathway", P),),
    )
    result = _resolve(ref, "2435")
    assert result.iuphar_family_id == "0104"
    assert (result.iuphar_type_name, result.iuphar_type_index) == (
        "Enzyme.Transferase",
        "3-02",
    )


def test_t44_egfr_source_padded_family_needs_explicit_unpadded_path() -> None:
    """T44: source EGFR keeps padded 0320; approved graph resolves unpadded 320."""
    targets, _ = _load_sources()
    egfr = next(
        row
        for row in targets.records
        if row.fields["target_id"] == "1797" and row.fields["HGNC_NAME"] == "EGFR"
    )
    assert egfr.fields["family_id"] == "0320"
    padded = normalize_approved_provider_class(
        release="2026.3.1",
        type_name=None,
        family_ids=(egfr.fields["family_id"],),
    )
    assert padded.annotation_status == "not_available"
    unpadded = normalize_approved_provider_class(
        release="2026.3.1",
        type_name=None,
        family_ids=("320",),
    )
    assert unpadded.annotation_status == "partial"
    assert unpadded.iuphar_class == "Receptor"
    assert any("320" in path.root_to_leaf for path in unpadded.paths)


def test_t45_transitive_membership_prefers_child_family() -> None:
    """T45: child membership wins over ancestor when both are present."""
    families = tuple(FamilyDefinition(i, i, P) for i in ("1", "2", "3"))
    graph = (FamilyEdge("3", "2", P), FamilyEdge("2", "1", P))
    memberships = tuple(
        Membership("a", i, "human", "target", None, P) for i in ("1", "3")
    )
    result = _resolve(
        _reference(memberships=memberships, graph=graph, families=families), "a"
    )
    assert (result.iuphar_family_id, result.iuphar_family_name) == ("3", "3")


def test_t46_shared_ancestor_does_not_resolve_sibling_families() -> None:
    """T46: siblings that only share an ancestor stay unresolved."""
    ref = _reference(
        memberships=(
            Membership("a", "2", "human", "target", None, P),
            Membership("a", "3", "human", "target", None, P),
        ),
        graph=(FamilyEdge("2", "1", P), FamilyEdge("3", "1", P)),
        families=tuple(FamilyDefinition(i, i, P) for i in ("1", "2", "3")),
    )
    result = _resolve(ref, "a")
    assert (result.iuphar_family_id, result.iuphar_family_name) == (None, None)


def test_t47_target2435_family0104_type_mismatch_is_observable() -> None:
    """T47: source retains target vs family type mismatch for 2435/0104."""
    targets, families = _load_sources()
    target_row = next(
        row
        for row in targets.records
        if row.fields["target_id"] == "2435" and row.fields["family_id"] == "0104"
    )
    family_row = next(
        row for row in families.records if row.fields["family_id"] == "0104"
    )
    assert target_row.fields["type"] == "Enzyme.Transferase"
    assert target_row.fields["type_index"] == "3-02"
    assert family_row.fields["type"] == "Enzyme.Isomerase"
    assert family_row.fields["type_index"] == "3-04"
    assert target_row.fields["type"] != family_row.fields["type"]


def test_t48_type_index_3_02_examples_are_retained_per_type() -> None:
    """T48: first source 3-02 examples per distinct type remain addressable."""
    targets, families = _load_sources()
    seen: set[str] = set()
    examples: list[tuple[str, str]] = []
    for records in (targets.records, families.records):
        for row in records:
            typ = row.fields["type"]
            if row.fields["type_index"] == "3-02" and typ and typ not in seen:
                seen.add(typ)
                examples.append((typ, row.fields["type_index"]))
    assert ("Enzyme.Transferase", "3-02") in examples
    assert ("Enzyme.Hydrolase", "3-02") in examples


def test_t49_type_name_and_type_index_are_retained_from_source() -> None:
    """T49: Type_name / type_index survive supplemental parse without rewrite."""
    targets, _ = _load_sources()
    row = next(
        item
        for item in targets.records
        if item.fields["target_id"] == "2435" and item.fields["family_id"] == "0104"
    )
    assert row.fields["Type_name"] == "Enzyme.Transferase"
    assert row.fields["type_index"] == "3-02"
    assert row.fields["type"] == row.fields["Type_name"]


def test_t50_egfr_source_identity_fields_remain_stable() -> None:
    """T50: EGFR source row keeps accession / symbol / family anchors."""
    targets, _ = _load_sources()
    row = next(
        item
        for item in targets.records
        if item.fields["target_id"] == "1797"
        and item.fields["HGNC_NAME"] == "EGFR"
        and item.fields["swissprot"] == "P00533"
    )
    assert row.fields["family_id"] == "0320"
    assert row.fields["gene_name"] == "EGFR"
    assert "P00533" in row.tokens["swissprot"]


def test_t51_calm_2351_source_observations_stay_unreviewed() -> None:
    """T51: CALM*/2351 ledger observations exist; draft parser still rejects them."""
    draft = json.loads((EXTENDED_V1 / "reviewed-inputs.json").read_bytes())
    assert draft["status"] == "DRAFT"
    calm = [entry for entry in draft["ledger"] if "calm_2351" in entry["rules"]]
    assert calm
    assert all(entry["decision"] == "unresolved" for entry in calm)
    sources = {
        name: (REVIEWED / name).read_bytes()
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    with pytest.raises(ValueError):
        parse_extended_reviewed_inputs(
            (EXTENDED_V1 / "reviewed-inputs.json").read_bytes(), sources=sources
        )


# --- T53–T60: runtime / seal / quarantine / admission remainders ----------


def test_t53_publish_bytes_seals_content_with_digest(tmp_path: Path) -> None:
    """T53: create-only publish seals bytes under a digest binding."""
    payload = b"ex013-runtime-seal"
    digest = publish_bytes(tmp_path, "sealed/payload.bin", payload)
    assert digest == digest_bytes(payload)
    assert (tmp_path / "sealed/payload.bin").read_bytes() == payload
    with pytest.raises(FileExistsError):
        publish_bytes(tmp_path, "sealed/payload.bin", payload)


def test_t54_digest_mismatch_rejects_replay_load(tmp_path: Path) -> None:
    """T54: sealed digest mismatch fails closed on reload."""
    from bioetl.infrastructure.storage.composite_replay_bundle import load_verified_json

    payload = {"artifact": "ex013-replay", "status": "engineering"}
    digest = publish_bytes(
        tmp_path,
        "meta.json",
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(),
    )
    # Wrong digest must not load as verified evidence.
    with pytest.raises(ValueError, match="digest"):
        load_verified_json(tmp_path, "meta.json", "0" * 64)
    # Correct digest still works.
    loaded = load_verified_json(tmp_path, "meta.json", digest)
    assert loaded["artifact"] == "ex013-replay"


def test_t56_quarantine_path_escape_and_overwrite_are_rejected(tmp_path: Path) -> None:
    """T56: immutable publish rejects path escape and silent overwrite."""
    publish_bytes(tmp_path, "quarantine/row.json", b"{}")
    with pytest.raises(ValueError, match="path_escape"):
        publish_bytes(tmp_path, "../escape.json", b"nope")
    with pytest.raises(FileExistsError):
        publish_bytes(tmp_path, "quarantine/row.json", b"changed")


def test_t57_failure_keeps_recovery_required_before_final_digest(
    tmp_path: Path,
) -> None:
    """T57: a failed write is not accepted as a verified final digest binding."""
    from bioetl.infrastructure.storage.composite_replay_bundle import load_verified_json

    publish_bytes(tmp_path, "recovery/marker.json", b'{"status":"recovery_required"}')
    with pytest.raises(FileExistsError):
        publish_bytes(tmp_path, "recovery/marker.json", b'{"status":"final"}')
    with pytest.raises(ValueError, match="digest"):
        load_verified_json(
            tmp_path,
            "recovery/marker.json",
            digest_bytes(b'{"status":"final"}'),
        )


def test_t59_independent_corpus_export_metrics_are_source_bound() -> None:
    """T59: draft observations ledger length is bound to pinned source hashes."""
    draft = json.loads((EXTENDED_V1 / "reviewed-inputs.json").read_bytes())
    targets, families = _load_sources()
    assert draft["source_sha256"]["_IUPHAR_target.csv"] == targets.sha256
    assert draft["source_sha256"]["_IUPHAR_family.csv"] == families.sha256
    assert len(draft["ledger"]) == 158
    assert draft["blanket_policy"]["status"] == "unreviewed"


def test_t60_prefitted_admission_policy_stays_draft_without_reviewer() -> None:
    """T60: owner-approved thresholds do not imply method qualification.

    The historical node ID is retained because the EX-013 passport cites it.
    """
    policy = json.loads((EXTENDED_V1 / "admission-policy.json").read_bytes())
    parsed = validate_admission_policy(policy)
    assert parsed.status == "APPROVED"
    assert parsed.reviewer == OWNER_ADMISSION_APPROVAL
    assert parsed.methods[0].min_support == 300
    assert parsed.methods[0].max_error == 0.01
    assert parsed.methods[0].confidence == 0.95
    # The original placeholder scope is not a measured method admission.
    assert "DRAFT" in parsed.methods[0].scopes[0]


# --- T62 / T67 / T68 / T71 / T79 -----------------------------------------


def test_t62_indexed_and_exhaustive_text_resolution_are_identical() -> None:
    """T62: indexed shortlist and exhaustive catalog resolution stay equal."""
    scope = Scope("text", "full_name", "9606", "target")
    target = CatalogTarget(
        "1",
        (),
        None,
        None,
        "9606",
        ("alpha",),
        (),
        full_names=("alpha",),
    )
    ref = ReferenceCatalog(
        (IdentityEdge("1", scope, "alpha", P),),
        (),
        (),
        (),
        (Coverage(scope, True, P),),
        (),
        Limits(10, 10),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="ex013-t62",
        mapping_version="v",
        complete=True,
        catalog=(target,),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "alpha",
        (),
        ranked_text=True,
        extended_policy=True,
        ec_state="present",
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    indexed = resolve_match(
        query, pipeline._shortlist(query, snapshot), snapshot_complete=True
    )
    exhaustive = resolve_match(query, snapshot.catalog, snapshot_complete=True)
    assert indexed == exhaustive
    assert indexed.match_status == "matched"


def test_t67_draft_policy_and_candidate_contract_reject_approved_promotion() -> None:
    """T67: policy approval alone does not admit the draft candidate.

    The historical node ID is retained because the EX-013 passport cites it.
    """
    policy = json.loads((EXTENDED_V1 / "admission-policy.json").read_bytes())
    parsed = validate_admission_policy(policy)
    assert (parsed.status, parsed.reviewer) == ("APPROVED", OWNER_ADMISSION_APPROVAL)
    path = EXTENDED_V1 / "candidate-profile.json"
    raw = path.read_bytes()
    candidate = json.loads(raw)
    assert candidate["acceptance"] is None
    assert candidate["curator_reviewed"] is False
    with pytest.raises(ValueError, match="schema"):
        load_profile(path, hashlib.sha256(raw).hexdigest(), require_acceptance=True)


def test_t68_live_production_load_of_isolated_candidate_fails_closed(
    tmp_path: Path,
) -> None:
    """T68: isolated candidate cannot be opened under production usage."""
    import csv

    from bioetl.infrastructure.adapters.iuphar._extended_candidate import (
        load_isolated_extended_candidate,
    )
    from scripts.ops.generate_iuphar_extended_candidate import HEADERS, build, encoded

    root = tmp_path / "extended-v1"
    source = tmp_path / "2026.3.1" / "sources" / "reviewed"
    root.mkdir()
    source.mkdir(parents=True)
    for name, headers in HEADERS.items():
        with (source / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=headers)
            writer.writeheader()
            writer.writerow(
                {
                    "family_id": "01",
                    "family_name": "Family",
                    "target_id": "3",
                    "Type_name": "Type",
                    "type_index": "x",
                }
            )
    snapshot, profile = build(source)
    (root / "snapshot.json").write_bytes(encoded(snapshot))
    path = root / "candidate-profile.json"
    path.write_bytes(encoded(profile))
    digest = digest_bytes(path.read_bytes())
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_isolated_extended_candidate(
            path,
            digest,
            usage="production",
            limits=Limits(max_records=100, max_candidates=10),
        )


def test_t71_closed_gold_history_rejects_invented_v33_provenance() -> None:
    """T71: closed V31 history cannot gain invented V33 classification fields."""
    fields = ("target_id", *classification_fields("3.1.0"))
    old = dict.fromkeys(classification_fields("3.1.0"))
    old.update(
        target_id="CHEMBL1",
        entity_id="x",
        _version=1,
        _is_current=False,
        _valid_from="2020-01-01T00:00:00Z",
        _valid_to="2021-01-01T00:00:00Z",
    )
    old["content_hash"] = scoped_target_hash(
        old, fields, target_v31_normalization_profile()
    )
    new = {
        **old,
        **dict.fromkeys(
            set(classification_fields("3.3.0")) - set(classification_fields("3.1.0"))
        ),
    }
    _verify_v33_closed_gold_history([old], [new], ("target_id",), "V31")
    added = set(classification_fields("3.3.0")) - set(classification_fields("3.1.0"))
    forged = {**new, next(iter(added)): "invented"}
    with pytest.raises(ValueError, match="provenance"):
        _verify_v33_closed_gold_history([old], [forged], ("target_id",), "V31")
    # Destination hash still uses the V33 profile surface for completeness.
    assert target_v33_normalization_profile() is not None


def test_t79_independent_label_method_scope_candidates_remain_draft() -> None:
    """T79: EX-013 label corpus exposes method/scope candidates without PASS."""
    artifact = json.loads((EXTENDED_V1 / "ex013-labels-candidates.json").read_bytes())
    assert artifact["status"] == "DRAFT_UNREVIEWED"
    assert artifact["artifact"] == "ex013_source_backed_candidate_labels"
    methods = {row["method_candidate"] for row in artifact["labels"]}
    scopes = {row["species"] for row in artifact["labels"]}
    assert methods
    assert scopes
    assert "PASS" not in json.dumps(artifact)
    assert "accepted" not in artifact["status"].lower()
    policy = validate_admission_policy(
        json.loads((EXTENDED_V1 / "admission-policy.json").read_bytes())
    )
    assert (policy.status, policy.reviewer) == ("APPROVED", OWNER_ADMISSION_APPROVAL)
    assert methods.isdisjoint({method.name for method in policy.methods})
