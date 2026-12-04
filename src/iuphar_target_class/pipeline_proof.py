"""Verify actual row-store completion and the matching pipeline run report."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from ._pipeline_proof_rows import (
    OUTPUT_NAMES,
    document,
    mapping,
    records,
    require_values,
    validate_row_outputs,
    version_identity,
)
from .bioetl_input import input_contract_for_policy, project_target_fields
from .identifier_roles import EXTENDED_POLICY_VERSION
from .models import EXTENDED_RESULT_FIELDS, ClassificationResult, RunProvenance
from .stage0.io import canonical_json_bytes, sha256_bytes

_SEMANTIC_FIELDS = (
    "match_status",
    "matched_target_id",
    "candidate_target_ids",
    "iuphar_annotation_status",
    "iuphar_class",
    "local_class",
    "effective_class",
    "effective_source",
    "decision_status",
    "conflict_codes",
)
_OTHER_COHORT = "pipeline proof belongs to another admitted cohort"
# CSV import provenance is transport-only; runtime projection omits these keys.
_TRANSPORT_RAW_FIELDS = frozenset(
    {"import_profile", "source_path", "source_sha256", "source_record"}
)
_SOURCE_BUSINESS_DATA = "source_business_data"


def _drop_null_mapping_entries(value: object) -> object:
    """Treat explicit JSON null like a missing key for business-field digests."""
    if isinstance(value, Mapping):
        return {
            str(key): _drop_null_mapping_entries(item)
            for key, item in value.items()
            if item is not None
        }
    if isinstance(value, list):
        return [_drop_null_mapping_entries(item) for item in value]
    return value


def _normalize_source_business_data(value: object) -> object:
    if not isinstance(value, str) or not value:
        return None if value == "" else value
    try:
        loaded = json.loads(value)
    except json.JSONDecodeError:
        return value
    return canonical_json_bytes(_drop_null_mapping_entries(loaded)).decode("utf-8")


def _classification_input_projection(
    fields: Mapping[str, object] | object,
) -> dict[str, object]:
    """Compare business classification inputs without CSV transport metadata."""
    if not isinstance(fields, Mapping):
        return {}
    projected: dict[str, object] = {}
    for key, value in fields.items():
        if key in _TRANSPORT_RAW_FIELDS:
            continue
        name = str(key)
        # Canonical CSV keeps blanks as ""; runtime projection uses None.
        if value == "":
            projected[name] = None
            continue
        if name == _SOURCE_BUSINESS_DATA:
            projected[name] = _normalize_source_business_data(value)
            continue
        projected[name] = value
    return projected


@dataclass(frozen=True, slots=True)
class PipelineExecutionBinding:
    """Admitted cohort input and the semantic result acceptance just executed."""

    input_row_id: str
    raw_fields: Mapping[str, object]
    semantic: Mapping[str, object]
    # Present only for Stage-0 V2's verified extended conversion. Its channel
    # provenance describes the raw file and record, not the runtime payload.
    verified_channel_source: tuple[str, str] | None = None


def execution_semantics(
    result: ClassificationResult, *, extended: bool = False
) -> dict[str, object]:
    """Project the fields a stored proof must share with the admitted execution."""
    projected: dict[str, object] = {}
    fields = (
        _SEMANTIC_FIELDS + tuple(sorted(EXTENDED_RESULT_FIELDS))
        if extended
        else _SEMANTIC_FIELDS
    )
    for name in fields:
        value = getattr(result, name)
        projected[name] = list(value) if isinstance(value, tuple) else value
    return projected


def _digest(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("invalid pipeline proof SHA256")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing pipeline proof identity")
    return value


def _artifact(root: Path, relative: str, digest: object) -> bytes:
    part = PurePosixPath(relative)
    if (
        part.is_absolute()
        or str(part) != relative
        or ".." in part.parts
        or "\\" in relative
    ):
        raise ValueError("integration artifact escapes proof root")
    target = (root / relative).resolve(strict=True)
    if not target.is_relative_to(root.resolve()) or target == root.resolve():
        raise ValueError("integration artifact escapes proof root")
    content = target.read_bytes()
    if sha256_bytes(content) != _digest(digest):
        raise ValueError("integration artifact digest mismatch")
    return content


def _require_occurrence(
    proof: Mapping[str, object], snapshot: str, provenance: RunProvenance
) -> tuple[str, str, set[str]]:
    require_values(
        proof,
        {
            "artifact": "bioetl_iuphar_pipeline_evidence",
            "pipeline_name": "chembl_target",
            "status": "complete",
            "snapshot_manifest_sha256": _digest(snapshot),
            **version_identity(provenance),
        },
    )
    if type(proof.get("schema_version")) is not int or proof["schema_version"] != 1:
        raise ValueError("unsupported pipeline evidence schema")
    if proof.get("mode") not in {"shadow", "enrich"}:
        raise ValueError("missing actual target integration mode")
    ids = proof.get("input_row_ids")
    if not isinstance(ids, list) or not ids:
        raise ValueError("pipeline proof lacks input row identities")
    rows = {_text(value) for value in ids}
    if (
        len(rows) != len(ids)
        or type(proof.get("row_count")) is not int
        or proof["row_count"] != len(rows)
    ):
        raise ValueError("pipeline proof row count or identities differ")
    return _text(proof.get("run_id")), _digest(proof.get("profile_sha256")), rows


def _load_artifacts(root: Path, proof: Mapping[str, object]) -> dict[str, bytes]:
    hashes = mapping(proof.get("artifact_sha256"))
    if not hashes:
        raise ValueError("integration proof lacks output bytes")
    return {name: _artifact(root, name, digest) for name, digest in hashes.items()}


def _row_outputs(
    path: str, manifest: Mapping[str, object], artifacts: Mapping[str, bytes]
) -> tuple[dict[str, bytes], set[str]]:
    parts = PurePosixPath(path).parts
    if len(parts) != 5 or parts[0] != "batches" or parts[2] != "rows":
        raise ValueError("pipeline row manifest has an invalid store path")
    row_id = _text(manifest.get("input_row_id"))
    if parts[3] != hashlib.sha256(row_id.encode()).hexdigest():
        raise ValueError("pipeline row identity differs from its store key")
    hashes = mapping(manifest.get("artifact_sha256"))
    if set(hashes) != OUTPUT_NAMES:
        raise ValueError("pipeline row needs all six output artifacts")
    outputs: dict[str, bytes] = {}
    names = {path}
    for name, digest in hashes.items():
        relative = str(PurePosixPath(path).parent / name)
        raw = artifacts.get(relative)
        if raw is None or sha256_bytes(raw) != _digest(digest):
            raise ValueError("pipeline row output is missing or changed")
        outputs[name] = raw
        names.add(relative)
    return outputs, names


def _verify_rows(
    artifacts: Mapping[str, bytes],
    *,
    rows: set[str],
    run_id: str,
    profile: str,
    provenance: RunProvenance,
) -> dict[str, dict[str, bytes]]:
    found: dict[str, dict[str, bytes]] = {}
    covered: set[str] = set()
    for path, content in artifacts.items():
        if PurePosixPath(path).name != "row-manifest.json":
            continue
        manifest = document(content)
        require_values(manifest, {"run_id": run_id, "profile_sha256": profile})
        row_id = _text(manifest.get("input_row_id"))
        outputs, names = _row_outputs(path, manifest, artifacts)
        validate_row_outputs(
            outputs, row_id=row_id, run_id=run_id, provenance=provenance
        )
        if row_id in found and found[row_id] != outputs:
            raise ValueError("conflicting duplicate pipeline evidence row")
        found[row_id] = outputs
        covered.update(names)
    if set(found) != rows or covered != set(artifacts):
        raise ValueError("pipeline proof outputs do not cover exactly its claimed rows")
    return found


def _bind_semantics(row: Mapping[str, object], semantic: Mapping[str, object]) -> None:
    fields: tuple[str, ...] = _SEMANTIC_FIELDS
    if semantic.get("status") != "not_applicable":
        fields += tuple(sorted(EXTENDED_RESULT_FIELDS.intersection(semantic)))
        if "match_method" in semantic:
            fields += ("match_method",)
    for field in fields:
        if (
            field in EXTENDED_RESULT_FIELDS | {"match_method"} and field not in row
        ) or canonical_json_bytes(row.get(field)) != canonical_json_bytes(
            semantic[field]
        ):
            raise ValueError(
                "pipeline proof result differs from the admitted execution"
            )


def _optional_taxon(value: object) -> str | bool | None:
    """Return a taxon string, None, or False when the value is invalid."""
    taxon = value or None
    if taxon is None:
        return None
    if isinstance(taxon, str):
        return taxon
    return False


def _business_payloads(
    canonical: Mapping[str, object], runtime: Mapping[str, object]
) -> tuple[dict[str, object], dict[str, object]] | None:
    business = json.loads(str(canonical["source_business_data"]))
    runtime_business = json.loads(str(runtime["source_business_data"]))
    if not isinstance(business, dict) or not isinstance(runtime_business, dict):
        return None
    return business, runtime_business


def _identity_channels_match(
    fields: Mapping[str, object], expected: Mapping[str, object]
) -> bool:
    return canonical_json_bytes(
        json.loads(str(fields["identity_channels"]))
    ) == canonical_json_bytes(json.loads(str(expected["identity_channels"])))


def _normalize_admitted_projection(
    admitted: dict[str, object], observed: dict[str, object]
) -> bool:
    # CSV V2 has explicit aliases which the runtime does not emit. Require
    # their equality to the actual channel, including nonempty values.
    for name in ("ensembl_gene", "entrez_gene"):
        if admitted.pop(name + "_id", None) != admitted.get(name):
            return False
    if admitted.get("independent_family_assertion") is None:
        admitted.pop("independent_family_assertion", None)
    if observed.get("independent_family_assertion") is None:
        observed.pop("independent_family_assertion", None)
    admitted.pop("identity_channels")
    observed.pop("identity_channels")
    return canonical_json_bytes(admitted) == canonical_json_bytes(observed)


def _reconcile_extended_input(runtime: object, item: PipelineExecutionBinding) -> bool:
    """Recompute both channel projections before reconciling their provenance.

    Stage-0 has already verified the canonical channel's source file and
    record against its conversion ledger. Runtime instead hashes the actual
    business payload and has no file-record identity. Neither value is dropped
    without checking it against its independently expected representation.
    """
    if not isinstance(runtime, Mapping) or item.verified_channel_source is None:
        return False
    canonical = item.raw_fields
    source_hash, source_record = item.verified_channel_source
    try:
        payloads = _business_payloads(canonical, runtime)
        if payloads is None:
            return False
        business, runtime_business = payloads
        taxon = _optional_taxon(canonical.get("organism"))
        runtime_taxon = _optional_taxon(runtime.get("organism"))
        if taxon is False or runtime_taxon is False:
            return False
        contract = input_contract_for_policy(EXTENDED_POLICY_VERSION)
        expected_canonical = project_target_fields(
            business,
            taxon,
            input_contract_version=contract,
            source_hash=source_hash,
            source_record=source_record,
        )
        expected_runtime = project_target_fields(
            runtime_business, runtime_taxon, input_contract_version=contract
        )
        if not _identity_channels_match(
            canonical, expected_canonical
        ) or not _identity_channels_match(runtime, expected_runtime):
            return False
        # CSV V2 omits this derived alias. Both projections must agree on
        # its value from the pinned business input before filling that column.
        keywords = expected_canonical.get("keywords")
        if (
            runtime.get("keywords") != keywords
            or canonical.get("keywords", keywords) != keywords
        ):
            return False
        admitted = dict(canonical)
        if keywords is not None:
            admitted["keywords"] = keywords
        return _normalize_admitted_projection(
            _classification_input_projection(admitted),
            _classification_input_projection(runtime),
        )
    except (KeyError, TypeError, ValueError):
        return False


def _bind_executed_cohort(
    found: Mapping[str, dict[str, bytes]],
    execution: tuple[PipelineExecutionBinding, ...],
) -> None:
    """Require the stored proof to classify the admitted inputs and results."""
    expected: dict[str, PipelineExecutionBinding] = {}
    for item in execution:
        if item.input_row_id in expected:
            raise ValueError(_OTHER_COHORT)
        expected[item.input_row_id] = item
    if set(expected) != set(found):
        raise ValueError(_OTHER_COHORT)
    for row_id, item in expected.items():
        row = records(found[row_id]["classification.json"])[0]
        if (row.get("status") == "not_applicable") != (
            item.semantic.get("status") == "not_applicable"
        ) or row.get("reason") != item.semantic.get("reason"):
            raise ValueError(
                "pipeline proof eligibility differs from the admitted execution"
            )
        runtime = row.get("raw_fields")
        if item.verified_channel_source is not None:
            input_matches = _reconcile_extended_input(runtime, item)
        else:
            input_matches = canonical_json_bytes(
                _classification_input_projection(runtime)
            ) == canonical_json_bytes(_classification_input_projection(item.raw_fields))
        if not input_matches:
            raise ValueError("pipeline proof input differs from the admitted cohort")
        _bind_semantics(row, item.semantic)


def _report_content(
    root: Path, proof: Mapping[str, object], external: Path | None
) -> bytes:
    """Read the run report that points at the proof.

    The proof file is not required to digest that report. A mutual hash cannot
    close, because the report already records the proof digest.
    """
    if external is not None:
        return external.read_bytes()
    reference = proof.get("pipeline_report")
    if reference is None:
        raise ValueError("integration proof lacks its matching pipeline report")
    item = mapping(reference)
    return _artifact(root, _text(item.get("path")), item.get("sha256"))


def _check_report(
    report: Mapping[str, object],
    proof: Mapping[str, object],
    proof_path: Path,
    proof_hash: str,
) -> None:
    if report.get("schema_version") not in {
        "pipeline_run_report_v1",
        "pipeline_run_report_v2",
    }:
        raise ValueError("unsupported pipeline run report schema")
    identity = mapping(report.get("identity"))
    require_values(identity, {"run_id": proof["run_id"], "status": "success"})
    if (identity.get("pipeline") or identity.get("pipeline_name")) != "chembl_target":
        raise ValueError("integration proof belongs to another pipeline")
    observations = mapping(report.get("observations"))
    observation = mapping(observations.get("Target Classification"))
    require_values(
        observation,
        {"verdict": "OK", "reason": "verified_target_classification_evidence"},
    )
    facts = mapping(observation.get("facts"))
    if type(facts.get("row_count")) is not int:
        raise ValueError("pipeline report classification row count is invalid")
    keys = (
        "run_id",
        "mode",
        "snapshot_manifest_sha256",
        "profile_sha256",
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
        "row_count",
    )
    require_values(facts, {key: proof[key] for key in keys})
    require_values(facts, {"evidence_manifest_sha256": proof_hash})
    uri = facts.get("evidence_manifest_uri")
    # Digest binds the proof. Absolute occurrence URIs may differ after a
    # durable relocate out of wipeable work-dirs; keep a local file URI with a
    # non-empty path (bare ``file:`` is not accepted).
    if uri != proof_path.resolve().as_uri() and not _has_nonempty_file_uri_path(uri):
        raise ValueError("integration proof report lacks a local evidence URI")


def _has_nonempty_file_uri_path(uri: object) -> bool:
    if not isinstance(uri, str) or not uri.startswith("file:"):
        return False
    remainder = uri[5:]
    if not remainder:
        return False
    if remainder.startswith("//"):
        path = urlparse(uri).path or ""
        return bool(path.strip("/"))
    return bool(remainder.strip())


def verify_stored_pipeline_proof(
    path: Path,
    snapshot_sha256: str,
    pipeline_report: Path | None,
    provenance: RunProvenance,
    *,
    expected_row_ids: tuple[str, ...] | None = None,
    expected_execution: tuple[PipelineExecutionBinding, ...] | None = None,
) -> str:
    """Bind bytes, rows, versions and report occurrence; allow shadow profile identity."""
    content = path.read_bytes()
    proof_hash = sha256_bytes(content)
    proof = document(content)
    run_id, profile, rows = _require_occurrence(proof, snapshot_sha256, provenance)
    if expected_execution is not None:
        bound_ids = tuple(item.input_row_id for item in expected_execution)
        if len(set(bound_ids)) != len(bound_ids):
            raise ValueError(_OTHER_COHORT)
        if expected_row_ids is not None and set(expected_row_ids) != set(bound_ids):
            raise ValueError(_OTHER_COHORT)
        expected_row_ids = bound_ids
    if expected_row_ids is not None and (
        len(set(expected_row_ids)) != len(expected_row_ids)
        or rows != set(expected_row_ids)
    ):
        raise ValueError(_OTHER_COHORT)
    artifacts = _load_artifacts(path.parent, proof)
    found = _verify_rows(
        artifacts, rows=rows, run_id=run_id, profile=profile, provenance=provenance
    )
    if expected_execution is not None:
        _bind_executed_cohort(found, expected_execution)
    report = document(_report_content(path.parent, proof, pipeline_report))
    _check_report(report, proof, path, proof_hash)
    return proof_hash
