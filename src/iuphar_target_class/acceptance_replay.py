"""Replay the evidence behind an exact-scope production acceptance receipt."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from ._pipeline_proof_rows import document
from .identifier_roles import EXTENDED_POLICY_VERSION
from .integration_acceptance import (
    IntegrationAcceptanceRequest,
    _admit_acceptance_cohort,
    _bind_acceptance_reference,
    _prepare_reference_scope,
    _record_pipeline_acceptance,
    _require_extended_capability_coverage,
    _require_reviewed_cases_eligible,
    _require_reviewed_overlay_coverage,
    _require_snapshot_species_scope,
    _unique_pairs,
    _verified_labels,
    _verify_batch_outputs,
)
from .models import RunProvenance
from .pipeline import IndexedSnapshot, classify_batch
from .reference_annotations import ExactScopeReference
from .stage0.io import sha256_bytes

_VERSION_KEYS = (
    "normalization_version",
    "rules_version",
    "classification_schema_version",
    "matching_policy_version",
)


def _text(item: Mapping[str, object], key: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing acceptance field: {key}")
    return value


def _checked_file(path: Path, digest: object) -> bytes:
    path = path.resolve(strict=True)
    if not path.is_file() or any(
        part.lower() == ".env"
        or part.lower().startswith(".env.")
        or part.lower().endswith(".env")
        for part in path.parts
    ):
        raise ValueError("invalid acceptance artifact file")
    raw = path.read_bytes()
    if sha256_bytes(raw) != digest:
        raise ValueError("acceptance artifact digest mismatch")
    return raw


def _artifact_reference(receipt: Mapping[str, object], kind: str) -> dict[str, object]:
    references = receipt.get("artifact_references")
    if not isinstance(references, list):
        raise ValueError("missing acceptance artifact references")
    matches = [
        item
        for item in references
        if isinstance(item, dict) and item.get("kind") == kind
    ]
    if len(matches) != 1:
        raise ValueError(f"missing or duplicate acceptance artifact: {kind}")
    return matches[0]


def _receipt_artifact(
    receipt: Mapping[str, object], kind: str, receipt_root: Path | None = None
) -> tuple[Path, bytes]:
    reference = _artifact_reference(receipt, kind)
    uri = urlsplit(_text(reference, "immutable_uri"))
    if (
        uri.scheme != "file"
        or uri.netloc not in {"", "localhost"}
        or not uri.path
        or uri.query
        or uri.fragment
    ):
        raise ValueError("acceptance artifact must be a local file URI")
    path = Path(url2pathname(uri.path))
    if not path.is_absolute():
        if receipt_root is None or ".." in path.parts:
            raise ValueError("relative acceptance artifact requires its receipt root")
        root = receipt_root.resolve(strict=True)
        path = (root / path).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("relative acceptance artifact escapes its receipt root")
    else:
        path = path.resolve(strict=True)
    return path, _checked_file(path, reference.get("sha256"))


def _reviewed_bytes(reference_path: Path, reference_raw: bytes) -> bytes:
    bundle = document(reference_raw)
    pin = bundle.get("reviewed_inputs")
    if not isinstance(pin, dict):
        raise ValueError("reference bundle has no reviewed inputs")
    relative = Path(_text(pin, "path"))
    root = reference_path.parent.resolve()
    path = (root / relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root) or path == root:
        raise ValueError("reviewed inputs escape the reference bundle")
    return _checked_file(path, pin.get("sha256"))


def _verify_pipeline_proof(
    receipt: Mapping[str, object], proof_raw: bytes, snapshot_sha256: str
) -> None:
    proof = document(proof_raw)
    if (
        proof.get("profile_sha256") != receipt.get("shadow_profile_sha256")
        or proof.get("snapshot_manifest_sha256") != snapshot_sha256
        or any(proof.get(key) != receipt.get(key) for key in _VERSION_KEYS)
    ):
        raise ValueError("pipeline proof differs from the accepted shadow profile")


def _execution_provenance(
    receipt: Mapping[str, object], retrieved_at: str, receipt_root: Path | None
) -> dict[str, object]:
    _, classification_raw = _receipt_artifact(
        receipt, "classification.json", receipt_root
    )
    rows = json.loads(classification_raw, object_pairs_hook=_unique_pairs)
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise ValueError("acceptance classification lacks execution provenance")
    row_provenance = rows[0].get("provenance")
    if not isinstance(row_provenance, dict):
        raise ValueError("acceptance classification lacks execution provenance")
    if row_provenance.get("retrieved_at") != retrieved_at:
        raise ValueError(
            "acceptance execution belongs to a different snapshot retrieval"
        )
    return row_provenance


def _receipt_reference(
    receipt: Mapping[str, object],
    path: Path,
    digest: str,
    legacy: bool,
    receipt_root: Path | None,
) -> tuple[bytes, bytes | None]:
    kind = "extended_reference" if legacy else "reference_bundle"
    _, raw = _receipt_artifact(receipt, kind, receipt_root)
    if raw != _checked_file(path, digest):
        name = "overlay" if legacy else "reference bundle"
        raise ValueError(f"acceptance {name} differs from the profile")
    if legacy:
        return raw, None
    reviewed = _reviewed_bytes(path, raw)
    _, recorded = _receipt_artifact(receipt, "reference_reviewed_inputs", receipt_root)
    if reviewed != recorded:
        raise ValueError("acceptance reviewed inputs differ from the reference bundle")
    return raw, reviewed


def _request(
    receipt: Mapping[str, object],
    *,
    snapshot: IndexedSnapshot,
    snapshot_sha256: str,
    retrieved_at: str,
    species_taxon_ids: frozenset[str],
    reference: ExactScopeReference,
    reference_path: Path,
    reference_digest: str,
    shadow_raw: bytes,
    legacy_overlay: bool,
    receipt_root: Path | None,
) -> IntegrationAcceptanceRequest:
    proof_path, proof_raw = _receipt_artifact(receipt, "pipeline_proof", receipt_root)
    _verify_pipeline_proof(receipt, proof_raw, snapshot_sha256)
    stage0_path, _ = _receipt_artifact(receipt, "stage0_manifest", receipt_root)
    labels_path, _ = _receipt_artifact(receipt, "expected_labels", receipt_root)
    report_path, _ = _receipt_artifact(receipt, "pipeline_report", receipt_root)
    reference_raw, review_raw = _receipt_reference(
        receipt, reference_path, reference_digest, legacy_overlay, receipt_root
    )
    row_provenance = _execution_provenance(receipt, retrieved_at, receipt_root)
    provenance = RunProvenance(
        snapshot_id=snapshot.snapshot_id,
        normalization_version=_text(receipt, "normalization_version"),
        rules_version=_text(receipt, "rules_version"),
        schema_version=_text(receipt, "classification_schema_version"),
        retrieved_at=retrieved_at,
        run_started_at=_text(row_provenance, "run_started_at"),
        matching_policy_version=_text(receipt, "matching_policy_version"),
    )
    request = IntegrationAcceptanceRequest(
        stage0_manifest=stage0_path,
        expected_labels=labels_path,
        expected_labels_sha256=_text(receipt, "expected_labels_sha256"),
        snapshot_manifest_sha256=snapshot_sha256,
        provenance=provenance,
        run_id=_text(receipt, "run_id"),
        pipeline_proof=proof_path,
        pipeline_report=report_path,
        species_taxon_ids=species_taxon_ids,
        extended_reference_bytes=reference_raw if legacy_overlay else None,
        reference_bundle_bytes=None if legacy_overlay else reference_raw,
        bundle_review_bytes=review_raw,
        bundle_reference=None if legacy_overlay else reference,
        shadow_profile_bytes=shadow_raw,
    )
    if legacy_overlay and request.extended_reference != reference:
        raise ValueError("acceptance overlay differs from the verified reference")
    return request


def _verify_shadow_profile(
    profile: Mapping[str, object],
    receipt: Mapping[str, object],
    receipt_root: Path | None,
) -> bytes:
    _, shadow_raw = _receipt_artifact(receipt, "shadow_profile", receipt_root)
    shadow = document(shadow_raw)
    if {key: value for key, value in shadow.items() if key != "acceptance"} != {
        key: value for key, value in profile.items() if key != "acceptance"
    }:
        raise ValueError("acceptance shadow profile differs from the selected profile")
    return shadow_raw


def _verify_replayed_outputs(
    receipt: Mapping[str, object],
    rendered: Mapping[str, bytes],
    receipt_root: Path | None,
) -> None:
    outputs = receipt.get("output_sha256")
    if not isinstance(outputs, dict) or set(outputs) != set(rendered):
        raise ValueError("acceptance outputs are missing")
    for name, raw in rendered.items():
        _, recorded = _receipt_artifact(receipt, name, receipt_root)
        if raw != recorded or sha256_bytes(raw) != outputs.get(name):
            raise ValueError("acceptance output differs from the replayed execution")


def _require_receipt_fields(
    receipt: Mapping[str, object], expected: Mapping[str, object], reason: str
) -> None:
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError(reason)


def verify_extended_receipt_bindings(
    profile: Mapping[str, object],
    receipt: Mapping[str, object],
    *,
    snapshot: IndexedSnapshot,
    snapshot_sha256: str,
    retrieved_at: str,
    species_taxon_ids: frozenset[str],
    reference: ExactScopeReference,
    reference_path: Path,
    reference_digest: str,
    verify_conversion: Callable[[Path, str, tuple[str, ...]], None],
    receipt_root: Path | None = None,
) -> None:
    """Verify actual evidence bytes and replay the bounded qualification."""
    _verify_receipt_bindings(
        profile,
        receipt,
        snapshot=snapshot,
        snapshot_sha256=snapshot_sha256,
        retrieved_at=retrieved_at,
        species_taxon_ids=species_taxon_ids,
        reference=reference,
        reference_path=reference_path,
        reference_digest=reference_digest,
        verify_conversion=verify_conversion,
        receipt_root=receipt_root,
        legacy_overlay=False,
    )


def verify_legacy_overlay_receipt_bindings(
    profile: Mapping[str, object],
    receipt: Mapping[str, object],
    *,
    snapshot: IndexedSnapshot,
    snapshot_sha256: str,
    retrieved_at: str,
    species_taxon_ids: frozenset[str],
    reference: ExactScopeReference,
    reference_path: Path,
    reference_digest: str,
    verify_conversion: Callable[[Path, str, tuple[str, ...]], None],
    receipt_root: Path | None = None,
) -> None:
    """Replay a flat overlay after its caller has verified its source bundle.

    This is not production admission on its own: the caller must establish that
    the overlay equals a source-verified bundle and both are pinned by the
    selected shadow profile, as well as validate the receipt and profile.
    """
    _verify_receipt_bindings(
        profile,
        receipt,
        snapshot=snapshot,
        snapshot_sha256=snapshot_sha256,
        retrieved_at=retrieved_at,
        species_taxon_ids=species_taxon_ids,
        reference=reference,
        reference_path=reference_path,
        reference_digest=reference_digest,
        verify_conversion=verify_conversion,
        receipt_root=receipt_root,
        legacy_overlay=True,
    )


def _legacy_snapshot(
    profile: Mapping[str, object],
    receipt: Mapping[str, object],
    snapshot: IndexedSnapshot,
) -> IndexedSnapshot:
    policy = _text(receipt, "matching_policy_version")
    if (
        policy == EXTENDED_POLICY_VERSION
        or profile.get("matching_policy_version") != policy
    ):
        raise ValueError("acceptance requires the selected legacy matching policy")
    return replace(snapshot, reference_catalog=None)


def _verify_receipt_bindings(
    profile: Mapping[str, object],
    receipt: Mapping[str, object],
    *,
    snapshot: IndexedSnapshot,
    snapshot_sha256: str,
    retrieved_at: str,
    species_taxon_ids: frozenset[str],
    reference: ExactScopeReference,
    reference_path: Path,
    reference_digest: str,
    verify_conversion: Callable[[Path, str, tuple[str, ...]], None],
    receipt_root: Path | None,
    legacy_overlay: bool,
) -> None:
    if legacy_overlay:
        snapshot = _legacy_snapshot(profile, receipt, snapshot)
    _require_snapshot_species_scope(reference, snapshot)
    shadow_raw = _verify_shadow_profile(profile, receipt, receipt_root)
    request = _request(
        receipt,
        snapshot=snapshot,
        snapshot_sha256=snapshot_sha256,
        retrieved_at=retrieved_at,
        species_taxon_ids=species_taxon_ids,
        reference=reference,
        reference_path=reference_path,
        reference_digest=reference_digest,
        shadow_raw=shadow_raw,
        legacy_overlay=legacy_overlay,
        receipt_root=receipt_root,
    )
    spec = _verified_labels(request)
    if spec["schema_version"] != 3:
        raise ValueError("extended acceptance requires schema-3 reference cases")
    if legacy_overlay:
        reference_fields: dict[str, object] = {}
        _bind_acceptance_reference(request, snapshot, spec, reference_fields)
        _require_receipt_fields(
            receipt,
            reference_fields,
            "acceptance overlay differs from its shadow profile",
        )
    verify_conversion(
        request.stage0_manifest,
        _text(receipt, "stage0_manifest_sha256"),
        tuple(spec["selected_source_paths"]),
    )
    cohort = _admit_acceptance_cohort(request, snapshot, spec)
    scope: dict[str, object] = {}
    _prepare_reference_scope(request, cohort, spec, scope)
    _require_receipt_fields(
        receipt, scope, "acceptance scope differs from its pinned reference cases"
    )
    _require_reviewed_overlay_coverage(reference, spec)
    batch = classify_batch(
        cohort.rows,
        snapshot=snapshot,
        provenance=request.provenance,
        run_id=request.run_id,
        extended_reference=reference,
        require_extended_reference=True,
    )
    if legacy_overlay and batch.status != "processed":
        raise ValueError("acceptance cohort execution did not complete")
    try:
        rendered = _verify_batch_outputs(
            request, snapshot, cohort.rows, batch, spec, {}
        )
        _require_reviewed_cases_eligible(request, cohort, batch, spec)
        if not legacy_overlay:
            _require_extended_capability_coverage(batch, spec)
    except AssertionError as exc:
        raise ValueError("acceptance cases do not replay successfully") from exc
    _verify_replayed_outputs(receipt, rendered, receipt_root)
    replay: dict[str, object] = {}
    _record_pipeline_acceptance(request, replay, cohort, batch)
    _require_receipt_fields(
        receipt, replay, "acceptance pipeline evidence differs from the replay"
    )
