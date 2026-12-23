"""Bind formal human adjudication to the blinded archive and coordinator evidence."""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast


@dataclass(frozen=True, slots=True)
class OwnerReviewArtifacts:
    """Original local bytes; never publish the blind key or the private access log."""

    blinded_archive: bytes
    blinded_cards_csv: bytes
    signed_result: bytes
    signed_statement: bytes
    case_map: bytes
    access_log: bytes
    authority_evidence: bytes


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key in owner review JSON")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite value in owner review JSON: {value}")


def strict_json(raw: bytes) -> object:
    """Reject duplicate keys and nonstandard values in external receipts."""
    return json.loads(
        raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant
    )


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


_ACCESS_FIELDS = (
    "recipient_id",
    "role",
    "authority",
    "affiliation",
    "independence_declaration",
    "prior_exposure",
    "source_dependency",
    "issued_at_utc",
    "archive_sha256",
    "received_at_utc",
    "result_sha256",
    "freeze_approver",
    "signed_at",
)


def _value(record: Mapping[str, object], name: str) -> str:
    value = record.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing formal reviewer evidence field: {name}")
    return value


def _records(raw: bytes) -> list[Mapping[str, object]]:
    """Accept the coordinator's existing CSV log or its exact JSON export."""
    if raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith((b"{", b"[")):
        decoded = strict_json(raw)
        if isinstance(decoded, dict):
            decoded = decoded.get("records", [decoded])
        if not isinstance(decoded, list) or not all(
            isinstance(row, dict) for row in decoded
        ):
            raise ValueError("Invalid formal reviewer access log")
        return cast(list[Mapping[str, object]], decoded)
    reader = csv.DictReader(raw.decode("utf-8-sig").splitlines(keepends=True))
    names = reader.fieldnames
    if (
        names is None
        or len(names) != len(set(names))
        or not set(_ACCESS_FIELDS).issubset(names)
    ):
        raise ValueError("Invalid formal reviewer access-log columns")
    rows = list(reader)
    if any(None in row for row in rows):
        raise ValueError("Invalid formal reviewer access-log row")
    return cast(list[Mapping[str, object]], rows)


def _review_access_record(
    raw: bytes, reviewer: str, archive_sha: str, result_sha: str
) -> dict[str, str]:
    candidates = [
        row
        for row in _records(raw)
        if row.get("recipient_id") == reviewer
        and row.get("archive_sha256") == archive_sha
        and row.get("result_sha256") == result_sha
    ]
    if len(candidates) != 1:
        raise ValueError("Missing unique completed formal reviewer access record")
    return {field: _value(candidates[0], field) for field in _ACCESS_FIELDS}


def _utc(value: str) -> datetime:
    event = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if event.utcoffset() != timedelta(0):
        raise ValueError("Owner access-log event must have a UTC timestamp")
    return event


def _verify_chronology(record: Mapping[str, str]) -> None:
    issued = _utc(record["issued_at_utc"])
    received = _utc(record["received_at_utc"])
    signed = datetime.fromisoformat(record["signed_at"].replace("Z", "+00:00"))
    if signed.tzinfo is not None:
        signed_before_receipt = signed.astimezone(UTC) < received
    else:
        signed_before_receipt = signed.date() < received.date()
    if issued > received or signed_before_receipt:
        raise ValueError("Invalid formal review issue, receipt or freeze chronology")


def _formal_input_pins(artifacts: OwnerReviewArtifacts) -> dict[str, str]:
    inputs = {
        "blinded_archive_sha256": artifacts.blinded_archive,
        "blinded_cards_sha256": artifacts.blinded_cards_csv,
        "signed_result_sha256": artifacts.signed_result,
        "signed_statement_sha256": artifacts.signed_statement,
        "case_map_sha256": artifacts.case_map,
        "access_log_sha256": artifacts.access_log,
    }
    if not all(inputs.values()):
        raise ValueError("Missing actual blinded archive, signed result or access log")
    return {key: _sha(value) for key, value in inputs.items()}


def _verify_attested_authority(
    review: Mapping[str, object],
    authority: Mapping[str, object],
    pins: Mapping[str, str],
) -> str:
    """Bind the formal human role and coordinator signoff to the exact input pins."""
    expected = {
        "schema": "bioetl_owner_review_authority_v1",
        "status": "VERIFIED",
        "reviewer_kind": "human-formal-independent",
        "independence_verified": True,
        "result_frozen_before_reconciliation": True,
        "signed_statement_verified": True,
        "signed_statement_signer": _value(review, "independent_reviewer"),
        "statement_archive_sha256": pins["blinded_archive_sha256"],
        "statement_result_sha256": pins["signed_result_sha256"],
        **pins,
        **{
            key: _value(review, key)
            for key in (
                "owner_actor",
                "independent_reviewer",
                "scientific_reviewer",
                "signed_at",
                "signed_reference",
                "review_type",
                "normalized_decisions_sha256",
            )
        },
    }
    if (
        review.get("reviewer_kind") != "human-formal-independent"
        or not expected.items() <= authority.items()
    ):
        raise ValueError("Missing verified formal human reviewer authority or freeze")
    review_type = (
        _value(authority, "review_type")
        .casefold()
        .replace("-", " ")
        .replace("_", " ")
        .split()
    )
    if "human" not in review_type or "preliminary" in review_type:
        raise ValueError("Formal review requires an identifiable human reviewer type")
    coordinator = _value(authority, "coordinator_actor")
    _value(authority, "authority_reference")
    _value(authority, "reconciliation_reference")
    _value(authority, "signed_reference")
    reviewer = _value(authority, "independent_reviewer")
    if coordinator.strip().casefold() == reviewer.strip().casefold():
        raise ValueError(
            "Independent reviewer cannot self-attest coordinator authority"
        )
    return reviewer


def _verify_attested_access(
    authority: Mapping[str, object],
    reviewer: str,
    artifacts: OwnerReviewArtifacts,
    pins: Mapping[str, str],
) -> None:
    record = _review_access_record(
        artifacts.access_log,
        reviewer,
        pins["blinded_archive_sha256"],
        pins["signed_result_sha256"],
    )
    if (
        authority.get("access_record") != record
        or authority.get("signed_at") != record["signed_at"]
    ):
        raise ValueError(
            "Attested role, disclosure or signed freeze does not match the access log"
        )
    if record["role"] != "independent_reviewer":
        raise ValueError(
            "Access log does not establish an independent scientific reviewer role"
        )
    _verify_chronology(record)


def verify_formal_authority(
    review: Mapping[str, object], artifacts: OwnerReviewArtifacts
) -> None:
    """Verify exact source bytes and the coordinator's attested human role and freeze."""
    pins = _formal_input_pins(artifacts)
    if len(set(pins.values())) != len(pins) or not pins.items() <= review.items():
        raise ValueError(
            "Formal review does not bind the independently verified source bytes"
        )
    if review.get("authority_evidence_sha256") != _sha(artifacts.authority_evidence):
        raise ValueError("Formal reviewer authority evidence SHA-256 mismatch")
    authority = strict_json(artifacts.authority_evidence)
    if not isinstance(authority, dict):
        raise ValueError("Formal reviewer authority evidence must be an object")
    reviewer = _verify_attested_authority(review, authority, pins)
    _verify_attested_access(authority, reviewer, artifacts, pins)
