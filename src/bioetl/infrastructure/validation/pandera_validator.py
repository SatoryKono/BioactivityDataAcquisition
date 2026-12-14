# Boundary object/payload typing residual at this module.
"""Pandera-based Medallion layer validators.

Implements SilverValidatorPort and GoldValidatorPort using Pandera for
DataFrame validation at each Medallion layer.

Refactored to extract common validation logic into BasePanderaValidator.
"""

from __future__ import annotations

__all__ = [
    "BasePanderaValidator",
    "NoOpValidator",
    "PanderaGoldValidator",
    "PanderaSilverValidator",
]

from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar, cast

from bioetl.domain.types import JsonDict, ValidationResult

if TYPE_CHECKING:
    import pandas as pd

    # Prefer pandera.pandas: top-level pandera.DataFrameSchema is the deprecated
    # shim (pandera._pandas_deprecated) and is a different type under 0.31+.
    # Sunset review date: 2026-12-31 — re-check whether the top-level shim
    # still exists upstream; this module already uses the canonical path.
    # Codemod: keep `import pandera.pandas as pa`; do NOT reintroduce
    # top-level `pandera.DataFrameSchema` references.
    import pandera.pandas as pa


def _materialize_pandera_schema(
    schema: pa.DataFrameSchema | None,
) -> pa.DataFrameSchema | None:
    """Resolve DataFrameModel classes to ``DataFrameSchema`` via ``to_schema``.

    Pandera DataFrameModel metaclasses expose validation through the class but
    do not provide ``.columns``. Materializing unlocks nullable dtype helpers
    and column reordering on Gold/Silver validators (#11212).
    """
    if schema is None:
        return None
    to_schema = getattr(schema, "to_schema", None)
    if callable(to_schema):
        return cast("Callable[[], pa.DataFrameSchema]", to_schema)()
    return schema


def _seed_dq_defaults(frame: pd.DataFrame) -> pd.DataFrame:
    """Seed only wholly missing DQ columns already present in the schema frame."""
    for name, default in {"_dq_warn": False, "_dq_error": False, "_index": 0}.items():
        if name not in frame.columns:
            continue
        if frame[name].isna().all():
            frame[name] = default
    return frame


