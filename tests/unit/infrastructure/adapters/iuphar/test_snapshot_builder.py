"""RF004 offline source contracts; all provider and review data are synthetic."""

from __future__ import annotations

import json

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile, load_snapshot_manifest
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from bioetl.infrastructure.storage.composite_replay_bundle import (
    publish_target_classifier,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    backup_target_dependencies,
    collect_target_dependencies,
)
from iuphar_target_class.identifier_roles import REVIEWED_CLASS_POLICY_VERSION
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.helpers.iuphar_snapshot import (
    synthetic_export_row,
    synthetic_reference_receipt,
    synthetic_snapshot_bundle,
    synthetic_snapshot_sources,
    write_fixture_json,
)

pytestmark = pytest.mark.unit


def _run(loaded, **fields):
    snapshot = loaded.snapshot
    return classify_batch(
        (RawTargetRow("synthetic-row", fields, "protein"),),
        snapshot=snapshot,
        provenance=RunProvenance(
            snapshot.snapshot_id,
            "bioetl-iuphar-input-v1",
            "plan-v1-r9",
            "3.1.0",
            loaded.retrieved_at,
            "frozen",
        ),
        run_id="synthetic-run",
    ).rows[0]


def _edit_scope(coverage, update):
    document = json.loads(coverage.read_bytes())
    update(document["scope"])
    review_path = coverage.parent / document["review"]["path"]
    review = json.loads(review_path.read_bytes())
    review["scope_sha256"] = sha256(canonical_json_bytes(document["scope"]))
    document["review"]["sha256"] = write_fixture_json(review_path, review)
    return write_fixture_json(coverage, document)


def test_builder_is_deterministic_and_preserves_raw_receipt_bytes(tmp_path):
    root_a, first = synthetic_snapshot_bundle(tmp_path / "a")
    root_b, second = synthetic_snapshot_bundle(tmp_path / "b")
    assert first.files == second.files
    assert first.snapshot_sha256 == second.snapshot_sha256
    assert first.profile_sha256 == second.profile_sha256
    for name, content in first.files.items():
        assert (root_a / name).read_bytes() == (root_b / name).read_bytes() == content
    original = tmp_path / "a/sources/official-fixture.csv"
    assert (
        root_a / "sources/acquisition/official-fixture.csv"
    ).read_bytes() == original.read_bytes()


def test_official_species_payload_preserves_raw_row_and_hash():
    from bioetl.infrastructure.adapters.iuphar._snapshot_payloads import (
        parse_target_species_payloads,
    )

    row = {
        "targetId": "123",
        "taxonId": "9606",
        "familyIds": ["456"],
        "name": "example",
        "providerExtra": {"nested": ["unchanged", 2]},
    }
    _, annotations = parse_target_species_payloads(canonical_json_bytes([row]))
    annotation = annotations[("123", "9606")]
    assert annotation.raw_payload is not None
    assert json.loads(annotation.raw_payload) == row
    assert annotation.payload_sha256 == sha256(annotation.raw_payload.encode("utf-8"))
    assert annotation.family_ids == ("456",)


@pytest.mark.parametrize("key", ["reference_bundle", "reference_catalog"])
def test_legacy_snapshot_rejects_unimplemented_reference_bundle(tmp_path, key):
    root, bundle = synthetic_snapshot_bundle(tmp_path)
    path = root / "snapshot.json"
    document = json.loads(path.read_bytes())
    document[key] = {"path": "unverified.json", "sha256": "a" * 64}
    digest = write_fixture_json(path, document)
    assert digest != bundle.snapshot_sha256
    with pytest.raises(ValueError, match="reference bundle is unsupported"):
        load_snapshot_manifest(path, digest)


@pytest.mark.parametrize("key", ["reference_catalog"])
@pytest.mark.parametrize("require_acceptance", [False, True])
def test_legacy_profile_rejects_unimplemented_reference_bundle(
    tmp_path, key, require_acceptance
):
    root, _ = synthetic_snapshot_bundle(tmp_path)
    path = root / "profile.json"
    document = json.loads(path.read_bytes())
    document[key] = {"path": "unverified.json", "sha256": "a" * 64}
    digest = write_fixture_json(path, document)
    with pytest.raises(ValueError, match="reference bundle is unsupported"):
        load_profile(path, digest, require_acceptance=require_acceptance)


