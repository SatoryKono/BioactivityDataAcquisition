"""Replay subject-level review against a frozen Gold cohort and primary components."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .bioetl_input import project_target_fields
from .gold_cohort_rules import RuleMatch, match_rules
from .gold_cohort_source import TABLE_ID, VERSION, project_row
from .gold_family_policy import (
    GoldFamilyApproval,
    decide_gold_family,
    gold_family_input_sha256,
)
from .primary_component import (
    GoTerm,
    PrimaryComponentFeatures,
    project_primary_component,
)

# Public content digests bind the frozen blind review, provider metadata and cohort registry.
BLIND_SHA = "2b0b67f42b206aedafad5dce75da1a11cf660668a9334c674eff0ffe15d333b0"  # pragma: allowlist secret
PROVIDER_MANIFESTS = {
    "uniprot": "6d8a4a736f5113b7dd1f166a55aee3ee1b4e71cd66bf367435ada5886a349985",  # pragma: allowlist secret
    "chembl": "1fcfe5325d2251576118bc7601fca004a3c1f37f4ea718015dd80053addc4eb9",  # pragma: allowlist secret
}
CHANNEL_XREF_SHA = "b36df0e2903033d618f6ee50b887dc8733832bdf96d010797e9e11efe5e79476"  # pragma: allowlist secret
REGISTRY_SHA = "33d9543c7c9d27f7ac85e7b18e73131db90864a21ad792bb56930f851dc4a129"  # pragma: allowlist secret
DATA = Path(__file__).resolve().parents[2] / "data/iuphar_target_class"
Json = dict[str, Any]


def _encoded(x: object) -> bytes:
    return json.dumps(
        x, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _jsonl(rows: list[Json]) -> bytes:
    return b"".join(
        _encoded(row) + b"\n" for row in sorted(rows, key=lambda r: r["target_id"])
    )


def _sha(x: bytes) -> str:
    return hashlib.sha256(x).hexdigest()


def _read_rows(path: Path) -> list[Json]:
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def _unique(rows: list[Json]) -> dict[str, Json]:
    indexed = {r["target_id"]: r for r in rows}
    if len(indexed) != len(rows):
        raise ValueError("duplicate target_id")
    return indexed


def _member_matches(
    name: str, features: PrimaryComponentFeatures, specs: list[Json]
) -> bool:
    """Resolve family members through their primary symbol and same-complex CC."""
    for spec in specs:
        match = re.fullmatch(spec["name"], name, flags=re.IGNORECASE)
        if not match:
            continue
        symbol = (features.gene_symbol or "").upper()
        component = spec.get("component")
        same_complex = not component or any(
            t.aspect == "CC" and t.term == component for t in features.go_terms
        )
        if match.expand(spec["symbol"]).upper() == symbol and same_complex:
            return True
    return False


def _review_hold(
    case: Json, features: PrimaryComponentFeatures, roles: list[str]
) -> str | None:
    review = case["review"]
    if (features.taxon, features.accession, features.component_id) != (
        str(review["taxonomy_id"]),
        review["accession"],
        str(review["chembl_component_id"]),
    ) or case["target_id"] != review["target_id"]:
        return "independent_source_identity_mismatch"
    if review["gold_class"] == "insufficient_evidence":
        return "subunit_function_unresolved"
    if review["gold_class"] != case["proposed_class"]:
        return "independent_class_conflict"
    if (
        review["role"] not in roles
        or not review["evidence_summary"]
        or not review["source_url"]
    ):
        return "missing_qualified_function"
    if review["field"] == "GO" and not review["positive_go"]:
        return "missing_independent_go"
    return None


def _function_hold(
    case: Json, policy: Json, features: PrimaryComponentFeatures
) -> str | None:
    review, rule = case["review"], case["rule_id"]
    members = policy.get("members", {}).get(rule)
    if members and not _member_matches(case["pref_name"], features, members):
        return "name_gene_or_specific_complex_mismatch"
    required_go = policy.get("required_review_go", {}).get(rule, [])
    if required_go and not set(required_go).intersection(
        t["id"] for t in review["positive_go"]
    ):
        return "missing_qualified_review_go"
    ec_requirement = policy.get("required_review_ec", {}).get(rule)
    if ec_requirement and ec_requirement != review["reaction_ec"]:
        return "missing_intrinsic_reviewed_reaction"
    if case["proposed_class"] == "Other Protein Target" and case["intrinsic_reactions"]:
        return "uniprot_catalytic_activity_conflict"
    return None


def _sequence_hold(case: Json, policy: Json, accession: str) -> str | None:
    review = case["review"]
    if "unreviewed" not in review["entry_type"].casefold():
        return None
    binding = policy.get("sequences", {}).get(accession, {})
    if (
        not binding
        or binding["article"] not in review["additional_sources"]
        or binding["sequence"] not in case["experimental_identifiers"]
    ):
        return "experimental_sequence_not_bound"
    return None


def _decision(
    case: Json, policy: Json, *, class_evidence: GoldFamilyApproval | None = None
) -> Json:
    review = case["review"]
    rule, label = case["rule_id"], case["proposed_class"]
    reference = (review["additional_sources"] or [review["source_url"]])[0]
    result = {
        "target_id": case["target_id"],
        "taxon": str(review["taxonomy_id"]),
        "accession": review["accession"],
        "component_id": str(review["chembl_component_id"]),
        "rule_id": rule,
        "proposed_class": label,
        "reference": reference,
        "input_sha256": None,
        "status": "hold",
        "reason": "",
        "independent_class": review["gold_class"],
        "rationale": review["rationale"],
        "review_sha256": case["review_sha256"],
        "source_field": review["field"],
        "source_evidence": review["evidence_summary"],
        "review_role": review["role"],
        "chembl_reference": review["chembl_identity_url"],
        "uniprot_reference": review["source_url"],
        "research_evidence": case["research_evidence"],
        "primary_component_evidence": None,
    }
    data = case["features"]
    if data is None:
        return {**result, "reason": case["projection_reason"]}
    features = PrimaryComponentFeatures(
        **{**data, "go_terms": tuple(GoTerm(**t) for t in data["go_terms"])}
    )
    rid, name = case["target_id"], case["pref_name"]
    ec = project_target_fields(
        {"target_ec_numbers": case["source_ec_numbers"]}, features.taxon
    )["ec"]
    if case["target_ec_numbers"] != ec:
        raise ValueError("subject EC differs from the runtime field projection")
    fingerprint = gold_family_input_sha256(rid, name, features, ec_numbers=ec)
    result["input_sha256"] = fingerprint
    reason = _review_hold(case, features, policy["rules"][rule]) or _function_hold(
        case, policy, features
    )
    if reason:
        return {**result, "reason": reason}
    approval = GoldFamilyApproval(
        rid,
        features.taxon,
        features.accession,
        features.component_id,
        rule,
        label,
        fingerprint,
        reference,
    )
    # The scoped TRP review can support a functional class across sequence versions.
    class_only = (rule, label) == ("TRP", "Ion Channel") and approval == class_evidence
    if not class_only and (reason := _sequence_hold(case, policy, features.accession)):
        return {**result, "reason": reason}
    decision = decide_gold_family(
        rid, name, features, ec_numbers=ec, approved=frozenset({approval})
    )
    if decision is None or decision.conflict or decision.effective_class != label:
        return {**result, "reason": "strict_primary_rule_missing_or_conflicting"}
    evidence = json.loads(decision.evidence)
    hits = [c["evidence"] for c in evidence["candidates"] if c["rule_id"] == rule]
    return {
        **result,
        "status": "qualified",
        "reason": (
            "qualified_channel_domain_same_gene_and_taxon"
            if class_only
            else "matched_primary_component_and_independent_function"
        ),
        "primary_component_evidence": hits[0],
    }


def _report(policy: Json, cases: list[Json], controls: list[Json]) -> dict[str, bytes]:
    if len(_unique(cases)) != policy["count"]:
        raise ValueError("unexpected candidate count")
    decisions = [_decision(c, policy) for c in cases]
    for r in controls:
        if (
            r["control_kind"] == "counterexample"
            and r["checked_rule"] in r["matched_rules"]
        ):
            raise ValueError(f"negative control matched {r['target_id']}")
    result = {
        name: _jsonl(items)
        for name, items in [
            ("observations.jsonl", cases),
            ("controls.jsonl", controls),
            ("decisions.jsonl", decisions),
        ]
    }
    by_rule = {}
    for rule in policy["rules"]:
        by_rule[rule] = dict(
            Counter(r["status"] for r in decisions if r["rule_id"] == rule)
        )
    summary = {
        "issue": policy["issue"],
        "scope": "Gold active rows of chembl/target v21",
        "gold_delta_table_id": TABLE_ID,
        "gold_delta_version": VERSION,
        "source_blind_review_sha256": BLIND_SHA,
        "independent_review": "Automated blinded annotation; no independent human review recorded.",
        "source_releases": {
            "chembl": "ChEMBL_37",
            "uniprot": "2026_04",
            "go": "GO cross-references in the frozen provider snapshots; upstream GO release unspecified",
        },
        "attribution": {
            "ChEMBL / EMBL-EBI": "https://creativecommons.org/licenses/by-sa/3.0/",
            "The UniProt Consortium": "https://www.uniprot.org/help/license",
            "Gene Ontology Consortium": "https://geneontology.org/docs/go-citation-policy/",
        },
        "candidate_rows": len(cases),
        "decisions": dict(Counter(r["status"] for r in decisions)),
        "by_rule": by_rule,
        "control_note": (
            "Protected rows keep the previously published class. "
            "Local decisions are regression controls only."
        ),
        "controls_by_kind_and_source": dict(
            Counter(f"{r['control_kind']}/{r['effective_source']}" for r in controls)
        ),
        "sha256": {name: _sha(value) for name, value in result.items()},
        "policy_sha256": _sha(_encoded(policy)),
    }
    result["manifest.json"] = (
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    return result


def _snapshot_file(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve(strict=True)
    if (
        not candidate.is_relative_to(root)
        or candidate != root / relative
        or not candidate.is_file()
    ):
        raise ValueError("expected a regular file within the frozen source directory")
    return candidate


def _pinned_json(root: Path, relative: str, digest: str) -> Any:
    path = _snapshot_file(root, relative)
    data = path.read_bytes()
    if _sha(data) != digest:
        raise ValueError(f"unexpected source SHA-256: {path}")
    return json.loads(data)


def _check_chembl_targets(targets: list[Json], reviews: dict[str, Json]) -> None:
    for raw in targets:
        review = reviews[raw["target_chembl_id"]]
        components = raw["target_components"]
        if (
            raw["tax_id"] != review["taxonomy_id"]
            or len(components) != 1
            or components[0]["accession"] != review["accession"]
            or components[0]["component_id"] != review["chembl_component_id"]
        ):
            raise ValueError("independent ChEMBL primary identity mismatch")


def _add_proteins(providers: dict[str, Json], proteins: list[Json]) -> None:
    for protein in proteins:
        accession = protein["primaryAccession"]
        if accession in providers:
            raise ValueError(f"duplicate UniProt record: {accession}")
        providers[accession] = protein


def _review_sources(
    blind: Path,
) -> tuple[dict[str, Json], dict[str, Json], dict[str, list[str]]]:
    if not blind.resolve().is_relative_to(Path.cwd().resolve()):
        raise ValueError("blind review must be inside the working directory")
    # The operator selects the archive directory. Only pinned, archive-local files are read.
    root = blind.parent.resolve(strict=True)
    if blind.name != "blind-review.json":
        raise ValueError("expected a frozen archive named blind-review.json")
    reviews = _unique(_pinned_json(root, "blind-review.json", BLIND_SHA))
    providers: dict[str, Json] = {}
    for provider, digest in PROVIDER_MANIFESTS.items():
        prefix = f"raw/{provider}/"
        manifest = _pinned_json(root, prefix + "manifest.json", digest)
        for entry in manifest["files"]:
            batch = _pinned_json(root, prefix + entry["file"], entry["sha256"])
            if provider == "uniprot":
                _add_proteins(providers, batch["results"])
            else:
                _check_chembl_targets(batch["targets"], reviews)
    ids = _pinned_json(root, "raw/uniprot/channel-identifiers.json", CHANNEL_XREF_SHA)
    bindings = {
        p["primaryAccession"]: [x["id"] for x in p.get("uniProtKBCrossReferences", [])]
        for p in ids["results"]
    }
    return reviews, providers, bindings


def _observation(
    raw: Json, candidate: Json, review: Json, protein: Json, binding: list[str]
) -> Json:
    projection = project_primary_component(raw, taxon=str(raw["taxonomy_id"]))
    if (
        protein["primaryAccession"] != review["accession"]
        or protein["organism"]["taxonId"] != review["taxonomy_id"]
    ):
        raise ValueError("independent UniProt accession/taxon mismatch")
    reasons = [
        c["reaction"]["name"]
        for c in protein.get("comments", [])
        if c.get("commentType") == "CATALYTIC ACTIVITY" and c.get("reaction")
    ]
    fields = (
        "target_id",
        "taxonomy_id",
        "accession",
        "chembl_component_id",
        "gold_class",
        "role",
        "rationale",
        "field",
        "evidence_summary",
        "source_url",
        "additional_sources",
        "entry_type",
        "entry_version",
        "chembl_identity_url",
        "annotation_pubmed",
    )
    brief_review = {k: review[k] for k in fields}
    brief_review["reaction_ec"] = review["source_field"].get("ecNumber")
    brief_review["positive_go"] = [
        {k: item[k] for k in ("id", "value", "evidence_type")}
        for item in review["positive_go"]
    ]
    return {
        "target_id": raw["target_id"],
        "pref_name": raw["pref_name"],
        "target_ec_numbers": project_target_fields(raw, str(raw["taxonomy_id"]))["ec"],
        "source_ec_numbers": raw["target_ec_numbers"],
        "rule_id": candidate["rule_id"],
        "proposed_class": candidate["proposed_class"],
        "research_evidence": candidate["evidence"],
        "source_gene_symbols": project_row(raw)["gene_symbols"],
        "features": asdict(projection.features) if projection.features else None,
        "projection_reason": projection.reason,
        "source_component_sha256": _sha(_encoded(json.loads(raw["target_components"]))),
        "review": brief_review,
        "review_sha256": _sha(_encoded(review)),
        "intrinsic_reactions": reasons,
        "experimental_identifiers": sorted(binding),
    }


def _control(raw: Json, hits: list[RuleMatch], policy: Json) -> Json | None:
    rid = raw["target_id"]
    specific = policy["controls"].get(rid)
    relevant = [hit["rule_id"] for hit in hits if hit["rule_id"] in policy["rules"]]
    if not specific and not (raw["effective_class"] is not None and relevant):
        return None
    return {
        "target_id": rid,
        "pref_name": raw["pref_name"],
        "taxon": str(raw["taxonomy_id"]),
        "accession": project_row(raw)["accession"],
        "component_id": str(int(raw["primary_component_id"])),
        "checked_rule": specific[0] if specific else relevant[0],
        "matched_rules": relevant,
        "reason": specific[1]
        if specific
        else "Already classified in the Gold v21 baseline.",
        "control_kind": "counterexample" if specific else "existing_assignment",
        "effective_class": raw["effective_class"],
        "effective_source": raw["effective_source"],
        "iuphar_target_id": raw["iuphar_target_id"],
        "iuphar_match_status": raw["iuphar_match_status"],
        "reference": f"https://www.ebi.ac.uk/chembl/api/data/target/{rid}.json",
    }


def _candidate_observation(
    raw: Json,
    candidate: Json,
    reviews: dict[str, Json],
    proteins: dict[str, Json],
    bindings: dict[str, list[str]],
) -> Json:
    rid = raw["target_id"]
    if raw["effective_class"] is not None:
        raise ValueError(f"candidate already has a Gold class: {rid}")
    review = reviews[rid]
    accession = review["accession"]
    return _observation(
        raw, candidate, review, proteins[accession], bindings.get(accession, [])
    )


def _physical_control(raw: Json, policy: Json) -> Json | None:
    explicit = raw["target_id"] in policy["controls"]
    assigned = (
        raw["target_type"] == "SINGLE PROTEIN" and raw["effective_class"] is not None
    )
    if explicit or assigned:
        return _control(raw, match_rules(project_row(raw)), policy)
    return None


def _physical(
    policy: Json, delta: Path, blind: Path, cohort: Path
) -> tuple[list[Json], list[Json]]:
    import pyarrow.dataset as ds
    from deltalake import DeltaTable

    from .gold_cohort_source import from_delta

    from_delta(
        delta
    )  # Baseline table ID, version, populations, active profile and IDs.
    registry_path = cohort / "candidates.jsonl"
    if _sha(registry_path.read_bytes()) != REGISTRY_SHA:
        raise ValueError("cohort registry SHA-256 mismatch")
    registry = {
        rid: r
        for rid, r in _unique(_read_rows(registry_path)).items()
        if r["rule_id"] in policy["rules"]
    }
    reviews, proteins, bindings = _review_sources(blind)
    dataset = DeltaTable(str(delta), version=VERSION).to_pyarrow_dataset()
    cols = [
        "target_id",
        "pref_name",
        "taxonomy_id",
        "target_type",
        "target_components",
        "component_accessions",
        "primary_component_id",
        "cross_references",
        "target_xref_go_component",
        "target_ec_numbers",
        "effective_class",
        "effective_source",
        "iuphar_target_id",
        "iuphar_match_status",
    ]
    cases, controls = [], []
    for batch in dataset.scanner(
        columns=cols, filter=ds.field("_is_current"), batch_size=200
    ).to_batches():
        for raw in batch.to_pylist():
            rid = raw["target_id"]
            if rid in registry:
                cases.append(
                    _candidate_observation(
                        raw, registry[rid], reviews, proteins, bindings
                    )
                )
            control = _physical_control(raw, policy)
            if control:
                controls.append(control)
    if set(registry) != set(_unique(cases)) or not set(policy["controls"]).issubset(
        _unique(controls)
    ):
        raise ValueError("missing frozen candidate or control")
    return cases, controls


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue", required=True, type=int)
    parser.add_argument("--root", type=Path, default=DATA / "gold-qualification")
    parser.add_argument("--cohort", type=Path, default=DATA / "gold-cohort-v21")
    parser.add_argument("--delta", type=Path)
    parser.add_argument(
        "--blind-review",
        type=Path,
        help="Frozen blind-review.json and adjacent provider snapshots under the working directory.",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Generate artifacts from both original sources",
    )
    args = parser.parse_args(argv)
    folder = args.root / str(args.issue)
    policy = json.loads((folder / "policy.json").read_bytes())
    if (
        policy["issue"] != args.issue
        or bool(args.delta) != bool(args.blind_review)
        or (args.write and not args.delta)
    ):
        parser.error(
            "use matching issue and both original sources for physical verification/generation"
        )
    cases, controls = (
        _physical(policy, args.delta, args.blind_review, args.cohort)
        if args.delta
        else (
            _read_rows(folder / "observations.jsonl"),
            _read_rows(folder / "controls.jsonl"),
        )
    )
    files = _report(policy, cases, controls)
    for name, data in files.items():
        path = folder / name
        if args.write:
            path.write_bytes(data)
        elif path.read_bytes() != data:
            raise ValueError(f"qualification file mismatch: {path}")
    sys.stdout.write(
        f"{args.issue}: {len(cases)} candidates; {json.loads(files['manifest.json'])['decisions']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
