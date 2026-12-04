"""EX-005 source-fact regressions; these do not assert biological admission."""

import csv
import io

import pytest

from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
    parse_supplemental_csv,
)

pytestmark = pytest.mark.unit


def test_namespace_diagnostics_do_not_repair_or_discard_source_values():
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(TARGET_HEADER)
    row = [""] * len(TARGET_HEADER)
    row[TARGET_HEADER.index("entrez_gene")] = "ENSG00000146648|1956"
    row[TARGET_HEADER.index("swissprot")] = "EGFR_HUMAN|P00533"
    writer.writerow(row)

    parsed = parse_supplemental_csv(stream.getvalue().encode(), "_IUPHAR_target.csv")
    record = parsed.records[0]
    assert record.fields["entrez_gene"] == "ENSG00000146648|1956"
    assert record.fields["swissprot"] == "EGFR_HUMAN|P00533"
    assert record.tokens["entrez_gene"] == ("ENSG00000146648", "1956")
    assert record.tokens["swissprot"] == ("EGFR_HUMAN", "P00533")
    assert [(item.field, item.token, item.code) for item in record.diagnostics] == [
        ("entrez_gene", "ENSG00000146648", "invalid_entrez_gene"),
        ("swissprot", "EGFR_HUMAN", "uniprot_entry_name"),
    ]


def test_family_keys_and_type_pairs_remain_distinct_source_facts():
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FAMILY_HEADER)
    writer.writeheader()
    writer.writerows(
        [
            {
                "family_id": "0690-1",
                "family_name": "Kinases",
                "Type_name": "A",
                "type_index": "3-02",
            },
            {
                "family_id": "0690-2",
                "family_name": "Kinases",
                "Type_name": "B",
                "type_index": "3-02",
            },
        ]
    )

    parsed = parse_supplemental_csv(stream.getvalue().encode(), "_IUPHAR_family.csv")
    assert [
        (
            record.fields["family_id"],
            record.fields["family_name"],
            record.fields["Type_name"],
            record.fields["type_index"],
        )
        for record in parsed.records
    ] == [("0690-1", "Kinases", "A", "3-02"), ("0690-2", "Kinases", "B", "3-02")]