@pytest.mark.parametrize("require_acceptance", [False, True])
def test_profile_rejects_missing_pinned_reference_bundle(tmp_path, require_acceptance):
    root, _ = synthetic_snapshot_bundle(tmp_path)
    path = root / "profile.json"
    document = json.loads(path.read_bytes())
    document["reference_bundle"] = {"path": "unverified.json", "sha256": "a" * 64}
    digest = write_fixture_json(path, document)
    with pytest.raises(FileNotFoundError):
        load_profile(path, digest, require_acceptance=require_acceptance)


def test_snapshot_rejects_unbound_supplemental_sources(tmp_path):
    root, _ = synthetic_snapshot_bundle(tmp_path)
    path = root / "snapshot.json"
    document = json.loads(path.read_bytes())
    document["supplemental_csvs"] = {}
    digest = write_fixture_json(path, document)
    with pytest.raises(ValueError, match="require pinned reviewed inputs"):
        load_snapshot_manifest(path, digest)


def test_v1_snapshot_rejects_unread_reviewed_inputs(tmp_path):
    path = tmp_path / "snapshot.json"
    digest = write_fixture_json(
        path,
        {
            "artifact": "bioetl_iuphar_snapshot",
            "schema_version": 1,
            "reviewed_inputs": {"path": "review.json", "sha256": "a" * 64},
        },
    )
    with pytest.raises(ValueError, match="unsupported by snapshot schema 1"):
        load_snapshot_manifest(path, digest)


def _assert_reviewed_snapshot_backup(workspace, profile_digest, reviewed_files):
    config = workspace / "target.yaml"
    config.write_text(
        json.dumps(
            {
                "target_classification": {
                    "mode": "shadow",
                    "snapshot_manifest": "reviewed/profile.json",
                    "snapshot_manifest_sha256": profile_digest,
                }
            }
        ),
        encoding="utf-8",
    )
    dependencies = collect_target_dependencies(workspace=workspace, configs=(config,))
    backups = backup_target_dependencies(
        workspace=workspace, dependencies=dependencies, destination=workspace / "backup"
    )
    for relative, content in reviewed_files.items():
        reference = f"backup/reviewed/{relative}"
        assert backups[reference] == sha256(content)
        assert (workspace / reference).read_bytes() == content


