"""Candidate selection and per-input approval for the Gold family policy."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

from .gold_cohort_rules import match_rules
from .primary_component import PrimaryComponentFeatures
from .proteasome_candidates import proteasome_candidate
from .stage0.io import canonical_json_bytes, sha256_bytes


@dataclass(frozen=True, slots=True, order=True)
class GoldFamilyApproval:
    target_id: str
    taxon: str
    accession: str
    component_id: str
    rule_id: str
    proposed_class: str
    input_sha256: str
    reference: str

    def __post_init__(self) -> None:
        if not self.reference.strip() or not re.fullmatch(
            r"[a-f0-9]{64}", self.input_sha256
        ):
            raise ValueError("Gold family approval requires a source and input SHA-256")


@dataclass(frozen=True, slots=True)
class GoldFamilyDecision:
    rule_id: str
    effective_class: str | None
    evidence: str
    conflict: bool


def _payload(
    target_id: str,
    pref_name: str,
    features: PrimaryComponentFeatures,
    ec_numbers: str | None,
) -> dict[str, object]:
    """Bind all selector inputs and their ChEMBL origin; exclude display ordering."""
    go = sorted({(t.go_id, t.aspect, t.term.casefold()) for t in features.go_terms})
    ec = sorted({s.strip() for s in (ec_numbers or "").split("|") if s.strip()})
    return {
        "contract": "gold-family-evidence-v1",
        "target_id": target_id,
        "target_type": "SINGLE PROTEIN",
        "pref_name": " ".join(pref_name.casefold().split()),
        "component_id": features.component_id,
        "accession": features.accession,
        "taxon": features.taxon,
        "taxon_source": features.taxon_source,
        "gene_symbol": features.gene_symbol,
        "go": go,
        "ec": ec,
    }


def gold_family_input_sha256(
    target_id: str,
    pref_name: str,
    features: PrimaryComponentFeatures,
    *,
    ec_numbers: str | None,
) -> str:
    """Compute the common approval/runtime digest of a primary-component input."""
    return sha256_bytes(
        canonical_json_bytes(_payload(target_id, pref_name, features, ec_numbers))
    )


def decide_gold_family(
    target_id: str,
    pref_name: str,
    features: PrimaryComponentFeatures,
    *,
    ec_numbers: str | None,
    approved: frozenset[GoldFamilyApproval],
) -> GoldFamilyDecision | None:
    """Only a qualified exact source identity and matching evidence may publish."""
    row = {
        "target_id": target_id,
        "target_type": "SINGLE PROTEIN",
        "pref_name": pref_name,
        "gene_symbols": [features.gene_symbol] if features.gene_symbol else [],
        "go_functions": [
            [x.go_id, x.term] for x in features.go_terms if x.aspect == "MF"
        ],
        "go_components": [x.term for x in features.go_terms if x.aspect == "CC"],
        "target_ec_numbers": ec_numbers,
    }
    candidates = match_rules(row)
    extension = proteasome_candidate(pref_name, features, ec_numbers=ec_numbers)
    if not candidates and extension is None:
        return None
    fingerprint = gold_family_input_sha256(
        target_id, pref_name, features, ec_numbers=ec_numbers
    )
    identity = (target_id, features.taxon, features.accession, features.component_id)
    bound = sorted(
        a
        for a in approved
        if a.input_sha256 == fingerprint
        and (a.target_id, a.taxon, a.accession, a.component_id) == identity
    )
    # Unapproved research candidates must not alter legacy evidence or conflicts.
    if extension and any(a.rule_id == extension["rule_id"] for a in bound):
        candidates.append(extension)
    if not candidates:
        return None
    proposals = {(item["rule_id"], item["proposed_class"]) for item in candidates}
    supported = [a for a in bound if (a.rule_id, a.proposed_class) in proposals]
    conflict = (
        len({label for _, label in proposals} | {a.proposed_class for a in bound}) > 1
    )
    if not supported and not conflict:
        return None
    evidence = json.dumps(
        {
            "input": _payload(target_id, pref_name, features, ec_numbers),
            "input_sha256": fingerprint,
            "candidates": candidates,
            "approvals": [asdict(a) for a in bound],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    if conflict:
        return GoldFamilyDecision("gold_family_class_conflict", None, evidence, True)
    for candidate in candidates:
        if any(a.rule_id == candidate["rule_id"] for a in supported):
            return GoldFamilyDecision(
                "gold_family:" + candidate["rule_id"],
                candidate["proposed_class"],
                evidence,
                False,
            )
    raise AssertionError("approved candidate disappeared")
