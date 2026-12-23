"""Strict versioned models for Target V40 operational admission."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
_Text = Annotated[str, Field(min_length=1)]
_Owner = Literal["chembl", "composite"]
_Layer = Literal["silver", "gold"]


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