def test_reviewed_inputs_bind_local_class_and_supplements_without_changing_official(
    tmp_path,
):
    acquisition, acquisition_hash, coverage, coverage_hash = synthetic_snapshot_sources(
        tmp_path / "sources"
    )
    baseline = build_snapshot_bundle(
        acquisition=acquisition,
        acquisition_sha256=acquisition_hash,
        coverage=coverage,
        coverage_sha256=coverage_hash,
        output_dir=tmp_path / "baseline",
    )
    csv_sources = {
        "_IUPHAR_family.csv": b"family_id,family_name\n123,example\n",
        "_IUPHAR_target.csv": b"target_id,target_name\n2,example\n",
    }
    for name, raw in csv_sources.items():
        (tmp_path / name).write_bytes(raw)
    review = tmp_path / "review.json"
    review_hash = write_fixture_json(
        review,
        {
            "artifact": "bioetl_iuphar_reviewed_inputs",
            "schema_version": 1,
            "supplemental_source_sha256": {
                name: sha256(raw) for name, raw in csv_sources.items()
            },
            "supplemental_targets": [
                {
                    "targetId": "1",
                    "taxonId": "9606",
                    "reviewReference": "additional-reviewed-anchor",
                    "uniprotIds": ["P22222"],
                    "familyIds": ["471"],
                },
                {
                    "targetId": "2",
                    "taxonId": "9913",
                    "reviewReference": "synthetic-reviewed-row",
                    "uniprotIds": ["P34567"],
                },
                {
                    "targetId": "3",
                    "taxonId": "9606",
                    "reviewReference": "overlapping-anchor",
                    "uniprotIds": ["P12345"],
                },
            ],
            "local_classes": [
                {
                    "target_chembl_id": "CHEMBL2",
                    "taxon": "9913",
                    "primary_uniprot": "Q23456",
                    "effective_class": "Enzyme.Isomerase",
                    "origin": "ortholog",
                    "review_reference": "synthetic-reviewed-orthology",
                }
            ],
        },
    )
    out = tmp_path / "reviewed"
    bundle = build_snapshot_bundle(
        acquisition=acquisition,
        acquisition_sha256=acquisition_hash,
        coverage=coverage,
        coverage_sha256=coverage_hash,
        output_dir=out,
        matching_policy_version=REVIEWED_CLASS_POLICY_VERSION,
        reviewed_inputs=review,
        reviewed_inputs_sha256=review_hash,
        supplemental_csv_dir=tmp_path,
    )
    assert bundle.files["targets.json"] == baseline.files["targets.json"]
    assert bundle.snapshot_sha256 != baseline.snapshot_sha256
    loaded = load_profile(
        out / "profile.json", bundle.profile_sha256, require_acceptance=False
    )
    receipt = synthetic_reference_receipt(
        bundle.snapshot_sha256, root=out / "reference"
    )
    receipt["matching_policy_version"] = REVIEWED_CLASS_POLICY_VERSION
    receipt_sha256 = write_fixture_json(out / "receipt.json", receipt)
    enrich_profile = json.loads(bundle.files["profile.json"])
    enrich_profile["acceptance"] = {"path": "receipt.json", "sha256": receipt_sha256}
    enrich_sha256 = write_fixture_json(out / "enrich-profile.json", enrich_profile)
    admitted = load_profile(out / "enrich-profile.json", enrich_sha256)
    assert admitted.acceptance_sha256 == receipt_sha256
    assert admitted.matching_policy_version == REVIEWED_CLASS_POLICY_VERSION
    assert admitted.profile_sha256 != bundle.profile_sha256
    replay = tmp_path / "replay"
    sealed_profile, sealed_files = publish_target_classifier(
        replay, out / "enrich-profile.json", enrich_sha256
    )
    assert sealed_files["target-classifier/reviewed-inputs.json"] == review_hash
    for name, raw in csv_sources.items():
        assert sealed_files[f"target-classifier/sources/reviewed/{name}"] == sha256(raw)
    replay_profile = load_profile(
        replay / sealed_profile, enrich_sha256, require_acceptance=True
    )
    assert replay_profile.acceptance_sha256 == receipt_sha256
    assert replay_profile.snapshot.snapshot == admitted.snapshot.snapshot
    _assert_reviewed_snapshot_backup(
        tmp_path,
        bundle.profile_sha256,
        {
            "reviewed-inputs.json": review.read_bytes(),
            **{f"sources/reviewed/{name}": raw for name, raw in csv_sources.items()},
        },
    )
    snapshot = loaded.snapshot.snapshot
    assert ("2", "9913") in snapshot.species_annotations
    assert ("3", "9606") not in snapshot.species_annotations
    common = {"target_chembl_id": "CHEMBL2", "organism": "9913", "name": "Example"}
    rows = (
        RawTargetRow("reviewed", {**common, "uniprot": "Q23456"}, "protein"),
        RawTargetRow("wrong-accession", {**common, "uniprot": "Q23457"}, "protein"),
    )
    provenance = RunProvenance(
        snapshot.snapshot_id,
        "bioetl-iuphar-input-v1",
        "plan-v1-r9",
        "3.1.0",
        loaded.snapshot.retrieved_at,
        "frozen",
        matching_policy_version=REVIEWED_CLASS_POLICY_VERSION,
    )

    def classify(items):
        return classify_batch(
            items, snapshot=snapshot, provenance=provenance, run_id="synthetic-run"
        ).rows

    result, other = classify(rows)
    assert result.result.effective_class == "Enzyme.Isomerase"
    assert result.result.matched_target_id is None
    assert other.result.effective_class is None
    assert other.result.match_status == "source_unavailable"
    assert classify(rows[::-1]) == (result, other)
    assert classify(rows[:1]) == (result,)
    (alias,) = classify(
        (
            RawTargetRow(
                "additional-anchor",
                {"organism": "9606", "uniprot": "P22222"},
                "protein",
            ),
        )
    )
    assert alias.result.matched_target_id == "1"
    assert alias.result.iuphar_class == "Receptor"
    assert any(
        item.source_id == "reviewed_supplement"
        and "additional-reviewed-anchor" in item.content
        for item in alias.evidence.records
    )
    (new_species_match,) = classify(
        (
            RawTargetRow(
                "reviewed-variant", {"organism": "9913", "uniprot": "P34567"}, "protein"
            ),
        )
    )
    assert new_species_match.result.matched_target_id == "2"
    (ec_first,) = classify(
        (
            RawTargetRow(
                "ortholog-with-ec",
                {**common, "uniprot": "Q23456", "ec": "3.1.26.n2"},
                "protein",
            ),
        )
    )
    assert ec_first.result.effective_source == "ec_rule"
    assert ec_first.result.matched_target_id is None
    assert any(
        item.source_id == "reviewed_target_orthology"
        and "synthetic-reviewed-orthology" in item.content
        for item in ec_first.evidence.records
    )
    supplemental = out / "sources/reviewed/_IUPHAR_target.csv"
    supplemental.write_bytes(b"modified")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_snapshot_manifest(out / "snapshot.json", bundle.snapshot_sha256)
    supplemental.write_bytes(csv_sources[supplemental.name])
    (out / "reviewed-inputs.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_snapshot_manifest(out / "snapshot.json", bundle.snapshot_sha256)


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({}, "no exact identity anchor"),
        ({"uniprotIds": ["P34567"], "type": "enzyme"}, "family-only"),
    ],
)
def test_builder_rejects_invalid_reviewed_target_before_publication(
    tmp_path, fields, error
):
    acquisition, acquisition_hash, coverage, coverage_hash = synthetic_snapshot_sources(
        tmp_path / "sources"
    )
    review_hash = write_fixture_json(
        tmp_path / "review.json",
        {
            "artifact": "bioetl_iuphar_reviewed_inputs",
            "schema_version": 1,
            "supplemental_source_sha256": {
                "_IUPHAR_family.csv": "1" * 64,
                "_IUPHAR_target.csv": "2" * 64,
            },
            "supplemental_targets": [
                {
                    "targetId": "2",
                    "taxonId": "9913",
                    "reviewReference": "synthetic",
                    **fields,
                }
            ],
            "local_classes": [],
        },
    )
    with pytest.raises(ValueError, match=error):
        build_snapshot_bundle(
            acquisition=acquisition,
            acquisition_sha256=acquisition_hash,
            coverage=coverage,
            coverage_sha256=coverage_hash,
            output_dir=tmp_path / "rejected",
            matching_policy_version=REVIEWED_CLASS_POLICY_VERSION,
            reviewed_inputs=tmp_path / "review.json",
            reviewed_inputs_sha256=review_hash,
        )
    assert not (tmp_path / "rejected").exists()


