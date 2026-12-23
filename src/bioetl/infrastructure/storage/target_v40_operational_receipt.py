"""Versioned external approval and evidence for the V40 operational writer."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.serialization import StdLibJsonEncoder
from bioetl.infrastructure.time.system_clock import current_utc_time

_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
_Text = Annotated[str, Field(min_length=1)]
_Owner = Literal["chembl", "composite"]
_Layer = Literal["silver", "gold"]
_TABLES = frozenset(
    (owner, layer) for owner in ("chembl", "composite") for layer in ("silver", "gold")
)
_PREREQUISITES = (
    "qualification",
    "rollback",
    "independent_review",
    "preliminary_ci",
    "owner_review_release",
)
_EVIDENCE_KINDS = (*_PREREQUISITES, "owner_decision", "activation")


class _StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class V40ReleasePins(_StrictRecord):
    profile_sha256: _Digest
    acceptance_sha256: _Digest
    snapshot_manifest_sha256: _Digest
    reference_pins: dict[str, _Digest]
    candidate_admission_sha256: _Digest
    family_catalog_sha256: _Digest
    correction_rules: _Text
    rules_version: _Text
    matching_policy_version: _Text
    classification_schema_version: _Text
    normalization_version: _Text
    table_contract: Literal["4.0.0"]
    composite_contract: Literal["2.0.0"]


class V40TablePin(_StrictRecord):
    owner: _Owner
    layer: _Layer
    path: _Text
    delta_table_id: _Text
    delta_version: Annotated[int, Field(ge=0)]
    delta_schema_sha256: _Digest
    key_set_sha256: _Digest
    content_sha256: _Digest
    row_count: Annotated[int, Field(gt=0)]
    marker: _Text


class V40DeploymentScope(_StrictRecord):
    release_id: _Text
    candidate_revision: _Revision
    config_root: _Text
    data_root: _Text
    legacy_config_root: _Text
    legacy_data_root: _Text
    profile_manifest: _Text
    standalone_config_sha256: _Digest
    composite_config_sha256: _Digest
    pins: V40ReleasePins
    tables: Annotated[list[V40TablePin], Field(min_length=4, max_length=4)]


class _EvidenceReference(_StrictRecord):
    path: _Text
    sha256: _Digest


class V40OperationalAdmission(_StrictRecord):
    artifact: Literal["bioetl_iuphar_v40_operational_admission"]
    schema_version: Literal[2]
    scope: V40DeploymentScope
    evidence_root: _Text
    evidence: dict[str, _EvidenceReference]


class _EvidenceRecord(_StrictRecord):
    artifact: Literal["bioetl_target_v40_release_evidence_v1"]
    schema_version: Literal[1]
    kind: str
    release_id: _Text
    candidate_revision: _Revision
    scope_sha256: _Digest
    status: Literal["PASS", "APPROVED", "ACTIVE"]
    observed_at_utc: _Text
    authority: _Text
    actor: _Text
    source_reference: _Text
    inputs: Annotated[list[_EvidenceReference], Field(min_length=1)]
    approved_evidence: dict[str, _Digest]


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate V40 operational admission field")
    return result


def _strict_json(raw: bytes) -> object:
    return StdLibJsonEncoder().loads_with_pairs_hook(
        raw, object_pairs_hook=_unique_json_object
    )


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def v40_scope_sha256(scope: V40DeploymentScope) -> str:
    """Stable identity bound by the external evidence and active marker."""
    return _sha256(
        StdLibJsonEncoder()
        .dumps(scope.model_dump(mode="json"), sort_keys=True, ensure_ascii=True)
        .encode()
    )


def _absolute_path(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("V40 operational admission requires absolute paths")
    if (
        any(part.is_symlink() or part.is_junction() for part in (path, *path.parents))
        or path != path.resolve()
    ):
        raise ValueError("V40 operational admission refuses redirected paths")
    return path


def _disjoint(paths: tuple[Path, ...]) -> None:
    if any(
        a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(paths, 2)
    ):
        raise ValueError("V40 operational admission requires disjoint paths")


def validate_v40_scope_paths(scope: V40DeploymentScope) -> tuple[Path, ...]:
    """Validate all four physical roots and table identities before activation."""
    config, data, legacy_config, legacy_data = map(
        _absolute_path,
        (
            scope.config_root,
            scope.data_root,
            scope.legacy_config_root,
            scope.legacy_data_root,
        ),
    )
    _disjoint((config, data, legacy_config, legacy_data))
    if not all(root.is_dir() for root in (config, data, legacy_config, legacy_data)):
        raise ValueError("V40 deployment/evidence root is missing")
    if {(table.owner, table.layer) for table in scope.tables} != _TABLES:
        raise ValueError("V40 admission requires all four distinct table roles")
    _disjoint(tuple(_absolute_path(table.path) for table in scope.tables))
    for table in scope.tables:
        expected = data / "output" / table.layer / table.owner / "target"
        if (
            Path(table.path) != expected
            or str(UUID(table.delta_table_id)) != table.delta_table_id
            or table.marker != EFFECTIVE_SUBCLASS_V4_VERSION
        ):
            raise ValueError(
                "V40 table path or Delta identifier differs from the admitted scope"
            )
    if len({table.delta_table_id for table in scope.tables}) != 4:
        raise ValueError("V40 admission requires four distinct Delta identifiers")
    return config, data, legacy_config, legacy_data


def _validate_scope_paths(receipt: V40OperationalAdmission, path: Path) -> None:
    roots = validate_v40_scope_paths(receipt.scope)
    evidence = _absolute_path(receipt.evidence_root)
    _disjoint((*roots, evidence))
    if (
        not evidence.is_dir()
        or path != roots[0] / "reference/iuphar/operational-admission.json"
    ):
        raise ValueError(
            "V40 admission differs from the active configuration/evidence root"
        )


def _evidence_bytes(root: Path, reference: _EvidenceReference) -> bytes:
    relative = Path(reference.path)
    if (
        relative.is_absolute()
        or relative.root
        or relative.drive
        or ".." in relative.parts
        or relative == Path()
    ):
        raise ValueError("V40 evidence reference must stay below its evidence root")
    path = _absolute_path(root / relative)
    if not path.is_file() or not path.is_relative_to(root):
        raise ValueError("V40 evidence record is missing or outside its root")
    raw = path.read_bytes()
    if _sha256(raw) != reference.sha256:
        raise ValueError("V40 evidence SHA-256 mismatch")
    return raw


def _record_time(value: str) -> datetime:
    observed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if observed.utcoffset() != timedelta(0) or observed > current_utc_time():
        raise ValueError("V40 evidence time is not an observed UTC instant")
    return observed


def _load_evidence_records(
    receipt: V40OperationalAdmission,
) -> tuple[dict[str, _EvidenceRecord], dict[str, datetime]]:
    refs = receipt.evidence
    if set(refs) != set(_EVIDENCE_KINDS) or len(
        {ref.path for ref in refs.values()}
    ) != len(refs):
        raise ValueError("V40 admission requires distinct complete release evidence")
    evidence_root = Path(receipt.evidence_root)
    scope = receipt.scope
    scope_digest = v40_scope_sha256(scope)
    times: dict[str, datetime] = {}
    records: dict[str, _EvidenceRecord] = {}
    for kind, reference in refs.items():
        record = _EvidenceRecord.model_validate(
            _strict_json(_evidence_bytes(evidence_root, reference))
        )
        if (
            record.kind,
            record.release_id,
            record.candidate_revision,
            record.scope_sha256,
        ) != (kind, scope.release_id, scope.candidate_revision, scope_digest):
            raise ValueError("V40 evidence does not bind the exact release scope")
        expected_status = {"owner_decision": "APPROVED", "activation": "ACTIVE"}.get(
            kind, "PASS"
        )
        if (
            record.status != expected_status
            or not record.authority.strip()
            or not record.source_reference.strip()
            or not record.actor.strip()
            or record.actor != record.actor.strip()
        ):
            raise ValueError(
                "V40 evidence lacks the required observed authority/status"
            )
        for source in record.inputs:
            _evidence_bytes(evidence_root, source)
        times[kind] = _record_time(record.observed_at_utc)
        records[kind] = record
    return records, times


def _validate_owner_decision(
    receipt: V40OperationalAdmission,
    records: dict[str, _EvidenceRecord],
    times: dict[str, datetime],
    required: dict[str, str],
) -> None:
    evidence_root = Path(receipt.evidence_root)
    scope = receipt.scope
    scope_digest = v40_scope_sha256(scope)
    decision = records["owner_decision"]
    if (
        decision.approved_evidence != required
        or decision.authority != "explicit-external-owner-decision"
        or decision.actor.strip().casefold()
        == records["independent_review"].actor.strip().casefold()
        or any(times[kind] > times["owner_decision"] for kind in _PREREQUISITES)
    ):
        raise ValueError(
            "V40 owner decision does not authorize the exact prior evidence"
        )
    approval = _strict_json(_evidence_bytes(evidence_root, decision.inputs[0]))
    if not isinstance(approval, dict) or approval != {
        "artifact": "bioetl_target_v40_external_owner_decision_v1",
        "decision": "APPROVED",
        "release_id": scope.release_id,
        "scope_sha256": scope_digest,
        "source_reference": decision.source_reference,
        "owner_actor": decision.actor,
        "approved_evidence": required,
    }:
        raise ValueError(
            "V40 external owner decision record differs from its bound approval"
        )


def _validate_active_pointer(
    receipt: V40OperationalAdmission,
    records: dict[str, _EvidenceRecord],
    times: dict[str, datetime],
    required: dict[str, str],
) -> None:
    refs = receipt.evidence
    evidence_root = Path(receipt.evidence_root)
    scope = receipt.scope
    scope_digest = v40_scope_sha256(scope)
    active = records["activation"]
    if (
        active.approved_evidence
        != {**required, "owner_decision": refs["owner_decision"].sha256}
        or active.authority != "deployment-active-binding"
        or times["activation"] < times["owner_decision"]
    ):
        raise ValueError(
            "V40 active binding does not match the external owner decision"
        )
    pointer = _strict_json(_evidence_bytes(evidence_root, active.inputs[0]))
    if (
        not isinstance(pointer, dict)
        or pointer.get("production_cutover") is not True
        or pointer
        != {
            "artifact": "bioetl_target_v40_operational_active_binding_v1",
            "phase": "active",
            "production_cutover": True,
            "release_id": scope.release_id,
            "scope_sha256": scope_digest,
            "config_root": scope.config_root,
            "data_root": scope.data_root,
            "owner_decision_sha256": refs["owner_decision"].sha256,
        }
    ):
        raise ValueError(
            "V40 active deployment pointer differs from the approved release"
        )


def _validate_evidence(receipt: V40OperationalAdmission) -> None:
    records, times = _load_evidence_records(receipt)
    required = {kind: receipt.evidence[kind].sha256 for kind in _PREREQUISITES}
    _validate_review_release(
        Path(receipt.evidence_root),
        records,
        records["owner_decision"].actor,
        receipt.scope,
    )
    _validate_owner_decision(receipt, records, times, required)
    _validate_active_pointer(receipt, records, times, required)


def read_v40_evidence_inputs(
    receipt: V40OperationalAdmission, kind: str
) -> list[bytes]:
    """Re-read digest-verified native evidence for semantic admission checks."""
    root = Path(receipt.evidence_root)
    record = _EvidenceRecord.model_validate(
        _strict_json(_evidence_bytes(root, receipt.evidence[kind]))
    )
    return [_evidence_bytes(root, source) for source in record.inputs]


def _validate_review_release(
    root: Path,
    records: dict[str, _EvidenceRecord],
    owner: str,
    scope: V40DeploymentScope,
) -> None:
    from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
        AI_REVIEW_AUTHORITY,
        AI_REVIEW_SCHEMA,
    )

    independent, release = (
        records["independent_review"],
        records["owner_review_release"],
    )
    review = _strict_json(_evidence_bytes(root, independent.inputs[0]))
    ai_review = isinstance(review, dict) and review.get("schema") == AI_REVIEW_SCHEMA
    if not isinstance(review, dict) or (
        review.get("schema"),
        review.get("authority"),
        review.get("status"),
        review.get("profile_sha256"),
        review.get("candidate_sha256"),
        review.get("owner_actor"),
        review.get("independent_reviewer"),
    ) != (
        AI_REVIEW_SCHEMA if ai_review else "bioetl_owner_independent_review_v2",
        AI_REVIEW_AUTHORITY
        if ai_review
        else "formal-independent-scientific-adjudication",
        "FINAL",
        scope.pins.profile_sha256,
        scope.pins.candidate_admission_sha256,
        owner,
        independent.actor,
    ):
        raise ValueError(
            "V40 review evidence does not bind the independent scientific release"
        )
    write = _strict_json(_evidence_bytes(root, release.inputs[0]))
    if not isinstance(write, dict) or (
        write.get("schema"),
        write.get("authority"),
        write.get("owner_actor"),
        write.get("review_release_sha256"),
    ) != (
        "bioetl_owner_write_admission_v2",
        "owner-approved-qualification-write",
        owner,
        independent.inputs[0].sha256,
    ):
        raise ValueError(
            "V40 sealed owner release does not bind the independent review"
        )
    if ai_review:
        _validate_ai_review_release(root, independent, release, scope)


def _validate_ai_review_release(
    root: Path,
    independent: _EvidenceRecord,
    release: _EvidenceRecord,
    scope: V40DeploymentScope,
) -> None:
    """AI releases need the actual policy, run, card and source artifacts as inputs."""
    from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
    from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
        AI_ARTIFACT_FILES,
        AI_REVIEW_AUTHORITY,
        read_ai_review_artifacts,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        verify_owner_release,
    )

    if (
        independent.authority != AI_REVIEW_AUTHORITY
        or len(independent.inputs) != len(AI_ARTIFACT_FILES) + 1
        or len(release.inputs) != 1
    ):
        raise ValueError(
            "V40 AI review evidence is missing its separate exact source artifacts"
        )
    artifacts = dict(zip(AI_ARTIFACT_FILES, independent.inputs[1:], strict=True))
    candidate = Path(scope.config_root) / "reference/iuphar/candidate-v4"
    policy = CandidatePolicy(
        _absolute_path(candidate / "admission-v1.json").read_bytes()
    )
    verify_owner_release(
        _absolute_path(candidate / "owner-decisions-v1.jsonl").read_bytes(),
        policy,
        review_raw=_evidence_bytes(root, independent.inputs[0]),
        review_sha256=independent.inputs[0].sha256,
        write_raw=_evidence_bytes(root, release.inputs[0]),
        write_sha256=release.inputs[0].sha256,
        artifacts=read_ai_review_artifacts(
            lambda name: _evidence_bytes(root, artifacts[name])
        ),
    )


def load_v40_operational_receipt(path: Path) -> V40OperationalAdmission:
    """Reload current approval bytes on every guard call; an old receipt is insufficient."""
    try:
        path = _absolute_path(path)
        receipt = V40OperationalAdmission.model_validate(
            _strict_json(path.read_bytes())
        )
        _validate_scope_paths(receipt, path)
        _validate_evidence(receipt)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(
            f"V40 requires isolated qualification or verified operational admission: {exc}"
        ) from exc
    return receipt
