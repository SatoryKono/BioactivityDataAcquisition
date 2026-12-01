"""Pure canonical-row projection for a frozen normalized target cohort."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

import pyarrow as pa

from bioetl.infrastructure.config.target_classification_profile import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.schemas.silver_chembl_core import CHEMBL_TARGET_SCHEMA
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.identity_channels import (
    CLASSIFIER_OWNED_INPUT_FIELDS,
    _classifier_owned_field,
)
from iuphar_target_class.stage0.io import (
    canonical_csv_bytes,
    canonical_json_bytes,
    sha256_bytes,
)

from .cohort_contract import (
    _CANONICAL_COLUMNS,
    _EXTENDED_IDENTITY_COLUMNS,
    _REQUIRED,
    _RESERVED,
    CANONICAL_FORMAT_V1,
    KERNEL_EXTENDED_V1,
    CohortConversionError,
    CohortExportRequest,
    _validate_request,
    columns_for_input_contract,
)

_TRUE_TOKENS = frozenset({"true", "1", "yes"})
_FALSE_TOKENS = frozenset({"false", "0", "no"})
_SCHEMA_FIELDS = {field.name: field.type for field in CHEMBL_TARGET_SCHEMA}
_LEGACY_CLASSIFIER_OWNED = frozenset(target_classification_fields_for_version("3.1.0"))
_CLASSIFIER_OWNED = frozenset(
    {
        *target_classification_fields_for_version("3.3.0"),
        *CLASSIFIER_OWNED_INPUT_FIELDS,
    }
)


def render_canonical_target_rows(
    rows: Sequence[Mapping[str, object]], *, request: CohortExportRequest
) -> tuple[bytes, tuple[str, ...], list[dict[str, object]]]:
    """Pure Arrow/Delta caller seam using the same runtime field projection.

    Callers must freeze their whole source snapshot before using the published
    file exporter; this projection alone is not a source/admission receipt.
    """
    _validate_request(request)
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
        projected = _canonical_row(row, request, columns, source_record=index)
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
    return {name: fields.get(name) or "" for name in _EXTENDED_IDENTITY_COLUMNS}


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
        if request.input_contract_version == KERNEL_EXTENDED_V1 and any(
            _classifier_owned_field(direct_column)
            or part in _CLASSIFIER_OWNED
            or part in {"target_id", "target_chembl_id", "entity_id"}
            for part in re.split(r"\.|__", direct_column)
        ):
            raise ValueError(
                "classifier-owned or ChEMBL identity cannot be selected as direct IUPHAR identity"
            )
        direct_id = _direct_identity(typed, direct_column)
        data["iuphar_target_id"] = direct_id
    taxon = str(data["taxonomy_id"])
    fields = project_target_fields(
        data,
        taxon,
        input_contract_version=request.input_contract_version,
        source_record=str(source_record),
        source_hash=request.source_sha256,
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


def _validate_source_row(
    row: Mapping[str, object], input_contract_version: str
) -> None:
    if not _REQUIRED.issubset(row) or _RESERVED.intersection(row):
        raise ValueError(
            "normalized target schema missing fields or reserved importer fields supplied"
        )
    owned = (
        _CLASSIFIER_OWNED
        if input_contract_version == KERNEL_EXTENDED_V1
        else _LEGACY_CLASSIFIER_OWNED
    )
    if any(key in row for key in owned):
        raise ValueError("normalized input cannot reuse classification outputs")
    if row["target_type"] != "SINGLE PROTEIN":
        raise ValueError("normalized cohort requires explicit SINGLE PROTEIN rows")
    if re.fullmatch(r"CHEMBL\d+", str(row["target_id"]), flags=re.ASCII) is None:
        raise ValueError("normalized cohort requires a valid ChEMBL target identity")
    if (
        type(row["taxonomy_id"]) is bool
        or re.fullmatch(r"[1-9]\d*", str(row["taxonomy_id"]), flags=re.ASCII) is None
    ):
        raise ValueError("normalized cohort requires confirmed canonical TaxID values")


def _direct_identity(row: Mapping[str, object], column: str) -> str | None:
    if column not in row:
        raise ValueError("declared direct IUPHAR identity column is absent")
    value = row[column]
    if value in (None, ""):
        return None
    if re.fullmatch(r"[1-9]\d*", str(value), flags=re.ASCII) is None:
        raise ValueError("direct IUPHAR identity must be explicit positive ASCII text")
    return str(value)