def test_scope_review_evidence_is_verified_and_copied(tmp_path):
    sources = synthetic_snapshot_sources(tmp_path / "sources")
    acquisition, acquisition_hash, coverage, _ = sources
    document = json.loads(coverage.read_bytes())
    review_path = coverage.parent / document["review"]["path"]
    evidence = coverage.parent / "eligibility.txt"
    evidence.write_bytes(b"Synthetic independently supplied eligibility proof")
    review = json.loads(review_path.read_bytes())
    review["evidence_references"] = [
        {"path": evidence.name, "sha256": sha256(evidence.read_bytes())}
    ]
    document["review"]["sha256"] = write_fixture_json(review_path, review)
    coverage_hash = write_fixture_json(coverage, document)
    bundle = build_snapshot_bundle(
        acquisition=acquisition,
        acquisition_sha256=acquisition_hash,
        coverage=coverage,
        coverage_sha256=coverage_hash,
        output_dir=tmp_path / "published",
    )
    assert bundle.files["sources/coverage/eligibility.txt"] == evidence.read_bytes()
    evidence.write_bytes(b"Changed after review")
    with pytest.raises(ValueError, match="digest mismatch"):
        build_snapshot_bundle(
            acquisition=acquisition,
            acquisition_sha256=acquisition_hash,
            coverage=coverage,
            coverage_sha256=coverage_hash,
            output_dir=tmp_path / "rejected",
        )
    assert not (tmp_path / "rejected").exists()


