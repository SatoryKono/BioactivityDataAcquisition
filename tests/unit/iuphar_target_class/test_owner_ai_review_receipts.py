"""Synthetic AI evidence only; no fixture represents an actual owner signature."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from bioetl.infrastructure.adapters.iuphar import target_owner_ai_authority as ai
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_reconciliation import (
    _MAPPED_FIELDS,
    derive_ai_review_reconciliations,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
    verify_owner_release,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import NEUTRAL
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    _EvidenceReference,
    _validate_review_release,
)
from tests.unit.iuphar_target_class._owner_signed_review_fixtures import (
    _OWNER,
    _bytes,
    _canonical,
    _csv,
    _receipt_fixture,
    _sha,
)
from tests.unit.iuphar_target_class.test_target_candidate_policy import policy as policy

pytestmark = pytest.mark.unit
_TIME = "2026-12-23T02:00:00Z"
_REVIEWER = "synthetic-ai-actor"
_DISPLAY = "synthetic AI CSV label"
_OWNER_ACTOR = "synthetic-owner"
_AI_ONLY = "HOLD_AI_ONLY_NO_HUMAN_AUTHORITY"


def _jsonl(rows):
    return b"\n".join(_bytes(row) for row in rows) + b"\n"


def _bundle(files):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return stream.getvalue()


def _sources(cards):
    targets, proteins = [], []
    for card in cards:
        targets.append(
            {
                "target_chembl_id": card["target_id"],
                "tax_id": card["taxon"],
                "target_type": card["type"],
                "target_components": [
                    {
                        "accession": card["accession"],
                        "component_id": card["component_id"],
                    }
                ],
            }
        )
        proteins.append(
            {
                "primaryAccession": card["accession"],
                "organism": {"taxonId": card["taxon"]},
                "comments": [{"text": "synthetic test evidence"}],
            }
        )
    files = {
        "raw/chembl.json": _bytes({"targets": targets}),
        "raw/uniprot.json": _bytes({"results": proteins}),
    }
    inventory = {name: _sha(raw) for name, raw in files.items()}
    return files, inventory


def _source_reference(name, index, inventory):
    prefix = "targets" if name == "chembl" else "results"
    path = f"raw/{name}.json"
    return {
        "file": path,
        "sha256": inventory[path],
        "json_pointer": f"/{prefix}/{index}",
    }


def _ai_outputs(blank, frozen, selected, inventory):
    primary, mapped, first_rows, mapped_rows = [], [], [], []
    for index, card in enumerate(blank):
        key = card["target_id"]
        neutral = {name: card[name] for name in ("review_card_id", *NEUTRAL)}
        primary.append(
            {
                **card,
                "reviewer": _DISPLAY,
                "review_type": ai.AI_REVIEW_TYPE,
                "identity_verdict": "HOLD",
                "parent_verdict": "HOLD",
                "subclass_verdict": "HOLD",
                "approval": "HOLD",
            }
        )
        records = {
            name: _source_reference(name, index, inventory)
            for name in ("chembl", "uniprot")
        }
        first_rows.append(
            {
                "review_card_id": card["review_card_id"],
                "identity": neutral,
                "identity_assessment": {"provider_identity_match": key in frozen},
                "source_records": records,
                "authority_verdict": _AI_ONLY,
                "human_signed": False,
            }
        )
        approved = key == selected
        parent = frozen[key].request.proposed_class if approved else ""
        label = frozen[key].approved_label if approved else ""
        variants = (
            [
                {
                    "parent": parent,
                    "subclass": label,
                    "evidence_tier": 3,
                    "superseded_by": [],
                }
            ]
            if approved
            else []
        )
        candidates = (
            [
                {
                    "parent": parent,
                    "subclass": label,
                    "evidence_tier": 3,
                    "evidence": [
                        {
                            **records["uniprot"],
                            "json_pointer": records["uniprot"]["json_pointer"]
                            + "/comments/0",
                        }
                    ],
                }
            ]
            if approved
            else []
        )
        status = "SUPPORTED_EXACT_EXPERIMENTAL" if approved else "HOLD_LOW_EVIDENCE"
        common = {
            "scientific_disposition": status,
            "authority_disposition": _AI_ONLY,
            "candidate_parent": parent,
            "candidate_primary_subclass": label,
        }
        mapped.append(
            {
                **neutral,
                **common,
                "supported_exact_variants_json": json.dumps(variants),
                "candidate_variants_json": json.dumps(candidates),
                "ec_activity_groups_json": "{}",
                "multifunctional_groups_json": "[]",
                "contraindications": "",
                "literature_review_note": "Synthetic test-only result",
            }
        )
        mapped_rows.append(
            {
                "review_card_id": card["review_card_id"],
                "identity": neutral,
                "frozen_source_records": records,
                "assessment": {
                    **common,
                    "supported_exact_variants": variants,
                    "candidate_variants": candidates,
                    "ec_group_assessment": {},
                    "multifunctional_groups": [],
                },
            }
        )
    return (
        _csv(tuple(blank[0]), primary),
        _jsonl(first_rows),
        _csv(_MAPPED_FIELDS, mapped),
        _jsonl(mapped_rows),
    )


def _synthetic_policy(monkeypatch):
    original, proposal = _sha(b"synthetic original"), _sha(b"synthetic proposal")
    raw = _bytes(
        {
            "schema": "bioetl_owner_ai_review_policy_approval_v1",
            "status": "APPROVED",
            "decision": "APPROVED_POLICY_IMPLEMENTATION_AND_ISSUE_CRITERIA",
            "owner_actor": _OWNER_ACTOR,
            "owner_github_id": 42,
            "original_decision_sha256": original,
            "proposal_sha256": proposal,
            "scope_issues": [15158, 15159, 15151],
            "qualification_write_approved": False,
            "production_cutover_approved": False,
            "human_review_signature": False,
            "owner_approval_reference": "synthetic-test-only",
            "decision_recorded_utc": _TIME,
        }
    )
    monkeypatch.setattr(ai, "AI_POLICY_PIN", _sha(raw))
    monkeypatch.setattr(ai, "AI_POLICY_OWNER_GITHUB_ID", 42)
    monkeypatch.setattr(ai, "_ORIGINAL_DECISION_PIN", original)
    monkeypatch.setattr(ai, "_POLICY_PROPOSAL_SHA256", proposal)
    return raw


def _certify(review, gate, artifacts, *, coordinator=_OWNER_ACTOR):
    # Test-only coordinator attestation tied to exact synthetic AI bytes.
    pins = ai.ai_input_pins(artifacts)
    authority = {
        "schema": "bioetl_owner_ai_review_authority_v1",
        "status": "VERIFIED",
        "reviewer_kind": ai.AI_REVIEWER_KIND,
        "independence_verified": True,
        "result_frozen_before_reconciliation": True,
        "human_review_signature": False,
        "owner_actor": _OWNER_ACTOR,
        "independent_reviewer": _REVIEWER,
        "scientific_reviewer": _REVIEWER,
        "coordinator_actor": coordinator,
        "coordinator_attested_at_utc": _TIME,
        "authority_reference": "synthetic authority reference",
        "reconciliation_reference": "synthetic reconciliation reference",
        "normalized_decisions_sha256": review["normalized_decisions_sha256"],
        **pins,
    }
    artifacts = replace(artifacts, authority_evidence=_bytes(authority))
    review.update(
        pins,
        authority_evidence_sha256=_sha(artifacts.authority_evidence),
        coordinator_actor=coordinator,
    )
    gate["review_release_sha256"] = _sha(_bytes(review))
    return artifacts


def _fixture(policy, monkeypatch):
    human_review, gate, selected, frozen, human = _receipt_fixture(policy)
    chosen = selected["SYNC_WORKING_SUBCLASS"]
    blank = list(csv.DictReader(io.StringIO(human.blinded_cards_csv.decode())))
    files, inventory = _sources(blank)
    primary, first, mapped, evidence = _ai_outputs(blank, frozen, chosen, inventory)
    policy_approval = _synthetic_policy(monkeypatch)
    monkeypatch.setattr(ai, "AI_BLINDED_ZIP_PIN", _sha(human.blinded_archive))
    artifacts = ai.OwnerAIReviewArtifacts(
        human.blinded_archive,
        human.blinded_cards_csv,
        human.case_map,
        b"",
        policy_approval,
        b"synthetic attestation placeholder",
        b"synthetic run placeholder",
        primary,
        first,
        mapped,
        evidence,
        _bytes({"schema": "bioetl_owner_ai_source_manifest_v1", "files": inventory}),
        _bundle(files),
    )
    pins = ai.ai_input_pins(artifacts)
    run = {
        "schema": "bioetl_owner_ai_review_run_v1",
        "status": "FROZEN",
        "reviewer_kind": ai.AI_REVIEWER_KIND,
        "reviewer_actor": _REVIEWER,
        "primary_csv_reviewer": _DISPLAY,
        "prior_exposure": "NO_OWNER_DECISIONS_OR_PRIVATE_MAP",
        "input_cards_count": 982,
        "human_review_signature": False,
        "model_name": "synthetic",
        "runtime_environment": {"synthetic": True},
        "runtime_model_id": None,
        "runtime_model_id_status": "UNAVAILABLE",
        "methodology": "synthetic",
        "conflict_disclosure": "synthetic",
        "source_tools": ["synthetic retrieval"],
        "actual_source_requests": 1,
        "started_at_utc": _TIME,
        "completed_at_utc": _TIME,
        "frozen_at_utc": _TIME,
        **{
            key: value
            for key, value in pins.items()
            if key
            not in {
                "case_map_sha256",
                "policy_approval_sha256",
                "coordinator_attestation_sha256",
                "ai_run_receipt_sha256",
            }
        },
    }
    artifacts = replace(artifacts, ai_run_receipt=_bytes(run))
    derived = derive_ai_review_reconciliations(_OWNER.read_bytes(), policy, artifacts)
    assert (
        len(derived) == 979
        and sum(row.verdict == "APPROVED" for row in derived.values()) == 1
    )
    decisions = list(human_review["decisions"])
    for decision in decisions:
        row = derived[decision["target_id"]]
        decision.update(
            {
                key: getattr(row, key)
                for key in (
                    "review_card_id",
                    "verdict",
                    "independent_evidence_sha256",
                    "reason_source_field",
                    "reason",
                )
            }
        )
    review = {
        key: human_review[key]
        for key in (
            "owner_release_sha256",
            "review_package_sha256",
            "candidate_sha256",
            "baseline_sha256",
            "profile_sha256",
            "review_reference",
        )
    }
    review.update(
        schema=ai.AI_REVIEW_SCHEMA,
        authority=ai.AI_REVIEW_AUTHORITY,
        status="FINAL",
        reviewer_kind=ai.AI_REVIEWER_KIND,
        review_type=ai.AI_REVIEW_TYPE,
        owner_actor=_OWNER_ACTOR,
        independent_reviewer=_REVIEWER,
        scientific_reviewer=_REVIEWER,
        normalized_decisions_sha256=_sha(
            _canonical(sorted(decisions, key=lambda row: row["target_id"]))
        ),
        decisions=decisions,
    )
    attestation = {
        "schema": "bioetl_owner_ai_release_coordinator_attestation_v1",
        "decision": "ATTEST_RUN_AND_ACCEPT_CONCRETE_RELEASE_AFTER_IMPLEMENTATION_VERIFICATION",
        "owner_actor": _OWNER_ACTOR,
        "coordinator_actor": _OWNER_ACTOR,
        "owner_github_id": 42,
        "policy_approval_sha256": _sha(artifacts.policy_approval),
        "normalized_decisions_sha256": review["normalized_decisions_sha256"],
        "run_receipt_sha256": _sha(artifacts.ai_run_receipt),
        "cards": 982,
        "source_members": len(files),
        "owner_rows": 979,
        "scientific_approved": 1,
        "scientific_hold": 978,
        "identity_eligible_non_noop": 1,
        "human_review_signature": False,
        "qualification_write_approved": False,
        "production_cutover_approved": False,
        "approval_text": "synthetic",
        "question_call_id": "synthetic-call",
        "prepared_release_draft_sha256": _sha(b"synthetic draft"),
        "decided_at_utc": _TIME,
    }
    artifacts = replace(artifacts, coordinator_attestation=_bytes(attestation))
    gate["approved_decision_ids"] = []
    return review, gate, chosen, _certify(review, gate, artifacts)


def _verify(policy, review, gate, artifacts):
    return verify_owner_release(
        _OWNER.read_bytes(),
        policy,
        review_raw=_bytes(review),
        review_sha256=_sha(_bytes(review)),
        write_raw=_bytes(gate),
        write_sha256=_sha(_bytes(gate)),
        artifacts=artifacts,
    )


def test_ai_approved_result_remains_without_write_and_binds_separate_gate(
    policy, monkeypatch
):
    review, gate, target, artifacts = _fixture(policy, monkeypatch)
    release = _verify(policy, review, gate, artifacts)
    grant = release.authorizations[target]
    assert (
        grant.verdict == "APPROVED_NO_WRITE_GATE"
        and not grant.roles
        and not grant.signed_verdicts
    )
    assert (
        grant.reviewer_kind == ai.AI_REVIEWER_KIND
        and grant.ai_scientific_verdicts["provider_identity"] == "MATCHED"
    )
    decision = next(row for row in review["decisions"] if row["target_id"] == target)
    gate["approved_decision_ids"] = [decision["decision_id"]]
    assert (
        _verify(policy, review, gate, artifacts).authorizations[target].verdict
        == "APPLY"
    )


@pytest.mark.parametrize(
    "defect",
    [
        "policy",
        "attestation",
        "coordinator",
        "writer",
        "display-writer",
        "tampered-source",
        "incomplete-roster",
        "unreviewed-gate",
        "human-schema",
    ],
)
def test_ai_authority_refuses_inconsistent_or_missing_evidence(
    policy, monkeypatch, defect
):
    review, gate, target, artifacts = _fixture(policy, monkeypatch)
    if defect == "policy":
        artifacts = replace(artifacts, policy_approval=b"synthetic different policy")
        artifacts = _certify(review, gate, artifacts)
    elif defect == "attestation":
        value = json.loads(artifacts.coordinator_attestation)
        value["qualification_write_approved"] = True
        artifacts = _certify(
            review, gate, replace(artifacts, coordinator_attestation=_bytes(value))
        )
    elif defect == "coordinator":
        artifacts = _certify(review, gate, artifacts, coordinator=_REVIEWER)
    elif defect in {"writer", "display-writer"}:
        gate["write_admission_actor"] = _REVIEWER if defect == "writer" else _DISPLAY
    elif defect == "tampered-source":
        with ZipFile(io.BytesIO(artifacts.ai_source_bundle)) as zipped:
            files = {name: zipped.read(name) for name in zipped.namelist()}
        files["raw/uniprot.json"] += b" "
        replacement = replace(artifacts, ai_source_bundle=_bundle(files))
        run = json.loads(replacement.ai_run_receipt)
        run["ai_source_bundle_sha256"] = _sha(replacement.ai_source_bundle)
        replacement = replace(replacement, ai_run_receipt=_bytes(run))
        attestation = json.loads(replacement.coordinator_attestation)
        attestation["run_receipt_sha256"] = _sha(replacement.ai_run_receipt)
        artifacts = _certify(
            review,
            gate,
            replace(replacement, coordinator_attestation=_bytes(attestation)),
        )
    elif defect == "incomplete-roster":
        review["decisions"].pop()
        gate["review_release_sha256"] = _sha(_bytes(review))
    elif defect == "unreviewed-gate":
        refused = next(row for row in review["decisions"] if row["target_id"] != target)
        gate["approved_decision_ids"] = [refused["decision_id"]]
    else:
        review.update(
            schema="bioetl_owner_independent_review_v2",
            authority="formal-independent-scientific-adjudication",
        )
        gate["review_release_sha256"] = _sha(_bytes(review))
    with pytest.raises(ValueError):
        _verify(policy, review, gate, artifacts)


def test_mapped_evidence_for_another_protein_cannot_support_owner_operation(
    policy, monkeypatch
):
    _, _, target, artifacts = _fixture(policy, monkeypatch)
    evidence = list(map(json.loads, artifacts.ai_mapped_evidence.splitlines()))
    selected = next(row for row in evidence if row["identity"]["target_id"] == target)
    other = next(
        row
        for row in evidence
        if row["identity"]["accession"] != selected["identity"]["accession"]
    )
    selected["assessment"]["candidate_variants"][0]["evidence"] = [
        other["frozen_source_records"]["uniprot"]
    ]
    derived = derive_ai_review_reconciliations(
        _OWNER.read_bytes(),
        policy,
        replace(artifacts, ai_mapped_evidence=_jsonl(evidence)),
    )
    assert derived[target].verdict == "HOLD"


def test_v40_ai_release_requires_complete_actual_artifact_set(
    policy, monkeypatch, tmp_path
):
    review, gate, _, artifacts = _fixture(policy, monkeypatch)
    blobs = (
        artifacts.blinded_archive,
        artifacts.case_map,
        artifacts.authority_evidence,
        artifacts.policy_approval,
        artifacts.coordinator_attestation,
        artifacts.ai_run_receipt,
        artifacts.ai_primary_output,
        artifacts.ai_card_evidence,
        artifacts.ai_mapped_output,
        artifacts.ai_mapped_evidence,
        artifacts.ai_source_manifest,
        artifacts.ai_source_bundle,
    )

    def reference(name, raw):
        (tmp_path / name).write_bytes(raw)
        return _EvidenceReference(path=name, sha256=_sha(raw))

    review_ref = reference("review.json", _bytes(review))
    write_ref = reference("write.json", _bytes(gate))
    sources = [
        reference(name, raw)
        for name, raw in zip(ai.AI_ARTIFACT_FILES, blobs, strict=True)
    ]
    scope = SimpleNamespace(
        config_root=str(_OWNER.parents[3]),
        pins=SimpleNamespace(
            profile_sha256=policy.profile_sha256,
            candidate_admission_sha256=review["candidate_sha256"],
        ),
    )
    independent = SimpleNamespace(
        actor=_REVIEWER, authority=ai.AI_REVIEW_AUTHORITY, inputs=[review_ref, *sources]
    )
    release = SimpleNamespace(inputs=[write_ref])
    records = {"independent_review": independent, "owner_review_release": release}
    _validate_review_release(tmp_path, records, _OWNER_ACTOR, scope)
    independent.inputs.pop()
    with pytest.raises(ValueError, match="missing its separate exact source artifacts"):
        _validate_review_release(tmp_path, records, _OWNER_ACTOR, scope)


def test_v40_operational_review_rejects_owner_instruction_without_release(
    policy, monkeypatch, tmp_path
):
    review, gate, _, artifacts = _fixture(policy, monkeypatch)
    blobs = (
        artifacts.blinded_archive,
        artifacts.case_map,
        artifacts.authority_evidence,
        artifacts.policy_approval,
        artifacts.coordinator_attestation,
        artifacts.ai_run_receipt,
        artifacts.ai_primary_output,
        artifacts.ai_card_evidence,
        artifacts.ai_mapped_output,
        artifacts.ai_mapped_evidence,
        artifacts.ai_source_manifest,
        artifacts.ai_source_bundle,
    )

    def reference(name, raw):
        (tmp_path / name).write_bytes(raw)
        return _EvidenceReference(path=name, sha256=_sha(raw))

    review["schema"] = "bioetl_owner_human_qualification_v1"
    review["authority"] = "OWNER-INSTRUCTION-2026-12-24"
    review_ref = reference("review.json", _bytes(review))
    write_ref = reference("write.json", _bytes(gate))
    sources = [
        reference(name, raw)
        for name, raw in zip(ai.AI_ARTIFACT_FILES, blobs, strict=True)
    ]
    scope = SimpleNamespace(
        config_root=str(_OWNER.parents[3]),
        pins=SimpleNamespace(
            profile_sha256=policy.profile_sha256,
            candidate_admission_sha256=review["candidate_sha256"],
        ),
    )
    independent = SimpleNamespace(
        actor=_REVIEWER, authority=ai.AI_REVIEW_AUTHORITY, inputs=[review_ref, *sources]
    )
    release = SimpleNamespace(inputs=[write_ref])
    records = {"independent_review": independent, "owner_review_release": release}
    with pytest.raises(ValueError, match="independent scientific release"):
        _validate_review_release(tmp_path, records, _OWNER_ACTOR, scope)
