"""Pure canonical-row projection for a frozen normalized target cohort."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

import pyarrow as pa

from bioetl.infrastructure.schemas.silver_chembl_core import CHEMBL_TARGET_SCHEMA
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.identity_channels import (
    _classifier_owned_field,
    candidate_business_fields,
)
from iuphar_target_class.stage0.io import (
    canonical_csv_bytes,
    canonical_json_bytes,
    sha256_bytes,
)

from .cohort_contract import (
    _CANONICAL_COLUMNS,
    _CLASSIFIER_OWNED,
    _EXTENDED_IDENTITY_COLUMNS,
    CANONICAL_FORMAT_V1,
    KERNEL_EXTENDED_V1,
    CohortConversionError,
    CohortExportRequest,
    _direct_identity,
    _validate_request,
    _validate_source_row,
    columns_for_input_contract,
)
from .ec_projection import prepare_ec_input

_TRUE_TOKENS = frozenset({"true", "1", "yes"})
_FALSE_TOKENS = frozenset({"false", "0", "no"})
_SCHEMA_FIELDS = {field.name: field.type for field in CHEMBL_TARGET_SCHEMA}


def render_canonical_target_rows(
    rows: Sequence[Mapping[str, object]],
    *,
    request: CohortExportRequest,
    replay_version: str | None = None,
) -> tuple[bytes, tuple[str, ...], list[dict[str, object]]]:
    """Pure Arrow/Delta caller seam using the same runtime field projection.

    CANDIDATE_REPLAY_V1 selects only standalone Silver business fields.
    Callers must freeze their whole source snapshot before using the published
    file exporter. This projection does not attest to source admission.
    """
    _validate_request(request, replay_version=replay_version)
    columns = columns_for_input_contract(request.input_contract_version)
    if request.canonical_format_version != CANONICAL_FORMAT_V1:
        columns = tuple(
            dict.fromkeys(
                (*columns, *_CANONICAL_COLUMNS[request.canonical_format_version])
            )
        )
    converted: list[dict[str, str]] = []
    ledger: list[dict[str, object]] = []
    seen: set[str] = set()
    for index, row in enumerate(rows, 1):
        source = candidate_business_fields(row) if replay_version is not None else row
        projected = _canonical_row(source, request, columns, source_record=index)
        identity = projected["input_row_id"]
        if identity in seen:
            raise CohortConversionError(
                f"duplicate target identity at source record {index}: {identity}",
                index,
                identity,
            )
        seen.add(identity)
        converted.append(projected)
        record: dict[str, object] = {
            "source_record": index,
            "canonical_row_id": identity,
            "canonical_row_sha256": sha256_bytes(canonical_json_bytes(projected)),
        }
        # Keep v1 ledger row bindings byte-identical; extended may annotate.
        if request.input_contract_version == KERNEL_EXTENDED_V1:
            record["input_contract_version"] = KERNEL_EXTENDED_V1
        ledger.append(record)
    if not converted:
        raise ValueError("empty normalized target cohort cannot be admitted")
    return (
        canonical_csv_bytes(columns, converted),
        tuple(row["input_row_id"] for row in converted),
        ledger,
    )


def _restore_normalized_silver_types(
    row: Mapping[str, object],
) -> dict[str, object]:
    """Rebuild Silver scalar types so CSV transport matches Arrow/runtime rows."""
    restored: dict[str, object] = {}
    for key, value in row.items():
        field_type = _SCHEMA_FIELDS.get(key)
        if field_type is None:
            restored[key] = value
            continue
        if value == "" or value is None:
            restored[key] = None
            continue
        if pa.types.is_boolean(field_type):
            restored[key] = _as_bool(value, key)
        elif pa.types.is_integer(field_type):
            restored[key] = _as_int(value, key)
        elif pa.types.is_floating(field_type):
            restored[key] = _as_float(value, key)
        else:
            restored[key] = value
    return restored


def _as_bool(value: object, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        token = value.strip().casefold()
        if token in _TRUE_TOKENS:
            return True
        if token in _FALSE_TOKENS:
            return False
    raise ValueError(f"normalized Silver field {field} must be a boolean")


def _as_int(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"normalized Silver field {field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"normalized Silver field {field} must be an integer")
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"-?[1-9]\d*|0", text, flags=re.ASCII) is not None:
            return int(text)
    raise ValueError(f"normalized Silver field {field} must be an integer")


def _as_float(value: object, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"normalized Silver field {field} must be a float")
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"normalized Silver field {field} must be a float")
        return number
    if isinstance(value, str):
        text = value.strip()
        try:
            number = float(text)
        except ValueError as error:
            raise ValueError(
                f"normalized Silver field {field} must be a float"
            ) from error
        if not math.isfinite(number):
            raise ValueError(f"normalized Silver field {field} must be a float")
        return number
    raise ValueError(f"normalized Silver field {field} must be a float")


def _reject_classifier_owned_scalars(typed: Mapping[str, object]) -> None:
    banned = (
        "iuphar_family_id",
        "iuphar_family_name",
        "iuphar_type_name",
        "iuphar_type_index",
        "iuphar_class",
        "effective_class",
    )
    if any(name in typed for name in banned):
        raise ValueError("normalized V30 input cannot reuse classification outputs")


def _extended_canonical_fields(
    fields: Mapping[str, str | None], typed: Mapping[str, object]
) -> dict[str, str]:
    _reject_classifier_owned_scalars(typed)
    result = {name: fields.get(name) or "" for name in _EXTENDED_IDENTITY_COLUMNS}
    for name in ("ensembl_gene", "entrez_gene"):
        if name in fields:
            result[f"{name}_id"] = fields[name] or ""
    return result


def _validate_direct_column(direct_column: str, input_contract: str) -> None:
    if input_contract == KERNEL_EXTENDED_V1 and any(
        _classifier_owned_field(direct_column)
        or part in _CLASSIFIER_OWNED
        or part in {"target_id", "target_chembl_id", "entity_id"}
        for part in re.split(r"\.|__", direct_column)
    ):
        raise ValueError(
            "classifier-owned or ChEMBL identity cannot be selected as direct IUPHAR identity"
        )


def _canonical_row(
    row: Mapping[str, object],
    request: CohortExportRequest,
    columns: tuple[str, ...],
    *,
    source_record: int,
) -> dict[str, str]:
    typed = _restore_normalized_silver_types(row)
    _validate_source_row(typed, request.input_contract_version)
    data = {
        key: value
        for key, value in typed.items()
        if not key.startswith("_") and key not in {"entity_id", "content_hash"}
    }
    direct_column = request.direct_iuphar_id_column
    direct_id = None
    if direct_column is not None:
        _validate_direct_column(direct_column, request.input_contract_version)
        direct_id = _direct_identity(typed, direct_column)
        data["iuphar_target_id"] = direct_id
    taxon = str(data["taxonomy_id"])
    if request.standalone_ec_matching_policy is not None:
        data = prepare_ec_input(data, joined=False, component_identity_only=True)
    fields = project_target_fields(
        data,
        taxon,
        input_contract_version=request.input_contract_version,
        source_record=str(source_record),
        source_hash=request.source_sha256,
        matching_policy_version=request.standalone_ec_matching_policy,
    )
    if (
        direct_column is not None
        and request.input_contract_version == KERNEL_EXTENDED_V1
    ):
        fields["target_id"] = direct_id
    projected = {
        "input_row_id": "chembl.target:" + str(typed["target_id"]),
        "target_kind": "protein",
        **{name: fields.get(name) or "" for name in columns[2:]},
    }
    if request.canonical_format_version != CANONICAL_FORMAT_V1:
        projected.update(_extended_canonical_fields(fields, typed))
    if any(name not in projected for name in columns):
        missing = [name for name in columns if name not in projected]
        raise ValueError(f"canonical projection missing columns: {missing}")
    return {name: projected[name] for name in columns}