def test_builder_keeps_public_identity_with_three_distinct_species(tmp_path):
    root, bundle = synthetic_snapshot_bundle(
        tmp_path, species=("9606", "10116", "10090")
    )
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    assert {row.target_id for row in loaded.snapshot.catalog} == {"1"}
    assert len(loaded.snapshot.catalog) == 3
    assert set(loaded.snapshot.species_annotations) == {
        ("1", "9606"),
        ("1", "10116"),
        ("1", "10090"),
    }
    assert (
        loaded.snapshot.admission_complete is True and loaded.snapshot.complete is True
    )
    for taxon, accession in [
        ("9606", "P12345"),
        ("10116", "Q12345"),
        ("10090", "Q99999"),
    ]:
        result = _run(loaded, target_id="1", uniprot=accession, organism=taxon)
        assert result.result.matched_target_id == "1"
        assert result.annotation is not None
        assert result.annotation.taxon == taxon
        assert result.result.iuphar_class == "Receptor"
        assert result.annotation.type_raw is None
        assert len(result.candidates) == len(
            {(item.target_id, item.match_method) for item in result.candidates}
        )


def test_same_provider_id_cannot_hide_cross_species_accession_conflict(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path, species=("9606", "10116"))
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    result = _run(loaded, target_id="1", uniprot="Q12345", organism="9606")
    assert result.result.match_status == "identity_conflict"
    assert result.result.iuphar_class is None


def test_species_ambiguous_explicit_id_requires_taxon_but_unique_accession_can_resolve(
    tmp_path,
):
    root, bundle = synthetic_snapshot_bundle(tmp_path, species=("9606", "10116"))
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    assert _run(loaded, target_id="1").result.match_status == "insufficient_input"
    resolved = _run(loaded, target_id="1", uniprot="Q12345")
    assert resolved.result.match_status == "matched"
    assert resolved.annotation is not None
    assert resolved.annotation.taxon == "10116"


def test_csv_type_is_family_evidence_and_mixed_families_are_preserved(tmp_path):
    rows = [
        synthetic_export_row(target_id="498", family_id="78", family_type="vgic"),
        synthetic_export_row(target_id="498", family_id="471", family_type="enzyme"),
    ]
    root, bundle = synthetic_snapshot_bundle(tmp_path, rows=rows)
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    row = _run(loaded, target_id="498", organism="9606")
    assert row.annotation is not None
    assert row.annotation.type_raw is None
    assert set(row.annotation.family_ids) == {"78", "471"}
    assert row.result.iuphar_class is None
    assert set(row.result.iuphar_class_candidates) == {"Ion Channel", "Enzyme"}
    audit = json.loads((root / "projection-audit.json").read_bytes())
    assert audit["raw_row_count"] == 2 and audit["species_variant_count"] == 1


def test_exclusions_keep_full_raw_accounting_without_false_absence(tmp_path):
    rows = [synthetic_export_row(), synthetic_export_row(target_id="2")]
    root, bundle = synthetic_snapshot_bundle(tmp_path, rows=rows, included=("1",))
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    assert loaded.completeness.complete and loaded.completeness.publishable
    assert loaded.snapshot.admission_complete is True
    assert (
        loaded.snapshot.complete is False and not loaded.completeness.allows_not_found
    )
    assert (
        _run(loaded, target_id="2", organism="9606").result.match_status
        == "source_unavailable"
    )
    assert (
        _run(loaded, target_id="999", organism="9606").result.match_status
        == "source_unavailable"
    )
    audit = json.loads((root / "projection-audit.json").read_bytes())
    assert audit["raw_provider_target_count"] == 2
    assert audit["included_source_records"] == {"1": [1]}
    assert audit["excluded_targets"][0]["source_records"] == [2]


