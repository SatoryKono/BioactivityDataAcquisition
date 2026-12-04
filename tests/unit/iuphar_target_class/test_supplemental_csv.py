"""Supplemental source facts are preserved, not treated as approvals."""

from __future__ import annotations

import csv
import hashlib
import io

import pytest

from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
    parse_supplemental_csv,
)

pytestmark = pytest.mark.unit


def _csv(header, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue().encode()


def test_records_preserve_raw_multiline_and_diagnostics():
    row = [""] * len(TARGET_HEADER)
    row[TARGET_HEADER.index("entrez_gene")] = "ENSG0001|123"
    row[TARGET_HEADER.index("swissprot")] = "CALM_HUMAN|P12345"
    row[TARGET_HEADER.index("synonyms")] = "alpha |beta|alpha"
    row[TARGET_HEADER.index("target_name")] = "line 1\nline 2"
    raw = _csv(TARGET_HEADER, [row, row])
    parsed = parse_supplemental_csv(raw, "_IUPHAR_target.csv")
    assert parsed.sha256 == hashlib.sha256(raw).hexdigest()
    assert [r.record_number for r in parsed.records] == [1, 2]
    record = parsed.records[0]
    header_line, first_record, _second_record = raw.split(b"\r\n", 2)
    expected_raw = first_record + b"\r\n"
    assert header_line  # header present before records
    assert record.raw == expected_raw
    assert record.sha256 == hashlib.sha256(expected_raw).hexdigest()
    assert record.fields["target_name"] == "line 1\nline 2"
    assert record.tokens["synonyms"] == ("alpha ", "beta", "alpha")
    assert [(d.code, d.token) for d in record.diagnostics] == [
        ("invalid_entrez_gene", "ENSG0001"),
        ("uniprot_entry_name", "CALM_HUMAN"),
    ]


def test_family_lists_keep_order_empty_tokens_and_leading_zeroes():
    row = ["0001", "family", "", "0694", "", "1||2|1", "", "", ""]
    parsed = parse_supplemental_csv(_csv(FAMILY_HEADER, [row]), "_IUPHAR_family.csv")
    assert parsed.records[0].fields["family_id"] == "0001"
    assert parsed.records[0].tokens["target_id"] == ("1", "", "2", "1")


def test_escaped_delimiters_remain_within_raw_token():
    row = [""] * len(TARGET_HEADER)
    row[TARGET_HEADER.index("synonyms")] = r"alpha\|beta|gamma"
    parsed = parse_supplemental_csv(_csv(TARGET_HEADER, [row]), "_IUPHAR_target.csv")
    assert parsed.records[0].tokens["synonyms"] == (r"alpha\|beta", "gamma")


@pytest.mark.parametrize(
    "raw",
    [b"bad\n", b"\xff", b"\xef\xbb\xbf" + b",".join(x.encode() for x in FAMILY_HEADER)],
)
def test_invalid_header_or_utf8_rejected(raw):
    with pytest.raises((ValueError, UnicodeDecodeError)):
        parse_supplemental_csv(raw, "_IUPHAR_family.csv")


def test_bad_width_and_broken_quote_rejected():
    header = b",".join(x.encode() for x in FAMILY_HEADER) + b"\n"
    for row in (b"1,2\n", b'"unfinished'):
        with pytest.raises(ValueError):
            parse_supplemental_csv(header + row, "_IUPHAR_family.csv")
