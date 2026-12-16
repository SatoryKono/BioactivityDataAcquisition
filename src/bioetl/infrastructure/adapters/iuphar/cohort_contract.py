"""Typed source contract for canonical ChEMBL target cohort conversion."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from bioetl.infrastructure.config.target_classification_profile import (
    target_classification_fields_for_version,
)
from iuphar_target_class.identifier_roles import EC_EFFECTIVE_POLICIES
from iuphar_target_class.identity_channels import (
    CLASSIFIER_OWNED_INPUT_FIELDS,
    _classifier_owned_field,
    candidate_replay_enabled,
)

NORMALIZED_TARGET_SCHEMA = "chembl.target.normalized_silver.v1"
CSV_SOURCE_FORMAT = "chembl_target_silver_csv_v1"
ARROW_SOURCE_FORMAT = "chembl_target_silver_arrow_ipc_v1"
KERNEL_V1: Final = "chembl_target_kernel_v1"
KERNEL_EXTENDED_V1: Final = "chembl_target_kernel_extended_v1"
CanonicalFormatVersion = Literal[
    "bioetl_target_kernel_csv_v1", "bioetl_target_kernel_csv_v2"
]
CANONICAL_FORMAT_V1: CanonicalFormatVersion = "bioetl_target_kernel_csv_v1"
CANONICAL_FORMAT_V2: CanonicalFormatVersion = "bioetl_target_kernel_csv_v2"
COHORT_PRODUCER_V1 = "bioetl-target-cohort-export-v1"
COHORT_PRODUCER_V2 = "bioetl-target-cohort-export-v2"
_RESERVED = frozenset(
    {
        "input_row_id",
        "target_kind",
        "import_profile",
        "source_path",
        "source_sha256",
        "source_record",
        "source_business_data",
    }
)
_REQUIRED = frozenset(
    {
        "target_id",
        "target_type",
        "taxonomy_id",
        "pref_name",
        "organism",
        "component_accessions",
    }
)
_LEGACY_CLASSIFIER_OWNED = frozenset(target_classification_fields_for_version("3.1.0"))
_CLASSIFIER_OWNED = frozenset(
    {
        *target_classification_fields_for_version("3.3.0"),
        *CLASSIFIER_OWNED_INPUT_FIELDS,
    }
)
_COLUMNS_V1 = (
    "input_row_id",
    "target_kind",
    "target_chembl_id",
    "target_id",
    "uniprot",
    "uniprot_equivalent",
    "uniprot_xref",
    "organism",
    "name",
    "source_organism",
    "synonyms",
    "ec",
    "gene_symbol",
    "gene_id",
    "source_business_data",
)
_EXTENDED_IDENTITY_COLUMNS = (
    "ensembl_gene_id",
    "entrez_gene_id",
    "hgnc_name",
    "gene_name",
)
_COLUMNS_V2 = (*_COLUMNS_V1, *_EXTENDED_IDENTITY_COLUMNS)
_COLUMNS = _COLUMNS_V1
_CANONICAL_COLUMNS = {
    CANONICAL_FORMAT_V1: _COLUMNS_V1,
    CANONICAL_FORMAT_V2: _COLUMNS_V2,
}
_CANONICAL_PRODUCERS = {
    CANONICAL_FORMAT_V1: COHORT_PRODUCER_V1,
    CANONICAL_FORMAT_V2: COHORT_PRODUCER_V2,
}
_EXTENDED_COLUMNS = (
    *_COLUMNS,
    "ensembl_gene",
    "entrez_gene",
    "hgnc_name",
    "gene_name",
    "identity_channels",
    "input_contract_version",
    "independent_family_assertion",
)


class CohortConversionError(ValueError):
    """A rejected record with an explicit diagnostic for the immutable ledger."""

    def __init__(self, message: str, source_record: int, row_id: str) -> None:
        super().__init__(message)
        self.source_record = source_record
        self.row_id = row_id


@dataclass(frozen=True, slots=True)
class CohortExportRequest:
    """Technical source contract; no field grants biological/reference approval."""

    source_path: Path
    source_sha256: str
    source_format: Literal[
        "chembl_target_silver_csv_v1", "chembl_target_silver_arrow_ipc_v1"
    ]
    source_schema_version: str
    approval_reference: str
    environment: str
    target_kind: Literal["protein"] = "protein"
    direct_iuphar_id_column: str | None = None
    input_contract_version: Literal[
        "chembl_target_kernel_v1", "chembl_target_kernel_extended_v1"
    ] = KERNEL_V1
    canonical_format_version: CanonicalFormatVersion = CANONICAL_FORMAT_V1
    standalone_ec_matching_policy: str | None = None


@dataclass(frozen=True, slots=True)
class CanonicalCohortExport:
    canonical_path: Path
    raw_copy_path: Path
    conversion_ledger_path: Path
    canonical_sha256: str
    raw_sha256: str
    conversion_ledger_sha256: str
    row_ids: tuple[str, ...]


def columns_for_input_contract(version: str) -> tuple[str, ...]:
    """Select versioned canonical columns; v1 remains byte-stable."""
    if version == KERNEL_V1:
        return _COLUMNS
    if version == KERNEL_EXTENDED_V1:
        return _EXTENDED_COLUMNS
    raise ValueError("unsupported canonical input contract version")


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


def _validate_request(
    request: CohortExportRequest, *, replay_version: str | None = None
) -> None:
    if (
        candidate_replay_enabled(replay_version)
        and request.direct_iuphar_id_column is not None
    ):
        raise ValueError(
            "candidate Silver replay cannot declare a direct IUPHAR identity"
        )
    if (
        request.source_schema_version != NORMALIZED_TARGET_SCHEMA
        or request.target_kind != "protein"
    ):
        raise ValueError("explicit normalized ChEMBL target v1 protein schema required")
    if request.source_format not in {CSV_SOURCE_FORMAT, ARROW_SOURCE_FORMAT}:
        raise ValueError("unsupported normalized target source format")
    if request.canonical_format_version not in _CANONICAL_COLUMNS:
        raise ValueError("unsupported canonical cohort format version")
    if not request.approval_reference.strip() or not request.environment.strip():
        raise ValueError(
            "technical mapping reference and execution environment required"
        )
    if re.fullmatch(r"[0-9a-f]{64}", request.source_sha256) is None:
        raise ValueError("expected pinned normalized source SHA-256")
    if (
        request.standalone_ec_matching_policy is not None
        and request.standalone_ec_matching_policy not in EC_EFFECTIVE_POLICIES
    ):
        raise ValueError("standalone EC preparation requires an EC matching policy")
    if request.input_contract_version not in {KERNEL_V1, KERNEL_EXTENDED_V1}:
        raise ValueError("unsupported canonical input contract version")
    if request.direct_iuphar_id_column in {
        "target_id",
        "target_chembl_id",
        "entity_id",
    }:
        raise ValueError("ChEMBL identity cannot be selected as direct IUPHAR identity")
