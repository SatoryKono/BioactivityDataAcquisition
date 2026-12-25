"""Copy qualified composite lineage anchors before the Silver hash check."""

from __future__ import annotations

import polars as pl


def materialize_v40_composite_lineage(df: pl.DataFrame) -> pl.DataFrame:
    """Fill nullable composite lineage anchors from the qualified join columns.

    Silver schema materialization inserts missing nullable anchors as null.
    The sealed owner projection still binds the qualified seed and mapping
    values, so those anchors must be copied before the post-materialize hash
    check.
    """
    updates: list[pl.Expr] = []
    taxonomy = "chembl.target.taxonomy_id"
    if taxonomy in df.columns:
        source = pl.col(taxonomy)
        if "taxonomy_id" in df.columns:
            updates.append(
                pl.when(pl.col("taxonomy_id").is_null())
                .then(source)
                .otherwise(pl.col("taxonomy_id"))
                .alias("taxonomy_id")
            )
        else:
            updates.append(source.alias("taxonomy_id"))
    accession: pl.Expr | None = None
    for name in (
        "uniprot.idmapping.uniprot_accession",
        "uniprot.protein.accession",
    ):
        if name not in df.columns:
            continue
        column = pl.col(name)
        accession = column if accession is None else pl.coalesce(accession, column)
    if accession is not None:
        if "uniprot_accession" in df.columns:
            updates.append(
                pl.when(pl.col("uniprot_accession").is_null())
                .then(accession)
                .otherwise(pl.col("uniprot_accession"))
                .alias("uniprot_accession")
            )
        else:
            updates.append(accession.alias("uniprot_accession"))
    if not updates:
        return df
    return df.with_columns(updates)
