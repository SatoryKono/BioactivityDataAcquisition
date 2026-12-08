"""Validation helpers for GoldWriter."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Any, Protocol, cast

from bioetl.domain.medallion import GoldWriteMode
from bioetl.domain.types import (
    GoldContractValidationError,
    GoldRejectReasonCode,
    build_gold_contract_reject_reason,
    classify_gold_schema_error_reason,
    resolve_gold_contract_version,
)

if TYPE_CHECKING:
    from datetime import datetime

    from bioetl.domain.types import GoldRecord, ScdConfig


def _invalid_numeric_value_kind(values: Iterable[object]) -> str | None:
    """Identify values Pandera can coerce but the original Delta payload retains."""
    from pandas.api.types import is_bool

    for value in values:
        if is_bool(value):
            return "boolean"
        if isinstance(value, str):
            return "string"
    return None


def _numeric_column_error(
    column: str,
    values: Iterable[object],
    records: list[GoldRecord],
    *,
    validated_dtype: object,
) -> str | None:
    """Check raw numeric values before sending the original records to Delta."""
    import pandas as pd

    invalid_kind = _invalid_numeric_value_kind(values)
    if invalid_kind is not None:
        return f"Numeric column '{column}' contains {invalid_kind} values"
    if not pd.api.types.is_integer_dtype(validated_dtype):
        return None

    raw_values = [record.get(column) for record in records]
    # Explicit object dtype preserves integers in a batch that also contains nulls.
    original = pd.Series(raw_values, dtype=object)
    message = f"Integer column '{column}' requires lossless values"
    try:
        converted = original.astype(validated_dtype).tolist()
    except (TypeError, ValueError, OverflowError):
        return message
    for value, coerced in zip(raw_values, converted, strict=True):
        if not pd.isna(value) and value != coerced:
            return message
    return None


class _RunInExecutorHost(Protocol):
    """Host contract for mixins that rely on executor offloading."""

    def _run_in_executor(
        self,
        func: Callable[..., object],
        *args: object,
    ) -> Awaitable[object]:
        """Execute callable in executor context."""
        ...


class GoldWriterValidationMixin:
    """Mixin with mode/record/schema validation helpers for Gold writes."""

    def _validate_write_mode(self, mode: str) -> GoldWriteMode:
        """Validate and return the write mode enum.

        Returns:
            GoldWriteMode enum value corresponding to the given mode string.
        """
        try:
            return GoldWriteMode(mode)
        except ValueError:
            valid_modes = [m.value for m in GoldWriteMode]
            raise ValueError(
                f"Invalid Gold write mode '{mode}'. Allowed: {valid_modes}"
            ) from None

    def _validate_records(self, records: list[GoldRecord]) -> None:
        """Validate that records list is not empty."""
        if not records:
            raise ValueError("No records to write")

    def _validate_scd2_requirements(
        self,
        mode: GoldWriteMode,
        scd_config: ScdConfig | None,
        ingestion_ts: datetime | None,
    ) -> None:
        """Validate SCD2-specific requirements."""
        if mode != GoldWriteMode.SCD2:
            return

        if scd_config is None:
            raise ValueError("scd_config required for SCD Type 2 mode")
        if scd_config.scd_type != 2:
            raise ValueError("scd_config.type must be 2 for SCD Type 2 mode")
        if not scd_config.business_keys:
            raise ValueError("scd_config.business_key required for SCD Type 2 mode")
        if ingestion_ts is None:
            raise ValueError(
                "ingestion_ts required for SCD Type 2 mode "
                "(timestamp must come from application layer per ADR-014)"
            )

    def _validate_schema_strict(
        self,
        schema: object,
        contract_version: str | None = None,
    ) -> None:
        """Validate that schema has strict=True."""
        is_strict = getattr(
            schema, "strict", getattr(getattr(schema, "Config", None), "strict", False)
        )
        if is_strict is not True:
            reject_reason = build_gold_contract_reject_reason(
                reason_code=GoldRejectReasonCode.CONTRACT_SCHEMA_FAILURE,
                contract_version=resolve_gold_contract_version(
                    schema,
                    explicit_contract_version=contract_version,
                ),
                rule_id="gold.contract.strict_schema",
                message="Gold layer requires strict=True schema validation",
            )
            raise GoldContractValidationError(reject_reason)

    async def _validate_records_against_schema(
        self: _RunInExecutorHost,
        records: list[GoldRecord],
        schema: object,
        contract_version: str | None = None,
    ) -> None:
        """Validate records against Pandera schema."""
        import pandas as pd
        import pandera.errors

        df = pd.DataFrame(records)
        try:
            schema_any: Any = schema  # Any: Pandera model class
            validated = cast(
                pd.DataFrame,
                await self._run_in_executor(
                    lambda: schema_any.validate(df, lazy=False)
                ),
            )
            for column in df.columns:
                dtype = validated[column].dtype
                message: str | None
                if pd.api.types.is_bool_dtype(dtype):
                    # Delta receives the original values. Pandera can coerce even
                    # the nonempty string "false" to True during validation.
                    if pd.api.types.infer_dtype(df[column], skipna=True) in (
                        "boolean",
                        "empty",
                    ):
                        continue
                    message = f"Boolean column '{column}' contains non-boolean values"
                elif pd.api.types.is_numeric_dtype(dtype):
                    message = _numeric_column_error(
                        column,
                        df[column],
                        records,
                        validated_dtype=dtype,
                    )
                    if message is None:
                        continue
                else:
                    continue
                reject_reason = build_gold_contract_reject_reason(
                    reason_code=GoldRejectReasonCode.CONTRACT_SCHEMA_FAILURE,
                    contract_version=resolve_gold_contract_version(
                        schema, explicit_contract_version=contract_version
                    ),
                    rule_id="gold.contract.schema",
                    message=message,
                )
                raise GoldContractValidationError(reject_reason)
        except (pandera.errors.SchemaError, pandera.errors.SchemaErrors) as exc:
            reason_code = classify_gold_schema_error_reason(exc)
            reject_reason = build_gold_contract_reject_reason(
                reason_code=reason_code,
                contract_version=resolve_gold_contract_version(
                    schema,
                    explicit_contract_version=contract_version,
                ),
                rule_id=(
                    "gold.contract.required_fields"
                    if reason_code == GoldRejectReasonCode.CONTRACT_REQUIRED_FAILURE
                    else "gold.contract.schema"
                ),
                message=f"Schema validation failed: {exc}",
                details={"error_type": exc.__class__.__name__},
            )
            raise GoldContractValidationError(reject_reason, original=exc) from exc


__all__ = ["GoldWriterValidationMixin"]
