"""Verify all #13802 frozen decisions and export the independently reconciled approvals."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from .bioetl_input import project_target_fields
from .gold_blind_evidence import (
    ARCHIVE_SHA256,
    BLIND_SHA256,
    INPUT_SHA256,
    Row,
    bound_file,
    check,
    digest,
    indexed,
    line_bytes,
    load_reviews,
)
from .gold_cohort_source import (
    CANDIDATE_SHA,
    CANDIDATES,
    PROJECTION_SHA,
    TABLE_ID,
    VERSION,
    verify_ids,
)
from .gold_family_policy import gold_family_input_sha256
from .gold_qualification_export import export_new
from .primary_component import GoTerm, PrimaryComponentFeatures
from .stage0.io import canonical_json_bytes

# Public SHA-256 values recorded in the four reviewed subject manifests and candidate registry.
SUBJECT_SHA256 = {
    13798: "c7f3e64b51de32151bbae0dc53fcb21fad32d2f3323b7caffcd3fd7eaf37c144",  # pragma: allowlist secret
    13799: "d8c9bc26e1cb1451e14f03794bdecc6213e8948e3cf663d33ef64c33e3821d04",  # pragma: allowlist secret
    13800: "fba59f09347967459fd4c6c736f91550a5215620951ee88601058ba88a79c010",  # pragma: allowlist secret
    13801: "1bf117afcdac1ac6539d7363710ccb3f3bf0358e6f9eb823de8fdff46b1e96ab",  # pragma: allowlist secret
}
CANDIDATE_FILE_SHA = "33d9543c7c9d27f7ac85e7b18e73131db90864a21ad792bb56930f851dc4a129"  # pragma: allowlist secret
MINIMUM = 308
DATA = Path(__file__).resolve().parents[2] / "data" / "iuphar_target_class"
APPROVAL_FIELDS = (
    "target_id",
    "taxon",
    "accession",
    "component_id",
    "rule_id",
    "proposed_class",
    "input_sha256",
    "reference",
)


def _rows(raw: bytes) -> list[Row]:
    return [json.loads(line) for line in raw.splitlines()]


def _subject(directory: Path, issue: int) -> tuple[dict[str, Row], dict[str, Row]]:
    manifest = json.loads(
        bound_file(directory / "manifest.json", SUBJECT_SHA256[issue])
    )
    check(
        manifest["issue"] == issue
        and manifest["gold_delta_table_id"] == TABLE_ID
        and manifest["gold_delta_version"] == VERSION
        and manifest["source_blind_review_sha256"] == BLIND_SHA256,
        f"#{issue}: wrong subject manifest",
    )
    policy = json.loads((directory / "policy.json").read_bytes())
    check(
        digest(line_bytes(policy)) == manifest["policy_sha256"],
        f"#{issue}: policy SHA-256 mismatch",
    )
    names = {"controls.jsonl", "observations.jsonl", "decisions.jsonl"}
    check(manifest["sha256"].keys() == names, f"#{issue}: missing subject artifacts")
    files = {
        name: bound_file(directory / name, manifest["sha256"][name]) for name in names
    }
    observations = indexed(_rows(files["observations.jsonl"]), f"#{issue} observations")
    decisions = indexed(_rows(files["decisions.jsonl"]), f"#{issue} decisions")
    check(
        observations.keys() == decisions.keys()
        and len(decisions) == manifest["candidate_rows"]
        and Counter(r["status"] for r in decisions.values()) == manifest["decisions"],
        f"#{issue}: inconsistent subject scope",
    )
    return decisions, observations


def _fingerprint(observation: Row, source: Row, review: Row) -> str | None:
    raw = observation["features"]
    tid = source["target_id"]
    if raw is None:
        check(
            bool(observation["projection_reason"]), f"{tid}: missing projection reason"
        )
        return None
    check(
        (raw["component_id"], raw["accession"], raw["taxon"])
        == (
            str(review["chembl_component_id"]),
            review["accession"],
            str(review["taxonomy_id"]),
        ),
        f"{tid}: projected primary identity",
    )
    features = PrimaryComponentFeatures(
        component_id=raw["component_id"],
        accession=raw["accession"],
        taxon=raw["taxon"],
        taxon_source=raw["taxon_source"],
        gene_symbol=raw["gene_symbol"],
        go_terms=tuple(GoTerm(**term) for term in raw["go_terms"]),
    )
    projected_ec = project_target_fields(source, str(review["taxonomy_id"]))["ec"]
    return gold_family_input_sha256(
        tid, source["pref_name"], features, ec_numbers=projected_ec
    )


def _adjudicate(
    issue: int, row: Row, observation: Row, candidate: Row, source: Row, review: Row
) -> Row:
    tid = row["target_id"]
    row_sha = digest(line_bytes(review))
    premises = {
        "rule_id": candidate["rule_id"],
        "proposed_class": candidate["proposed_class"],
        "research_evidence": candidate["evidence"],
        "review_sha256": row_sha,
        "target_id": tid,
    }
    check(
        all(
            observation[k] == value and row[k] == value for k, value in premises.items()
        )
        and observation["pref_name"] == source["pref_name"] == review["name"]
        and source["accession"] == review["accession"]
        and str(source["taxonomy_id"]) == str(review["taxonomy_id"])
        and source["target_type"] == "SINGLE PROTEIN",
        f"{tid}: changed candidate or identity",
    )
    expected = {
        "accession": review["accession"],
        "taxon": str(review["taxonomy_id"]),
        "component_id": str(review["chembl_component_id"]),
        "independent_class": review["gold_class"],
        "chembl_reference": review["chembl_identity_url"],
        "uniprot_reference": review["source_url"],
        "reference": (review["additional_sources"] or [review["source_url"]])[0],
        "review_role": review["role"],
        "source_field": review["field"],
        "source_evidence": review["evidence_summary"],
        "rationale": review["rationale"],
        "input_sha256": _fingerprint(observation, source, review),
    }
    check(
        all(row[k] == value for k, value in expected.items()),
        f"{tid}: independent annotation, reference or input fingerprint mismatch",
    )
    if row["independent_class"] == "insufficient_evidence":
        assessment = "insufficient_evidence"
    elif row["independent_class"] == row["proposed_class"]:
        assessment = "agree"
    else:
        assessment = "disagree"
    if row["status"] == "qualified":
        check(
            assessment == "agree"
            and bool(row["primary_component_evidence"])
            and bool(row["source_evidence"])
            and bool(row["input_sha256"])
            and bool(row["reason"]),
            f"{tid}: unsupported approval",
        )
    else:
        check(
            row["status"] == "hold" and bool(row["reason"]),
            f"{tid}: invalid adjudication",
        )
    return {
        **{k: row[k] for k in APPROVAL_FIELDS},
        **expected,
        "issue": issue,
        "status": row["status"],
        "reason": row["reason"],
        "review_sha256": row_sha,
        "blind_assessment": assessment,
        "component_evidence": row["primary_component_evidence"],
        "source_component_sha256": observation["source_component_sha256"],
        "uniprot_snapshot": review["snapshot"],
        "chembl_snapshot": review["chembl_snapshot"],
        "uniprot_entry_version": review["entry_version"],
    }


def reconcile_subjects(
    subjects: Mapping[int, Path], cohort: Path, blind: Path
) -> dict[str, bytes]:
    """Read pinned inputs once and derive release files in sorted target_id order."""
    check(
        subjects.keys() == SUBJECT_SHA256.keys(),
        "expected exactly four subject manifests",
    )
    reviews = load_reviews(blind)
    candidates = indexed(
        _rows(bound_file(cohort / "candidates.jsonl", CANDIDATE_FILE_SHA)), "candidates"
    )
    sources = indexed(
        _rows(bound_file(cohort / "source.jsonl", PROJECTION_SHA)), "Gold source"
    )
    verify_ids(candidates.values(), CANDIDATES, CANDIDATE_SHA)
    ledger: list[Row] = []
    for issue, directory in subjects.items():
        decisions, observations = _subject(directory, issue)
        ledger.extend(
            _adjudicate(
                issue, r, observations[t], candidates[t], sources[t], reviews[t]
            )
            for t, r in decisions.items()
        )
    verify_ids(ledger, CANDIDATES, CANDIDATE_SHA)
    ledger.sort(key=lambda r: r["target_id"])
    approved = [
        {field: r[field] for field in APPROVAL_FIELDS}
        for r in ledger
        if r["status"] == "qualified"
    ]
    check(
        len(approved) >= MINIMUM,
        f"approval gate: {len(approved)} qualified, {MINIMUM} required",
    )
    export = canonical_json_bytes({"schema_version": 1, "approved": approved})
    assessment = Counter(r["blind_assessment"] for r in ledger)
    report = {
        "schema_version": 1,
        "review_method": "Blinded AI-assisted annotation against primary records; no human review.",
        "blind_sha256": BLIND_SHA256,
        "blind_input_sha256": INPUT_SHA256,
        "provider_snapshots_sha256": ARCHIVE_SHA256,
        "candidate_file_sha256": CANDIDATE_FILE_SHA,
        "candidate_ids_sha256": CANDIDATE_SHA,
        "gold_projection_sha256": PROJECTION_SHA,
        "subject_manifests_sha256": {str(k): v for k, v in SUBJECT_SHA256.items()},
        "selected_target_count": len(ledger),
        "assessment": dict(assessment),
        "agreements_before_qualification": assessment["agree"],
        "agreement_fraction_all_candidates": assessment["agree"] / len(ledger),
        "held_by_reason": dict(
            Counter(r["reason"] for r in ledger if r["status"] == "hold")
        ),
        "per_subject": {
            str(issue): dict(
                Counter(r["status"] for r in ledger if r["issue"] == issue)
            )
            for issue in SUBJECT_SHA256
        },
        "qualified": len(approved),
        "held": len(ledger) - len(approved),
        "minimum_needed": MINIMUM,
        "still_needed": max(0, MINIMUM - len(approved)),
        "approvals_sha256": digest(export),
    }
    return {
        "adjudication.jsonl": b"".join(line_bytes(row) + b"\n" for row in ledger),
        "qualification.json": canonical_json_bytes(report),
        "approvals.json": export,
    }


def reconcile(root: Path, cohort: Path, blind: Path) -> dict[str, bytes]:
    return reconcile_subjects({i: root / str(i) for i in SUBJECT_SHA256}, cohort, blind)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    root = DATA / "gold-qualification"
    parser.add_argument("--subjects", type=Path, default=root)
    parser.add_argument("--cohort", type=Path, default=DATA / "gold-cohort-v21")
    parser.add_argument("--review", type=Path, default=root / "independent")
    parser.add_argument(
        "--export",
        type=Path,
        help="New result directory inside the working directory, under an existing parent.",
    )
    args = parser.parse_args(argv)
    results = reconcile(
        args.subjects, args.cohort, args.review / "blind-review.json.gz"
    )
    if args.export:
        export_new(args.export, results)
    else:
        for name, payload in results.items():
            check(
                payload == (args.review / name).read_bytes(),
                f"independent reconciliation mismatch: {name}",
            )
    sys.stdout.write(results["qualification.json"].decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