def test_missing_species_identity_is_unknown_not_assigned_to_human(tmp_path):
    row = synthetic_export_row()
    row.update({"Rat SwissProt": "", "Rat Entrez Gene": "", "RGD symbol": ""})
    root, bundle = synthetic_snapshot_bundle(
        tmp_path, rows=[row], species=("9606", "10116")
    )
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    assert set(loaded.snapshot.species_annotations) == {("1", "9606")}
    assert not loaded.completeness.allows_not_found
    assert (
        _run(loaded, target_id="1", organism="10116").result.match_status
        == "source_unavailable"
    )
    assert (
        _run(loaded, target_id="99", organism="10116").result.match_status
        == "source_unavailable"
    )


def test_unverified_manifest_flags_cannot_override_source_coverage(tmp_path):
    root, bundle = synthetic_snapshot_bundle(
        tmp_path,
        rows=[synthetic_export_row(), synthetic_export_row(target_id="2")],
        included=("1",),
    )
    document = json.loads((root / "snapshot.json").read_bytes())
    document.update(
        complete=True,
        pagination_complete=True,
        allows_not_found=True,
        coverage_approval_reference="forged",
    )
    digest = write_fixture_json(root / "modified-snapshot.json", document)
    loaded = load_snapshot_manifest(root / "modified-snapshot.json", digest)
    assert not loaded.snapshot.complete and not loaded.completeness.allows_not_found


def test_acquisition_mutation_refuses_publication_before_output_creation(tmp_path):
    acquisition, acquisition_hash, coverage, coverage_hash = synthetic_snapshot_sources(
        tmp_path / "source"
    )
    (acquisition.parent / "official-fixture.csv").write_bytes(b"modified")
    output = tmp_path / "output"
    with pytest.raises(ValueError, match="digest mismatch"):
        build_snapshot_bundle(
            acquisition=acquisition,
            acquisition_sha256=acquisition_hash,
            coverage=coverage,
            coverage_sha256=coverage_hash,
            output_dir=output,
        )
    assert not output.exists()


def test_reviewed_scope_must_account_for_every_raw_provider_target(tmp_path):
    acquisition, acquisition_hash, coverage, _ = synthetic_snapshot_sources(
        tmp_path / "source",
        rows=[synthetic_export_row(), synthetic_export_row(target_id="2")],
        included=("1",),
    )
    coverage_hash = _edit_scope(
        coverage, lambda scope: scope.update(excluded_targets=[])
    )
    with pytest.raises(ValueError, match="every raw provider identity"):
        build_snapshot_bundle(
            acquisition=acquisition,
            acquisition_sha256=acquisition_hash,
            coverage=coverage,
            coverage_sha256=coverage_hash,
            output_dir=tmp_path / "output",
        )


def test_scope_changes_require_new_independent_review_digest(tmp_path):
    acquisition, acquisition_hash, coverage, _ = synthetic_snapshot_sources(
        tmp_path / "source"
    )
    document = json.loads(coverage.read_bytes())
    document["scope"]["expected_variant_count"] = 1000
    coverage_hash = write_fixture_json(coverage, document)
    with pytest.raises(ValueError, match="another scope"):
        build_snapshot_bundle(
            acquisition=acquisition,
            acquisition_sha256=acquisition_hash,
            coverage=coverage,
            coverage_sha256=coverage_hash,
            output_dir=tmp_path / "output",
        )


def test_species_gene_id_can_anchor_without_a_swissprot_accession(tmp_path):
    row = synthetic_export_row()
    row["Human SwissProt"] = ""
    root, bundle = synthetic_snapshot_bundle(tmp_path, rows=[row])
    loaded = load_snapshot_manifest(root / "snapshot.json", bundle.snapshot_sha256)
    result = _run(loaded, gene_id="10", organism="9606")
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"
    assert result.result.iuphar_class == "Receptor"