class BasePanderaValidator:
    """Base Pandera validator with common validation logic.

    Provides shared initialization and validation flow for Silver and Gold
    layer validators. Subclasses can override _validate_with_schema() for
    layer-specific validation behavior.

    Attributes:
        layer_name: Name of the Medallion layer ("Silver" or "Gold").
        _schema: Pandera DataFrameSchema for validation.
        _strict: If True, validation fails when schema is None.

    """

    layer_name: ClassVar[str] = "Base"

    def __init__(
        self, schema: pa.DataFrameSchema | None = None, *, strict: bool = False
    ) -> None:
        """Initialize Pandera validator.

        Args:
            schema: Pandera DataFrameSchema for validation. If None and strict=False,
                validation is skipped. If None and strict=True, validation fails.
            strict: If True, requires schema to be provided. Default False for
                backward compatibility. Sunset review 2026-12-31 (#10535):
                flip the default to strict validation once callers migrate
                (codemod: pass strict=True explicitly where a schema is
                required).

        """
        self._schema = _materialize_pandera_schema(schema)
        self._strict = strict

    def rebind_schema(self, schema: pa.DataFrameSchema | None) -> BasePanderaValidator:
        """Return a same-class validator bound to ``schema`` without private attrs."""
        return type(self)(schema=schema, strict=self._strict)

    def validate(
        self,
        records: list[
            JsonDict  # Any: validated records have heterogeneous field types
        ],  # Any: validated records have heterogeneous field types
    ) -> ValidationResult:  # Any: validated records have heterogeneous field types
        """Validate records using Pandera schema.

        Args:
            records: List of record dictionaries to validate.

        Returns:
            ValidationResult with valid flag and any error messages.

        """
        if not records:
            return ValidationResult(valid=True)

        if not self._schema:
            if self._strict:
                return ValidationResult(
                    valid=False,
                    errors=[f"{self.layer_name} schema is required but not provided"],
                )
            return ValidationResult(valid=True)

        import pandas as pd

        df = pd.DataFrame(records)
        return self._validate_with_schema(df)

    def _seed_missing_nullable_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Insert nullable fields relative to supplied schema fields, retaining extras."""
        if self._schema is None or not hasattr(self._schema, "columns"):
            return df
        seeded = df.copy()
        columns = list(self._schema.columns)
        for index, name in enumerate(columns):
            if name in seeded.columns or not self._schema.columns[name].nullable:
                continue
            following = next(
                (field for field in columns[index + 1 :] if field in seeded.columns),
                None,
            )
            position = (
                len(seeded.columns)
                if following is None
                else seeded.columns.get_loc(following)
            )
            seeded.insert(position, name, None)
        return seeded

    def _reorder_to_schema(self, df: pd.DataFrame) -> pd.DataFrame:
        """Reorder DataFrame columns to match schema definition order, if schema is ordered.

        If schema is not ordered, preserves DataFrame order but ensures schema columns are validated.
        Skips reordering for DataFrameModel classes that lack .columns.

        Returns:
            DataFrame reordered to schema (if ordered), or original DataFrame (if unordered).
        """
        assert self._schema is not None
        if not hasattr(self._schema, "columns"):
            return df
        df = self._seed_missing_nullable_columns(df)
        if self._schema.ordered:
            return df
        schema_cols = list(self._schema.columns.keys())
        df_cols = df.columns.tolist()
        schema_set = set(schema_cols)
        ordered = [c for c in schema_cols if c in df_cols]
        extra = [c for c in df_cols if c not in schema_set]
        return df[ordered + extra]

    def _normalize_nullable_integer_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Cast nullable integer schema columns away from pandas object dtype.

        Single-record validation commonly builds DataFrames where nullable integer
        fields become `object` because the row contains `None`. Pandera then sees a
        dtype mismatch before semantic checks run. Normalize only columns that the
        schema explicitly marks as nullable integers, and leave non-castable values
        untouched so validation can still fail normally.
        """
        assert self._schema is not None
        if not hasattr(self._schema, "columns"):
            return df

        normalized = df.copy()
        for name, column in self._schema.columns.items():
            if name not in normalized.columns:
                continue
            if not getattr(column, "nullable", False):
                continue

            dtype_name = str(getattr(column, "dtype", "")).lower()
            if "int" not in dtype_name:
                continue

            series = normalized[name]
            if str(series.dtype) != "object":
                continue

            try:
                normalized[name] = series.astype("Int64")
            except (TypeError, ValueError):
                continue

        return normalized

    def _normalize_nullable_boolean_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Cast nullable boolean schema columns away from pandas object dtype.

        Single-record or all-null batches often materialize nullable boolean
        fields as pandas `object`, which causes Pandera dtype checks to fail
        before semantic validation runs. Normalize only schema-declared nullable
        boolean columns and leave non-castable values untouched so invalid
        lexemes still fail validation normally.
        """
        assert self._schema is not None
        if not hasattr(self._schema, "columns"):
            return df

        normalized = df.copy()
        for name, column in self._schema.columns.items():
            if name not in normalized.columns:
                continue
            if not getattr(column, "nullable", False):
                continue

            # Only coerce object → pandas BooleanDtype when the schema already
            # declares ``boolean``. Casting against plain ``bool`` yields
            # ``expected bool, got boolean`` (see #11212 / #11213).
            dtype_name = str(getattr(column, "dtype", "")).lower()
            if "boolean" not in dtype_name:
                continue

            series = normalized[name]
            if str(series.dtype) != "object":
                continue

            try:
                normalized[name] = series.astype("boolean")
            except (TypeError, ValueError):
                continue

        return normalized

    def _validate_with_schema(self, df: pd.DataFrame) -> ValidationResult:
        """Validate DataFrame against schema.

        Override in subclasses for layer-specific validation behavior.

        Note: This method is only called when self._schema is not None,
        as verified by the validate() method.

        Args:
            df: Pandas DataFrame to validate.

        Returns:
            ValidationResult with valid flag and any error messages.

        """
        assert self._schema is not None  # Guaranteed by validate()
        from pandera.errors import SchemaError, SchemaErrors

        try:
            df_to_validate = self._seed_missing_nullable_columns(df)
            df_to_validate = self._normalize_nullable_integer_columns(df_to_validate)
            df_to_validate = self._normalize_nullable_boolean_columns(df_to_validate)
            df_to_validate = self._reorder_to_schema(df_to_validate)
            self._schema.validate(df_to_validate, lazy=True)
            return ValidationResult(valid=True)
        except (SchemaError, SchemaErrors, KeyError, TypeError, ValueError) as e:
            return ValidationResult(valid=False, errors=[str(e)])


class PanderaSilverValidator(BasePanderaValidator):
    """Silver validator using Pandera DataFrameSchema.

    Validates records against a Pandera schema before writing to Silver layer.
    Implements SilverValidatorPort protocol.

    In strict mode, validation fails if no schema is provided.
    Production Silver writes default to strict (fail-closed) binding.

    Args:
        schema: Pandera DataFrameSchema for validation. If None and strict=False,
            validation is skipped. If None and strict=True, validation fails.
        strict: If True, requires schema to be provided. Default True so unbound
            Silver contracts fail closed unless an explicit opt-out is chosen.

    """

    layer_name: ClassVar[str] = "Silver"

    def __init__(
        self, schema: pa.DataFrameSchema | None = None, *, strict: bool = True
    ) -> None:
        """Initialize Silver validator with strict schema binding by default."""
        super().__init__(schema=schema, strict=strict)

    def _reindex_non_strict(self, df: pd.DataFrame) -> pd.DataFrame:
        assert self._schema is not None
        schema_columns = list(self._schema.columns.keys())
        supplied = [name for name in df.columns if name in self._schema.columns]
        missing = [name for name in schema_columns if name not in df.columns]
        df_to_validate = self._seed_missing_nullable_columns(df[supplied])
        if not self._schema.ordered:
            df_to_validate = df_to_validate.reindex(columns=schema_columns)
        else:
            for name in missing:
                if name not in df_to_validate.columns:
                    df_to_validate[name] = None
        return _seed_dq_defaults(df_to_validate)

    def _validate_with_schema(self, df: pd.DataFrame) -> ValidationResult:
        """Validate Silver frames; non-strict mode ignores extra columns.

        Composite merged Silver writes attach provider-qualified extras
        (``chembl.assay.*``, ``content_hash``). Production Silver schemas are
        typically strict, so extras fail unless the frame is reindexed onto
        the contract columns first. Missing DQ flags are seeded to False.
        """
        assert self._schema is not None
        from pandera.errors import SchemaError, SchemaErrors

        try:
            self.validate_frame(df)
            return ValidationResult(valid=True)
        except (SchemaError, SchemaErrors, KeyError, TypeError, ValueError) as e:
            return ValidationResult(valid=False, errors=[str(e)])

    def validate_frame(self, df: pd.DataFrame) -> pd.DataFrame:
        """Return the coerced contract columns using the Silver validation rules."""
        if self._schema is None:
            raise ValueError("Silver schema is required to validate a frame")
        if not self._strict and hasattr(self._schema, "columns"):
            df_to_validate = self._reindex_non_strict(df)
        else:
            df_to_validate = self._seed_missing_nullable_columns(df)
        df_to_validate = self._normalize_nullable_integer_columns(df_to_validate)
        df_to_validate = self._normalize_nullable_boolean_columns(df_to_validate)
        df_to_validate = self._reorder_to_schema(df_to_validate)
        return self._schema.validate(df_to_validate, lazy=True)


class PanderaGoldValidator(BasePanderaValidator):
    """Gold validator using Pandera DataFrameSchema.

    Validates records against a Pandera schema before writing to Gold layer.
    Implements GoldValidatorPort protocol.

    In strict mode, validation fails if no schema is provided.
    When strict=False, allows extra columns by validating only schema columns.

    Args:
        schema: Pandera DataFrameSchema for validation. If None and strict=False,
            validation is skipped. If None and strict=True, validation fails.
        strict: If True, requires schema to be provided. Default True to enforce
            strict Gold validation.

    """

    layer_name: ClassVar[str] = "Gold"

    def __init__(
        self, schema: pa.DataFrameSchema | None = None, *, strict: bool = True
    ) -> None:
        """Initialize Gold validator with strict validation by default."""
        super().__init__(schema=schema, strict=strict)

    def _validate_with_schema(self, df: pd.DataFrame) -> ValidationResult:
        """Validate DataFrame with Gold-specific handling for extra columns.

        When strict=False, filters DataFrame to schema columns only before
        validation. This allows extra columns to pass through to Gold layer
        without failing validation.

        Note: This method is only called when self._schema is not None,
        as verified by the validate() method.

        Args:
            df: Pandas DataFrame to validate.

        Returns:
            ValidationResult with valid flag and any error messages.

        """
        assert self._schema is not None  # Guaranteed by validate()
        from pandera.errors import SchemaError, SchemaErrors

        try:
            # If strict is False, we want to allow extra columns.
            # Filter DataFrame to only include columns in the schema before validation.
            # This way we validate that columns KNOWN to the schema are correct,
            # and ignore extra ones (pass them through).
            if not self._strict and hasattr(self._schema, "columns"):
                schema_columns = set(self._schema.columns.keys())
                # Also include index columns if any
                if self._schema.index:
                    schema_columns.update(self._schema.index.names)

                # Filter DF to only schema columns
                # Handle case where schema column is NOT in df (missing column) - Pandera handles that.
                cols_to_keep = [name for name in df.columns if name in schema_columns]
                df_to_validate = self._reorder_to_schema(df[cols_to_keep])  # pyright: ignore[reportArgumentType]

            else:
                df_to_validate = self._reorder_to_schema(df)

            df_to_validate = self._normalize_nullable_integer_columns(df_to_validate)
            df_to_validate = self._normalize_nullable_boolean_columns(df_to_validate)
            self._schema.validate(df_to_validate, lazy=True)
            return ValidationResult(valid=True)
        except (SchemaError, SchemaErrors, KeyError, TypeError, ValueError) as e:
            return ValidationResult(valid=False, errors=[str(e)])


class NoOpValidator:
    """No-operation validator for pipelines without schema validation.

    Implements both SilverValidatorPort and GoldValidatorPort protocols
    with pass-through behavior. Used when validation is not required.
    """

    def validate(
        self,
        records: list[
            JsonDict  # Any: validated records have heterogeneous field types
        ],  # Any: validated records have heterogeneous field types
    ) -> ValidationResult:  # Any: validated records have heterogeneous field types
        """Pass through records without validation.

        Args:
            records: List of record dictionaries (ignored).

        Returns:
            ValidationResult indicating valid (always True for no-op).

        """
        del records  # Unused - NoOp always returns valid
        return ValidationResult(valid=True)
