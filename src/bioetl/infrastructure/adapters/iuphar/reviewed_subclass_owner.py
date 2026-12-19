"""Normalize owner CSV rows and bind matching Gold prior state."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from iuphar_target_class.primary_component import primary_component_form

from .reviewed_subclass_types import EXPECTED_PACKETS, EXPECTED_RAW_SHA, ReviewDecision
from .reviewed_subclass_validation import validate_decision


def normalize_owner_row(row: dict[str, str]) -> ReviewDecision:
    """Translate the original owner CSV, preserving label history and packet origin."""
    packet = row["approval_batch"]
    key = row["target_id"]
    _require_owner_identity(row, packet, key)
    _require_owner_approval(row)
    field, raw, canonical = _owner_labels(row, packet)
    return validate_decision(
        dict(
            row,
            decision_id=f"RF101:1.0.0:{key}",
            version="1.0.0",
            operation="FILL_MISSING",
            packet=packet,
            source_field=field,
            proposed_label=raw,
            canonical_label=canonical,
            target_type="SINGLE PROTEIN",
            accession=row["uniprot_accession"],
            source_snapshot_id=EXPECTED_RAW_SHA,
            evidence_refs=f"rf005c-user-approved-979.csv#{key}",
            evidence_sha256=EXPECTED_RAW_SHA,
            author="owner",
            decided_at=row.get("approval_utc") or row["approval_date"],
        )
    )


def _require_owner_identity(row: dict[str, str], packet: str, key: str) -> None:
    if packet not in EXPECTED_PACKETS or row["entity_id"] != "chembl:" + key:
        raise ValueError("invalid packet or entity")


def _require_owner_approval(row: dict[str, str]) -> None:
    if (row["user_approval"], row["production_admitted"], row["approval_date"]) != (
        "USER_APPROVED",
        "0",
        "2026-12-18",
    ):
        raise ValueError("invalid owner approval")
    if row["in_l2c"] not in ("0", "1") or row["review_conflict"] not in ("0", "1"):
        raise ValueError("invalid review flags")


def _owner_labels(row: dict[str, str], packet: str) -> tuple[str, str, str]:
    field = "ec_class" if packet == "EC_343" else "proposed_only"
    raw = row[field]
    canonical = (
        "G protein-coupled receptors" if packet == "GPCR_42" and raw == "GPCR" else raw
    )
    if not raw.strip() or row["approved_subclass"] != canonical:
        raise ValueError("raw label mismatch")
    _require_packet_evidence(row, packet, raw)
    return field, raw, canonical


def _require_packet_evidence(row: dict[str, str], packet: str, raw: str) -> None:
    if packet == "EC_343" and (row["parent"] != "Enzyme" or not row["ec_candidate"]):
        raise ValueError("missing EC evidence")
    if packet == "GPCR_42" and (row["parent"] != "Receptor" or raw != "GPCR"):
        raise ValueError("invalid GPCR alias")


def bind_gold(decision: ReviewDecision, row: Mapping[str, object]) -> ReviewDecision:
    """Bind only a matching v13 prior state. Never turn review into admission."""
    identity = (
        row["target_id"],
        row["entity_id"],
        row["target_type"],
        row["taxonomy_id"],
        row["primary_component_id"],
        row["effective_class"],
    )
    expected = (
        decision.target_id,
        "chembl:" + decision.target_id,
        decision.target_type,
        int(decision.taxon),
        int(decision.component_id),
        decision.parent,
    )
    if identity != expected or json.loads(str(row["component_accessions"])) != [
        decision.accession
    ]:
        raise ValueError("Gold identity mismatch")
    prior = json.loads(str(row["effective_subclasses"]))
    form = primary_component_form(row)
    if not isinstance(form, str) or not _gold_prior_accepted(form, prior):
        raise ValueError("Gold form or prior state mismatch")
    if not isinstance(prior, list):
        raise ValueError("Gold form or prior state mismatch")
    return _bound_decision(decision, prior, form)


def _bound_decision(
    decision: ReviewDecision, prior: Sequence[object], form: str
) -> ReviewDecision:
    return ReviewDecision(
        decision_id=decision.decision_id,
        target_id=decision.target_id,
        version=decision.version,
        previous_class=decision.parent,
        previous_subclasses=tuple(str(label) for label in prior),
        operation=decision.operation,
        proposed_label=decision.proposed_label,
        canonical_label=decision.canonical_label,
        parent=decision.parent,
        target_type=decision.target_type,
        taxon=decision.taxon,
        component_id=decision.component_id,
        accession=decision.accession,
        form=form,
        source_snapshot_id=decision.source_snapshot_id,
        supersedes=decision.supersedes,
        evidence_refs=decision.evidence_refs,
        evidence_sha256=decision.evidence_sha256,
        packet=decision.packet,
        source_field=decision.source_field,
        author=decision.author,
        decided_at=decision.decided_at,
        historical_label=decision.historical_label,
        historical_review=decision.historical_review,
        in_l2c=decision.in_l2c,
        review_conflict=decision.review_conflict,
        ec_candidate=decision.ec_candidate,
        production_admitted=decision.production_admitted,
    )


def _gold_prior_accepted(form: object, prior: object) -> bool:
    if not form or not isinstance(prior, list):
        return False
    allowed = {
        "Other protein targets",
        "Unresolved enzyme subclass",
        "Unresolved transporter subclass",
    }
    return all(label in allowed for label in prior)