def test_inconsistent_identity_across_family_rows_is_not_silently_deduplicated(
    tmp_path,
):
    first = synthetic_export_row()
    second = synthetic_export_row(family_id="2")
    second["HGNC symbol"] = "DIFFERENT_GENE"
    with pytest.raises(ValueError, match="conflicting provider identity"):
        synthetic_snapshot_bundle(tmp_path, rows=[first, second])
    assert not (tmp_path / "bundle").exists()


def test_complex_target_needs_an_explicit_reviewed_exclusion(tmp_path):
    row = synthetic_export_row()
    row["Subunit id"] = "2|3"
    with pytest.raises(ValueError, match="subunit/complex target"):
        synthetic_snapshot_bundle(tmp_path, rows=[row])
    assert not (tmp_path / "bundle").exists()


def test_self_consistent_rehash_cannot_replace_the_source_derived_projection(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path)
    rows = json.loads((root / "targets.json").read_bytes())
    rows[0]["geneId"] = "999"
    target_hash = write_fixture_json(root / "targets.json", rows)
    document = json.loads((root / "snapshot.json").read_bytes())
    document["targets"]["sha256"] = target_hash
    snapshot_hash = write_fixture_json(root / "snapshot.json", document)
    with pytest.raises(ValueError, match="verified official source projection"):
        load_snapshot_manifest(root / "snapshot.json", snapshot_hash)


def test_legacy_receipt_cannot_activate_a_new_source_verified_profile(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path)
    receipt_hash = write_fixture_json(
        root / "legacy-receipt.json",
        {"artifact": "bioetl_iuphar_acceptance", "schema_version": 1},
    )
    document = json.loads((root / "profile.json").read_bytes())
    document["acceptance"] = {"path": "legacy-receipt.json", "sha256": receipt_hash}
    digest = write_fixture_json(root / "enrich-profile.json", document)
    with pytest.raises(ValueError, match="reference acceptance schema 2"):
        load_profile(root / "enrich-profile.json", digest)


def test_published_bundle_is_immutable_and_new_enrich_needs_receipt2(tmp_path):
    acquisition, acquisition_hash, coverage, coverage_hash = synthetic_snapshot_sources(
        tmp_path / "source"
    )
    output = tmp_path / "output"
    bundle = build_snapshot_bundle(
        acquisition=acquisition,
        acquisition_sha256=acquisition_hash,
        coverage=coverage,
        coverage_sha256=coverage_hash,
        output_dir=output,
    )
    before = {name: (output / name).read_bytes() for name in bundle.files}
    with pytest.raises(FileExistsError):
        build_snapshot_bundle(
            acquisition=acquisition,
            acquisition_sha256=acquisition_hash,
            coverage=coverage,
            coverage_sha256=coverage_hash,
            output_dir=output,
        )
    assert all(
        (output / name).read_bytes() == content for name, content in before.items()
    )
    with pytest.raises(ValueError, match="requires executed"):
        load_profile(output / "profile.json", bundle.profile_sha256)


def test_thin_cli_publishes_verified_offline_snapshot(tmp_path, capsys):
    from scripts.engineering.qa.iuphar_snapshot_build import main

    acquisition, acquisition_hash, coverage, coverage_hash = synthetic_snapshot_sources(
        tmp_path / "sources"
    )
    output = tmp_path / "bundle"
    assert (
        main(
            [
                "--acquisition",
                str(acquisition),
                "--acquisition-sha256",
                acquisition_hash,
                "--coverage",
                str(coverage),
                "--coverage-sha256",
                coverage_hash,
                "--output-dir",
                str(output),
            ]
        )
        == 0
    )
    loaded = load_profile(
        output / "profile.json",
        sha256((output / "profile.json").read_bytes()),
        require_acceptance=False,
    )
    assert loaded.snapshot.completeness.complete
    assert loaded.snapshot.manifest["annotation_capability"] == "family_only"
    assert "profile_sha256=" in capsys.readouterr().out
