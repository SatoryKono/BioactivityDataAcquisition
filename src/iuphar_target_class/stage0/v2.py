"""Role-aware immutable Stage-0 admission; the historical V1 writer is unchanged."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, cast

from ..csv_io import read_csv_records
from .io import canonical_json_bytes, sha256_bytes
from .models import ProvenanceClaim

MaterialRole = Literal["cohort", "evidence"]
JsonObject = dict[str, object]
JsonObjectList = list[dict[str, object]]
_CONTENT_CHECKS_JSON = "content_checks.json"
_PROVENANCE_MAP_JSON = "provenance_map.json"
_STAGE_REPORT_JSON = "stage_report.json"
_COHORT_MANIFEST_JSON = "cohort_manifest.json"
_CONVERSION_LEDGERS_JSON = "conversion_ledgers.json"
_COHORT_KERNEL_FORMATS = frozenset(
    {
        "bioetl_target_kernel_csv_v1",
        "bioetl_target_kernel_csv_v2",
    }
)
_LEDGER_CONTRACT_BY_FORMAT: dict[str, tuple[int, str]] = {
    "bioetl_target_kernel_csv_v1": (1, "bioetl-target-cohort-export-v1"),
    "bioetl_target_kernel_csv_v2": (2, "bioetl-target-cohort-export-v2"),
}


@dataclass(frozen=True, slots=True)
class Stage0MaterialV2:
    """An explicitly selected role and format, never inferred from a filename."""

    source_path: str
    source_sha256: str
    role: MaterialRole
    format_version: str
    target_kind: str | None = None
    conversion_ledger_source: str | None = None

    def __post_init__(self) -> None:
        _require_material_source_path(self.source_path)
        _required_text(self.format_version)
        _require_sha256(self.source_sha256)
        if self.role not in {"cohort", "evidence"}:
            raise ValueError("unknown Stage-0 material role")
        if self.role == "cohort" and (
            self.target_kind != "protein"
            or not self.conversion_ledger_source
            or self.format_version not in _COHORT_KERNEL_FORMATS
        ):
            raise ValueError(
                "cohort needs an explicit protein import and conversion ledger"
            )


def _require_material_source_path(source_path: str) -> None:
    _required_text(source_path)
    if Path(source_path).is_absolute() or ".." in Path(source_path).parts:
        raise ValueError("Stage-0 source identity must be a relative workspace path")
    if any(
        part.lower() == ".env"
        or part.lower().startswith(".env.")
        or part.lower().endswith(".env")
        for part in Path(source_path).parts
    ):
        raise ValueError("environment files cannot enter a Stage-0 bundle")


@dataclass(frozen=True, slots=True)
class Stage0V2Request:
    cohort_id: str
    approval_reference: str
    environment: str
    materials: tuple[Stage0MaterialV2, ...]
    provenance_claims: tuple[ProvenanceClaim, ...] = ()


@dataclass(frozen=True, slots=True)
class VerifiedStage0V2:
    """All frozen bytes verified; only cohort copies are executable inputs."""

    document: Mapping[str, object]
    cohort_payloads: Mapping[str, bytes]
    evidence_payloads: Mapping[str, bytes]
    cohort_digests: tuple[tuple[str, str], ...]
    evidence_digests: tuple[tuple[str, str], ...]
    conversion_ledger_digests: tuple[tuple[str, str], ...]
    cohort_manifest_sha256: str
    conversion_ledger_sha256: str


def _required_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "[...]" in value:
        raise ValueError("explicit non-placeholder Stage-0 text required")
    return value


def _require_sha256(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("expected lowercase SHA-256")
    return value


def _inside(root: Path, relative: object) -> Path:
    value = _required_text(relative)
    if Path(value).is_absolute():
        raise ValueError("Stage-0 paths must be relative")
    result = (root / value).resolve()
    resolved_root = root.resolve()
    if not result.is_relative_to(resolved_root) or result == resolved_root:
        raise ValueError("Stage-0 artifact escapes its root")
    if any(
        part.lower() == ".env"
        or part.lower().startswith(".env.")
        or part.lower().endswith(".env")
        for part in result.relative_to(resolved_root).parts
    ):
        raise ValueError("environment files cannot enter a Stage-0 bundle")
    return result


def _object(payload: bytes) -> dict[str, object]:
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("expected a Stage-0 JSON object")
    return cast(JsonObject, value)


def _checked(payload: bytes, digest: object, byte_count: object) -> None:
    if type(byte_count) is not int or len(payload) != byte_count:
        raise ValueError("Stage-0 source byte count differs from manifest")
    if sha256_bytes(payload) != _require_sha256(digest):
        raise ValueError("Stage-0 source bytes differ from manifest")


def _request_materials(request: Stage0V2Request) -> dict[str, Stage0MaterialV2]:
    for value in (request.cohort_id, request.approval_reference, request.environment):
        _required_text(value)
    indexed = {item.source_path: item for item in request.materials}
    if len(indexed) != len(request.materials) or not any(
        item.role == "cohort" for item in request.materials
    ):
        raise ValueError("Stage-0 needs distinct materials and at least one cohort")
    return indexed


def _provenance_bindings(
    claims: Sequence[ProvenanceClaim], materials: Mapping[str, Stage0MaterialV2]
) -> list[dict[str, object]]:
    bindings: list[dict[str, object]] = []
    for claim in claims:
        source_ref = _required_text(claim.source_ref)
        if source_ref not in materials:
            raise ValueError(
                "provenance must bind a copied cohort or evidence material"
            )
        source = materials[source_ref]
        if claim.source_sha256 != source.source_sha256:
            raise ValueError("provenance source digest differs from copied material")
        for value in (claim.field_id, claim.rule_or_process, claim.confirmation_owner):
            _required_text(value)
        bindings.append({**asdict(claim), "source_role": source.role})
    return bindings


def publish_stage0_v2(
    request: Stage0V2Request, *, repo_root: Path, output_dir: Path
) -> Path:
    """Publish a new occurrence, preserving all source and historical V1 bytes."""
    root, output = repo_root.resolve(), output_dir.resolve()
    if not output.is_relative_to(root) or output == root:
        raise ValueError("Stage-0 output must be a new directory inside the workspace")
    materials = _request_materials(request)
    bindings = _provenance_bindings(request.provenance_claims, materials)
    payloads = _read_material_payloads(root, materials)
    output.mkdir(parents=True, exist_ok=False)
    copies = _publish_copies(output, materials, payloads)
    artifacts = _stage0_artifacts(request, materials, copies, bindings)
    for name, raw in artifacts.items():
        (output / name).write_bytes(raw)
    manifest = {
        "artifact": "stage0_manifest",
        "schema_version": 2,
        "stage": "0",
        "cohort_id": request.cohort_id,
        "approval_reference": request.approval_reference,
        "environment": request.environment,
        "copies": copies,
        "provenance_bindings": bindings,
        "biological_accuracy_accepted": False,
        "artifact_sha256": {name: sha256_bytes(raw) for name, raw in artifacts.items()},
    }
    path = output / "manifest.json"
    path.write_bytes(canonical_json_bytes(manifest))
    verify_stage0_v2(
        path,
        sha256_bytes(path.read_bytes()),
        tuple(name for name, item in materials.items() if item.role == "cohort"),
    )
    return path


def _read_material_payloads(
    root: Path, materials: Mapping[str, Stage0MaterialV2]
) -> dict[str, bytes]:
    payloads = {name: _inside(root, name).read_bytes() for name in materials}
    for name, item in materials.items():
        if sha256_bytes(payloads[name]) != item.source_sha256:
            raise ValueError("Stage-0 source digest mismatch before copy")
    return payloads


def _stage0_artifacts(
    request: Stage0V2Request,
    materials: Mapping[str, Stage0MaterialV2],
    copies: list[dict[str, object]],
    bindings: list[dict[str, object]],
) -> dict[str, bytes]:
    return {
        _CONTENT_CHECKS_JSON: canonical_json_bytes(copies),
        _PROVENANCE_MAP_JSON: canonical_json_bytes(bindings),
        _STAGE_REPORT_JSON: canonical_json_bytes(
            {
                "stage_status": "recorded_without_biological_acceptance",
                "biological_accuracy_accepted": False,
            }
        ),
        _COHORT_MANIFEST_JSON: canonical_json_bytes(
            {
                "artifact": "bioetl_target_cohort",
                "schema_version": 1,
                "cohort_id": request.cohort_id,
                "sources": [
                    asdict(item) for item in request.materials if item.role == "cohort"
                ],
            }
        ),
        _CONVERSION_LEDGERS_JSON: canonical_json_bytes(
            {
                item.source_path: materials[
                    item.conversion_ledger_source or ""
                ].source_sha256
                for item in request.materials
                if item.role == "cohort"
            }
        ),
    }


def _publish_copies(
    output: Path,
    materials: Mapping[str, Stage0MaterialV2],
    payloads: Mapping[str, bytes],
) -> list[dict[str, object]]:
    (output / "copies").mkdir()
    copies: list[dict[str, object]] = []
    for index, (name, material) in enumerate(sorted(materials.items())):
        relative = f"copies/{index:04d}-{material.source_sha256}.bin"
        (output / relative).write_bytes(payloads[name])
        copies.append(
            {
                **asdict(material),
                "sha256": material.source_sha256,
                "copy_path": relative,
                "byte_count": len(payloads[name]),
            }
        )
    return copies


def verify_stage0_v2(
    path: Path, expected_sha256: str, selected_cohort_sources: tuple[str, ...]
) -> VerifiedStage0V2:
    """Verify every copy and ledger before selecting the complete cohort set."""
    raw = path.read_bytes()
    if sha256_bytes(raw) != _require_sha256(expected_sha256):
        raise ValueError("expected pinned Stage-0 manifest")
    document = _object(raw)
    if (
        document.get("artifact"),
        document.get("schema_version"),
        document.get("stage"),
    ) != ("stage0_manifest", 2, "0"):
        raise ValueError("not a Stage-0 V2 manifest")
    entries, payloads = _verified_materials(path.parent, document)
    cohorts = _role_payloads("cohort", entries, payloads)
    _require_cohort_selection(cohorts, selected_cohort_sources)
    evidence = _role_payloads("evidence", entries, payloads)
    ledgers = _verify_conversion_ledgers(entries, payloads)
    artifacts = cast("dict[str, str]", document["artifact_sha256"])
    return VerifiedStage0V2(
        document,
        cohorts,
        evidence,
        tuple((name, sha256_bytes(raw)) for name, raw in sorted(cohorts.items())),
        tuple((name, sha256_bytes(raw)) for name, raw in sorted(evidence.items())),
        ledgers,
        artifacts[_COHORT_MANIFEST_JSON],
        artifacts[_CONVERSION_LEDGERS_JSON],
    )


def _role_payloads(
    role: MaterialRole,
    entries: Mapping[str, Stage0MaterialV2],
    payloads: Mapping[str, bytes],
) -> dict[str, bytes]:
    return {name: raw for name, raw in payloads.items() if entries[name].role == role}


def _require_cohort_selection(
    cohorts: Mapping[str, bytes], selected: tuple[str, ...]
) -> None:
    if not cohorts or set(selected) != set(cohorts):
        raise ValueError(
            "volume requires the complete pinned Stage-0 cohort source set"
        )
    if len(selected) != len(set(selected)):
        raise ValueError("duplicate Stage-0 cohort selection")


def _verified_materials(
    root: Path, document: Mapping[str, object]
) -> tuple[dict[str, Stage0MaterialV2], dict[str, bytes]]:
    artifacts = cast("dict[str, str]", document["artifact_sha256"])
    if not {
        _CONTENT_CHECKS_JSON,
        _PROVENANCE_MAP_JSON,
        _STAGE_REPORT_JSON,
        _COHORT_MANIFEST_JSON,
        _CONVERSION_LEDGERS_JSON,
    }.issubset(artifacts):
        raise ValueError("missing Stage-0 V2 proof artifacts")
    for name, digest in artifacts.items():
        if sha256_bytes(_inside(root, name).read_bytes()) != _require_sha256(digest):
            raise ValueError("Stage-0 proof hash mismatch")
    entries: dict[str, Stage0MaterialV2] = {}
    payloads: dict[str, bytes] = {}
    for item in cast(JsonObjectList, document["copies"]):
        material = _material_from_mapping(item)
        if material.source_path in entries:
            raise ValueError("duplicate Stage-0 material identity")
        raw = _inside(root, item["copy_path"]).read_bytes()
        _checked(raw, item["sha256"], item["byte_count"])
        if item["sha256"] != material.source_sha256:
            raise ValueError("Stage-0 source and copy digest differ")
        entries[material.source_path], payloads[material.source_path] = material, raw
    _verify_provenance(document, entries)
    _verify_role_artifacts(root, document, entries)
    return entries, payloads


def _verify_role_artifacts(
    root: Path, document: Mapping[str, object], entries: Mapping[str, Stage0MaterialV2]
) -> None:
    for key in ("cohort_id", "approval_reference", "environment"):
        _required_text(document.get(key))
    cohort = _object((root / _COHORT_MANIFEST_JSON).read_bytes())
    sources = cast(JsonObjectList, cohort.get("sources"))
    expected = [asdict(item) for item in entries.values() if item.role == "cohort"]
    if cohort.get("cohort_id") != document["cohort_id"] or sorted(
        sources, key=lambda row: str(row["source_path"])
    ) != sorted(expected, key=lambda row: str(row["source_path"])):
        raise ValueError("Stage-0 cohort role manifest differs from verified copies")
    _verify_ledger_index(root, entries)
    if json.loads((root / _CONTENT_CHECKS_JSON).read_bytes()) != document["copies"]:
        raise ValueError("Stage-0 content checks differ from verified copies")
    if json.loads((root / _PROVENANCE_MAP_JSON).read_bytes()) != document.get(
        "provenance_bindings", []
    ):
        raise ValueError("Stage-0 provenance artifact differs from verified bindings")


def _verify_ledger_index(root: Path, entries: Mapping[str, Stage0MaterialV2]) -> None:
    expected = {
        name: entries[item.conversion_ledger_source or ""].source_sha256
        for name, item in entries.items()
        if item.role == "cohort"
    }
    if _object((root / _CONVERSION_LEDGERS_JSON).read_bytes()) != expected:
        raise ValueError(
            "Stage-0 conversion ledger index differs from verified evidence"
        )
    report = _object((root / _STAGE_REPORT_JSON).read_bytes())
    if report.get("biological_accuracy_accepted") is not False:
        raise ValueError("technical Stage-0 cannot approve biological accuracy")


def _material_from_mapping(item: Mapping[str, object]) -> Stage0MaterialV2:
    return Stage0MaterialV2(
        _required_text(item["source_path"]),
        _require_sha256(item["source_sha256"]),
        cast("MaterialRole", item["role"]),
        _required_text(item["format_version"]),
        cast("str | None", item["target_kind"]),
        cast("str | None", item["conversion_ledger_source"]),
    )


def _verify_provenance(
    document: Mapping[str, object], entries: Mapping[str, Stage0MaterialV2]
) -> None:
    for claim in cast(JsonObjectList, document.get("provenance_bindings", [])):
        bound = ProvenanceClaim(
            _required_text(claim["field_id"]),
            _required_text(claim["source_ref"]),
            _require_sha256(claim["source_sha256"]),
            _required_text(claim["rule_or_process"]),
            _required_text(claim["confirmation_owner"]),
        )
        result = _provenance_bindings((bound,), entries)
        if result[0] != claim:
            raise ValueError(
                "Stage-0 provenance binding differs from copied source role"
            )


def _verify_conversion_ledgers(
    entries: Mapping[str, Stage0MaterialV2], payloads: Mapping[str, bytes]
) -> tuple[tuple[str, str], ...]:
    result: list[tuple[str, str]] = []
    for name, entry in entries.items():
        if entry.role != "cohort":
            continue
        result.append((name, _verify_one_conversion(name, entry, entries, payloads)))
    return tuple(sorted(result))


def _verify_one_conversion(
    name: str,
    entry: Stage0MaterialV2,
    entries: Mapping[str, Stage0MaterialV2],
    payloads: Mapping[str, bytes],
) -> str:
    ledger_name = entry.conversion_ledger_source or ""
    if ledger_name not in entries or entries[ledger_name].role != "evidence":
        raise ValueError("cohort conversion ledger must be copied evidence")
    ledger = _object(payloads[ledger_name])
    expected = _LEDGER_CONTRACT_BY_FORMAT.get(entry.format_version)
    if expected is None:
        raise ValueError("unsupported cohort conversion ledger")
    schema_version, producer_version = expected
    input_version = ledger.get("input_contract_version")
    if (
        entry.format_version == "bioetl_target_kernel_csv_v1"
        and input_version == "chembl_target_kernel_extended_v1"
    ):
        schema_version = 2
    if (
        ledger.get("artifact"),
        ledger.get("schema_version"),
        ledger.get("producer_version"),
    ) != ("bioetl_target_cohort_conversion", schema_version, producer_version) or (
        input_version
        not in (None, "chembl_target_kernel_v1", "chembl_target_kernel_extended_v1")
        or (
            entry.format_version == "bioetl_target_kernel_csv_v2"
            and input_version == "chembl_target_kernel_v1"
        )
    ):
        raise ValueError("unsupported cohort conversion ledger")
    canonical = cast(JsonObject, ledger["canonical"])
    if canonical.get("format_version") != entry.format_version:
        raise ValueError("conversion ledger canonical format differs from cohort")
    _checked(payloads[name], canonical["sha256"], canonical["byte_count"])
    raw = cast(JsonObject, ledger["raw_source"])
    matching = [
        key
        for key, material in entries.items()
        if material.role == "evidence" and material.source_sha256 == raw["sha256"]
    ]
    if not matching:
        raise ValueError("conversion ledger has no copied raw-source evidence")
    _checked(payloads[matching[0]], raw["sha256"], raw["byte_count"])
    _verify_conversion_rows(payloads[name], ledger)
    return sha256_bytes(payloads[ledger_name])


def _verify_channel_binding(
    row: Mapping[str, str], raw: JsonObject, index: int
) -> None:
    channels = json.loads(row.get("identity_channels") or "null")
    if (
        not isinstance(channels, list)
        or not channels
        or any(
            not isinstance(channel, dict)
            or channel.get("source_hash") != raw.get("sha256")
            or channel.get("source_record") != str(index)
            for channel in channels
        )
    ):
        raise ValueError("conversion identity channels lack source binding")


def _verify_conversion_rows(canonical: bytes, ledger: Mapping[str, object]) -> None:
    """Verify every canonical record binding rather than accepting a summary hash."""
    if ledger.get("source_schema_version") != "chembl.target.normalized_silver.v1":
        raise ValueError("conversion requires the normalized ChEMBL target v1 schema")
    _required_text(ledger.get("technical_mapping_reference"))
    _required_text(ledger.get("environment"))
    _, rows = read_csv_records(canonical, strict=False)
    records = cast(JsonObjectList, ledger["records"])
    metadata = cast(JsonObject, ledger["canonical"])
    if not rows or len(rows) != len(records) or metadata.get("row_count") != len(rows):
        raise ValueError(
            "conversion row count differs from the frozen canonical cohort"
        )
    for index, (row, record) in enumerate(zip(rows, records, strict=True), 1):
        expected = {
            "source_record": index,
            "canonical_row_id": row["input_row_id"],
            "canonical_row_sha256": sha256_bytes(canonical_json_bytes(row)),
        }
        _annotate_extended_conversion_row(expected, row, ledger, metadata, index)
        if record != expected:
            raise ValueError("conversion ledger row binding mismatch")


def _annotate_extended_conversion_row(
    expected: dict[str, object],
    row: Mapping[str, str],
    ledger: Mapping[str, object],
    metadata: Mapping[str, object],
    index: int,
) -> None:
    """Apply extended-input ledger annotations and source-binding checks."""
    extended = "chembl_target_kernel_extended_v1"
    if (
        ledger.get("input_contract_version") != extended
        and row.get("input_contract_version") != extended
    ):
        return
    expected["input_contract_version"] = extended
    if row.get("input_contract_version") != extended:
        raise ValueError("conversion row input contract mismatch")
    if metadata.get("format_version") != "bioetl_target_kernel_csv_v2":
        return
    _require_identity_channel_bindings(row, ledger, index)


def _require_identity_channel_bindings(
    row: Mapping[str, str], ledger: Mapping[str, object], index: int
) -> None:
    """Require every extended v2 channel to cite the conversion raw source."""
    channels = json.loads(row.get("identity_channels") or "null")
    raw = cast(JsonObject, ledger["raw_source"])
    if (
        not isinstance(channels, list)
        or not channels
        or any(
            not isinstance(channel, dict)
            or channel.get("source_hash") != raw.get("sha256")
            or channel.get("source_record") != str(index)
            for channel in channels
        )
    ):
        raise ValueError("conversion identity channels lack source binding")


__all__ = [
    "Stage0MaterialV2",
    "Stage0V2Request",
    "VerifiedStage0V2",
    "publish_stage0_v2",
    "verify_stage0_v2",
]
