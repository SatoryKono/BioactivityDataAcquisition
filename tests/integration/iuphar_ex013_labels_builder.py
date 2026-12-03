"""Build an unapproved, raw-source-only EX-013 candidate identity corpus."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "configs/reference/iuphar/extended-v1"
SOURCE = (
    "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
)
SHA = "9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb"
TARGET_ID = "Target id"
SPECIES = {
    "human": ("9606", "HGNC", "Human"),
    "rat": ("10116", "RGD", "Rat"),
    "mouse": ("10090", "MGI", "Mouse"),
}


def _read_records(raw):
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("unexpected raw source bytes")
    lines = raw.splitlines(keepends=True)
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""))
    version = next(reader)
    header = next(reader)
    if version != ["# GtoPdb Version: 2026.3.1 - published: 2026-10-12"]:
        raise ValueError("unexpected version")
    records = []
    previous = reader.line_num
    for ordinal, values in enumerate(reader, 1):
        start, end = previous + 1, reader.line_num
        previous = end
        if len(values) != len(header):
            raise ValueError("invalid CSV row")
        row = dict(zip(header, values, strict=True))
        records.append(
            (
                ordinal,
                start,
                end,
                hashlib.sha256(b"".join(lines[start - 1 : end])).hexdigest(),
                row,
            )
        )
    return records


def _identity_index(records):
    # An identifier must resolve to one target throughout the entire raw file,
    # including components of composite fields and rows excluded from selection.
    indexes = defaultdict(set)
    for _, _, _, _, row in records:
        for species, (_, gene, prefix) in SPECIES.items():
            for method, field in [
                ("gene_id", gene + " id"),
                ("gene_symbol", gene + " symbol"),
                ("ensembl_gene", prefix + " Ensembl Gene"),
                ("entrez_gene", prefix + " Entrez Gene"),
                ("uniprot_xref", prefix + " SwissProt"),
            ]:
                if row[TARGET_ID]:
                    for value in row[field].split("|"):
                        if value:
                            indexes[(species, method, value)].add(row[TARGET_ID])
    return indexes


def _candidate_labels(records, indexes):
    output, used = [], set()
    for ordinal, start, end, record_sha, row in records:
        if (
            not all(
                row[k]
                for k in (
                    "Type",
                    "Family id",
                    "Family name",
                    TARGET_ID,
                    "Target name",
                )
            )
            or row["Subunit id"]
            or row["Subunit name"]
        ):
            continue
        for species, (taxon, gene, prefix) in SPECIES.items():
            for method, field in [
                ("gene_id", gene + " id"),
                ("gene_symbol", gene + " symbol"),
                ("ensembl_gene", prefix + " Ensembl Gene"),
                ("entrez_gene", prefix + " Entrez Gene"),
                ("uniprot_xref", prefix + " SwissProt"),
            ]:
                value = row[field]
                key = (species, method, value)
                # Exclude multi-value entries and shared identifiers, rather than
                # guessing equivalence or target identity.
                if not value or "|" in value or len(indexes[key]) != 1 or key in used:
                    continue
                used.add(key)
                output.append(
                    {
                        "method_candidate": method,
                        "species": species,
                        "taxon_id": taxon,
                        "input_field": field,
                        "input_value": value,
                        "target_id": row[TARGET_ID],
                        "target_name": row["Target name"],
                        "source_type": row["Type"],
                        "family_id": row["Family id"],
                        "family_name": row["Family name"],
                        "record": ordinal,
                        "line_start": start,
                        "line_end": end,
                        "record_sha256": record_sha,
                    }
                )
    return output


def build(raw):
    records = _read_records(raw)
    output = _candidate_labels(records, _identity_index(records))
    return {
        "artifact": "ex013_source_backed_candidate_labels",
        "status": "DRAFT_UNREVIEWED",
        "source_commit": "5369041d0fbff8e29e68e5f9d7f98ccfcd70a205",
        "source_path": SOURCE,
        "source_sha256": SHA,
        "selection": (
            "all unique unambiguous identifiers per species and method in source record order; "
            "rows with no subunit fields; see tests/integration/iuphar_ex013_labels_builder.py"
        ),
        "limitations": (
            "Candidate target identity and raw family/type only; not adjudicated, approved, "
            "independent biological evidence, method qualification, negative coverage, or acceptance. "
            "Methods are candidate channels, not admitted policy scopes. Same target may recur across "
            "methods/species and records; never count rows as independent support. Missing subunit fields "
            "do not prove single-protein identity. Raw Type is not a classifier type/index. Family is not "
            "adjudicated. Selection is not representative and excludes ambiguous/multivalue identifiers. "
            "No no-hit or rejection oracle is implied."
        ),
        "labels": output,
    }


def build_hgnc_cohort(raw):
    """Select source-bound candidates, without asserting labels or acceptance."""
    package = build(raw)
    seed = "b0ff83a023a2a6b70c2af40851fbc5fb5898de6162967db71f8347175edf975d"
    population = [
        row
        for row in package["labels"]
        if row["species"] == "human" and row["method_candidate"] == "gene_id"
    ]
    if (
        len(population) < 400
        or len({row["target_id"] for row in population}) != len(population)
        or len({row["input_value"] for row in population}) != len(population)
    ):
        raise ValueError("unexpected human HGNC candidate population")

    def rank(row):
        key = f"{seed}|{row['target_id']}|{row['input_value']}".encode()
        return hashlib.sha256(key).digest(), row["target_id"], row["input_value"]

    return {
        "artifact": "ex005_human_hgnc_candidate_cohort",
        "status": "SELECTED_NOT_ADJUDICATED",
        "source_path": package["source_path"],
        "source_sha256": package["source_sha256"],
        "source_commit": package["source_commit"],
        "population_count": len(population),
        "sample_size": 400,
        "selection_seed_hex": seed,
        "selection_rule": (
            "From the source-only human HGNC id candidate population, sort by "
            "SHA-256 of UTF-8 '<seed>|<target_id>|<input_value>' and take the "
            "first 400; ties sort by target_id then input_value."
        ),
        "limitations": [
            "These are proposed inputs and source associations, not reviewed labels, "
            "classifier results, negative controls, a qualified method, or acceptance.",
            "The population excludes ambiguous or multi-valued identifiers and source "
            "rows with subunit fields; absence of subunit fields does not establish "
            "a single-protein target.",
            "Distinct identifiers and targets alone do not establish independent "
            "biological evidence or representativeness of any wider population.",
            "Candidate channel gene_id uses the raw HGNC id field; mapping it to "
            "a classifier method and an approved scope remains to be verified.",
            "Independent source-backed adjudication, negative controls, measured "
            "outcomes and the policy's statistical requirements remain necessary.",
        ],
        "candidates": sorted(population, key=rank)[:400],
    }


def build_hgnc_source_comparison(raw, cohort_raw, uniprot_raw):
    """Compare pinned source fields, without deriving a qualification label."""
    uniprot_sha = "38f1bfb4483afff4a4378bfe74afbb8ebcdf0de9d9185464020d2fa97ddb081b"
    if hashlib.sha256(uniprot_raw).hexdigest() != uniprot_sha:
        raise ValueError("unexpected UniProt response bytes")
    cohort = json.loads(cohort_raw)
    if cohort != build_hgnc_cohort(raw):
        raise ValueError("candidate cohort differs from source reconstruction")
    reader = csv.DictReader(io.StringIO(uniprot_raw.decode("utf-8")), delimiter="\t")
    if reader.fieldnames != [
        "Entry",
        "Gene Names (primary)",
        "Organism (ID)",
        "HGNC",
        "GuidetoPHARMACOLOGY",
    ]:
        raise ValueError("unexpected UniProt response fields")
    proteins = {}
    for row in reader:
        if (
            not row["Entry"]
            or row["Entry"] in proteins
            or row["Organism (ID)"] != "9606"
        ):
            raise ValueError("invalid or duplicate UniProt human accession")
        proteins[row["Entry"]] = row
    source_records = {ordinal: row for ordinal, _, _, _, row in _read_records(raw)}
    cases = []
    for candidate in cohort["candidates"]:
        row = source_records[candidate["record"]]
        accessions = [value for value in row["Human SwissProt"].split("|") if value]
        protein = proteins.get(accessions[0]) if len(accessions) == 1 else None
        if len(accessions) != 1:
            result = "no_single_gtopdb_accession"
        elif protein is None:
            result = "accession_not_in_reviewed_human_response"
        elif f"HGNC:{candidate['input_value']}" not in protein["HGNC"].split(";"):
            result = "hgnc_not_corroborated"
        elif candidate["target_id"] in protein["GuidetoPHARMACOLOGY"].split(";"):
            result = "hgnc_accession_and_gtopdb_xref"
        else:
            result = "hgnc_and_accession_only"
        cases.append(
            {
                "target_id": candidate["target_id"],
                "hgnc_id": candidate["input_value"],
                "source_record": candidate["record"],
                "record_sha256": candidate["record_sha256"],
                "accessions": accessions,
                "uniprot_record": protein,
                "comparison": result,
            }
        )
    return {
        "artifact": "ex005_human_hgnc_source_comparison",
        "status": "SOURCE_COMPARISON_NOT_QUALIFICATION",
        "cohort_sha256": hashlib.sha256(cohort_raw).hexdigest(),
        "gtopdb_source_sha256": SHA,
        "uniprot_response": {
            "path": "self-review-evidence/uniprot-human-hgnc-gtopdb.tsv.gz",
            "sha256_decompressed": uniprot_sha,
            "url": "https://rest.uniprot.org/uniprotkb/stream",
            "query": "(organism_id:9606) AND (reviewed:true)",
            "fields": "accession,gene_primary,organism_id,xref_hgnc,xref_guidetopharmacology",
            "release": "2026_04",
            "release_date": "2026-11-04",
            "response_date": "2026-12-03T14:37:51Z",
        },
        "limitations": [
            "These are exact comparisons of source fields, not reviewed labels or "
            "classifier outputs. Correlated cross-references are not independent support.",
            "An absent accession or cross-reference is not evidence of biological absence "
            "or a negative classification; no candidate is silently dropped.",
            "UniProt 2026_04 and GtoPdb 2026.3.1 are different releases. A matching "
            "protein does not establish whole-target identity or absence of components.",
            "No method, scope, error rate, acceptance or qualification receipt is asserted.",
        ],
        "cases": cases,
    }


def export_json(data, destination):
    """Publish a complete JSON export without overwriting an existing file."""
    tmp = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.link(tmp, destination)
    finally:
        if tmp.exists():
            tmp.unlink()


def export_csv(data, destination):
    """Export source candidates with provenance, without asserting review.

    Writes a complete temp file first, then publishes exclusively via ``os.link``
    so a failed or interrupted write never leaves a partial final path.
    """
    destination = Path(destination)
    rows = data["labels"]
    fields = ["source_path", "source_sha256", "source_commit", "status", *rows[0]]
    tmp = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {
                        "source_path": data["source_path"],
                        "source_sha256": data["source_sha256"],
                        "source_commit": data["source_commit"],
                        "status": data["status"],
                        **row,
                    }
                )
        os.link(tmp, destination)
    finally:
        if tmp.exists():
            tmp.unlink()


def verified_package(path, raw):
    """Require the supplied package to reconstruct from the pinned source."""
    package = json.loads(path.read_text(encoding="utf-8"))
    if json.dumps(package, sort_keys=True) != json.dumps(build(raw), sort_keys=True):
        raise ValueError("candidate package differs from pinned source reconstruction")
    return package


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-csv", type=Path)
    parser.add_argument("--candidate-labels", type=Path)
    parser.add_argument("--export-hgnc-cohort", type=Path)
    parser.add_argument("--export-hgnc-comparison", type=Path)
    args = parser.parse_args()
    raw = (ROOT / SOURCE).read_bytes()
    if args.export_hgnc_cohort is not None or args.export_hgnc_comparison is not None:
        if args.export_csv is not None or args.candidate_labels is not None:
            parser.error("--export-hgnc-cohort cannot be combined with export options")
        if (
            args.export_hgnc_cohort is not None
            and args.export_hgnc_comparison is not None
        ):
            parser.error("choose one HGNC export")
        if args.export_hgnc_cohort is not None:
            export_json(build_hgnc_cohort(raw), args.export_hgnc_cohort)
        else:
            cohort = (OUTPUT / "self-qualification-hgnc-cohort.json").read_bytes()
            uniprot = gzip.decompress(
                (
                    OUTPUT / "self-review-evidence/uniprot-human-hgnc-gtopdb.tsv.gz"
                ).read_bytes()
            )
            export_json(
                build_hgnc_source_comparison(raw, cohort, uniprot),
                args.export_hgnc_comparison,
            )
        raise SystemExit(0)
    if args.candidate_labels is not None:
        if args.export_csv is None:
            parser.error("--candidate-labels requires --export-csv")
        data = verified_package(args.candidate_labels, raw)
    else:
        data = build(raw)
    if args.export_csv is not None:
        export_csv(data, args.export_csv)
        raise SystemExit(0)
    rows = data.pop("labels")
    header = json.dumps(data, ensure_ascii=False, indent=2)
    encoded_rows = ",\n".join(
        "    " + json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        for row in rows
    )
    (OUTPUT / "ex013-labels-candidates.json").write_text(
        header[:-2] + ',\n  "labels": [\n' + encoded_rows + "\n  ]\n}\n",
        encoding="utf-8",
    )
    counts = {
        "note": "Counts are candidate rows, not independent support. Family counts group by raw id and name.",
        "total": len(rows),
        "distinct_target_ids": len({row["target_id"] for row in rows}),
    }
    for name, field in [
        ("by_method", "method_candidate"),
        ("by_species", "species"),
        ("by_raw_type", "source_type"),
    ]:
        counts[name] = dict(sorted(Counter(row[field] for row in rows).items()))
    families = Counter((row["family_id"], row["family_name"]) for row in rows)
    counts["by_family"] = [
        {"family_id": family_id, "family_name": name, "count": count}
        for (family_id, name), count in sorted(families.items())
    ]
    (OUTPUT / "ex013-labels-counts.json").write_text(
        json.dumps(counts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
