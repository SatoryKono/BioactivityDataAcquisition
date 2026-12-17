"""Offline V37 subclass review. Never resolves a parent or admits an enrichment."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .enzyme_subclasses import enzyme_working_subclass
from .gold_family_policy import gold_family_input_sha256
from .other_protein_review import REVIEWED_PROTEINS
from .primary_component import primary_component_form, project_primary_component

# Digest of the operational V37 reference, not the two offline parent experiments.
V37_PROFILE_SHA256 = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"  # pragma: allowlist secret
_REVIEWS = "70e50ef77313216dc2debb6b80894457fd9d385889b177a745d29584c76aba28"  # pragma: allowlist secret
_OTHER = "Other Protein Target"
_CODE = re.compile(r"[1-7](?:\.\d+){3}", re.ASCII)
# ExplorEnz history supersedes the older Swiss-Prot / ENZYME nomenclature.
_TRANSFERRED = frozenset(f"3.6.4.{serial}" for serial in (10, 12, 13))
type Row = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ReactionEvidence:
    """Observations for one protein, never a union across related components."""

    accession: str
    taxon: str
    reviewed: bool
    reactions: frozenset[str]
    active: frozenset[str]
    linked: frozenset[str]
    experimental: frozenset[str]
    role_hold: bool


def _object(value: object) -> Row:
    if not isinstance(value, str):
        return {}
    try:
        data = json.loads(value)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _scope(row: Row, evidence: Row, taxon: str, accession: str) -> bool:
    features = project_primary_component(
        row, taxon=taxon, include_annotations=False
    ).features
    return (
        features is not None
        and features.accession == accession == evidence.get("accession")
        and features.component_id == evidence.get("component_id")
        and isinstance(row.get("target_id"), str)
        and bool(row.get("target_id"))
        and row.get("target_id") == evidence.get("target_id")
        and taxon == evidence.get("taxon")
        and evidence.get("entity") == "SINGLE PROTEIN"
        and row.get("target_class_profile_sha256") == V37_PROFILE_SHA256
        and row.get("species_group_flag") is False
        and row.get("effective_subclass_projection_version") == "1.1.0"
    )


def _redundant_partial(code: str, complete: frozenset[str]) -> bool:
    """Only a trailing unknown suffix may duplicate a complete code."""
    parts = code.split(".")
    if len(parts) != 4 or "-" not in parts:
        return False
    i = parts.index("-")
    return (
        i > 0
        and parts[i:] == ["-"] * (4 - i)
        and any(c.split(".")[:i] == parts[:i] for c in complete)
    )


def review_ec(row: Row, observed: ReactionEvidence) -> str:
    """Reconcile one existing EC label without clearing requires_review."""
    evidence = _object(row.get("ec_evidence"))
    if not observed.reviewed or not _scope(
        row, evidence, observed.taxon, observed.accession
    ):
        return "identity_or_record_hold"
    if (
        evidence.get("status") != "single_group"
        or not evidence.get("component_form")
        or evidence["component_form"] != primary_component_form(row)
        or evidence.get("target_ec_numbers_raw") != row.get("target_ec_numbers")
    ):
        return "classification_disagreement"
    codes = evidence.get("component_codes")
    if (
        not isinstance(codes, list)
        or not codes
        or not all(isinstance(c, str) for c in codes)
    ):
        return "missing_component_ec"
    return _review_reactions(row, observed, evidence, frozenset(codes))


def _review_reactions(
    row: Row, observed: ReactionEvidence, evidence: Row, reported: frozenset[str]
) -> str:
    """Compare component EC numbers to the exact protein's reaction evidence."""
    if _TRANSFERRED.intersection(reported | observed.reactions):
        return "transferred_ec"
    full = frozenset(c for c in reported if _CODE.fullmatch(c))
    if not full or not all(_redundant_partial(c, full) for c in reported - full):
        return "incomplete_ec"
    if full != observed.reactions or full != observed.linked:
        return "reaction_disagreement"
    if not full <= observed.active:
        return "inactive_ec"
    groups = sorted({int(c[0]) for c in full})
    if len(groups) != 1 or groups == [7] or evidence.get("reported_groups") != groups:
        return "classification_disagreement"
    label = enzyme_working_subclass("Enzyme", "single_group", groups, row)
    if not label or not _matches_ec(row, label, groups):
        return "classification_disagreement"
    if observed.role_hold:
        return "component_role_hold"
    if full != reported:
        return "redundant_partial_ec"
    if not full <= observed.experimental:
        return "curated_concordance"
    return "experimental_concordance"


def _matches_ec(row: Row, label: str, groups: list[int]) -> bool:
    return (
        row.get("effective_class") == row.get("local_class") == "Enzyme"
        and row.get("iuphar_match_status") == "source_unavailable"
        and row.get("local_status") == "supported"
        and row.get("target_subclass_status") == "local"
        and row.get("effective_source") == "ec_rule"
        and row.get("decision_status") == "requires_review"
        and row.get("conflict_codes") == '["source_unavailable"]'
        and row.get("ec_assignment_status") == "single_group"
        and row.get("ec_top_level_categories") == json.dumps(groups)
        and row.get("effective_subclasses") == json.dumps([label])
        and row.get("target_working_subclass") == label
    )


def _eligible(row: Row) -> bool:
    return (
        row.get("effective_class") == row.get("local_class") == _OTHER
        and row.get("effective_source") == "local_rule"
        and row.get("local_status") == "supported"
        and row.get("decision_status") == "resolved"
        and row.get("conflict_codes") == '["source_unavailable"]'
        and row.get("iuphar_match_status") == "source_unavailable"
        and row.get("iuphar_target_id") is None
        and row.get("iuphar_class") is None
        and row.get("effective_subclasses") == "[]"
        and all(
            row.get(f) == "[]"
            for f in (
                "iuphar_subclasses",
                "iuphar_family_paths",
                "iuphar_family_ids",
                "local_subclasses",
            )
        )
    )


def _bound_review(row: Row, review: Row) -> bool:
    taxon = str(review["taxon"])
    evidence = _object(row.get("target_subclass_evidence"))
    if not _scope(row, evidence, taxon, str(review["accession"])):
        return False
    features = project_primary_component(row, taxon=taxon).features
    if (
        features is None
        or features.component_id != review["component_id"]
        or row.get("pref_name") != review["name"]
    ):
        return False
    fingerprint = gold_family_input_sha256(
        str(row["target_id"]),
        str(row.get("pref_name")),
        features,
        ec_numbers=str(row.get("target_ec_numbers")),
    )
    return (
        fingerprint == review["input_sha256"]
        and primary_component_form(row) == review["form"]
        and evidence.get("profile_sha256") == V37_PROFILE_SHA256
        and evidence.get("provider_target_id") is None
        and evidence.get("scope") == "target"
    )


def _working_compatible(row: Row, review: Row) -> bool:
    previous = REVIEWED_PROTEINS.get(str(row["target_id"]))
    working = row.get("target_working_subclass")
    evidence = _object(row.get("target_subclass_evidence"))
    if previous is None:
        return (
            working is None
            and row.get("target_subclass_status") == "unassigned"
            and evidence.get("reason") == "source_unavailable"
        )
    return (
        previous.hold is None
        and working == previous.group == review["label"]
        and row.get("target_subclass_status") == "local"
        and evidence.get("reviewed_group") == working
        and evidence.get("reason") == "independent_exact_protein_review"
        and evidence.get("admission") == "candidate"
    )


class ProteinReviews:
    """Exact local evidence for an isolated proposed L2. No provider attribution."""

    def __init__(self, path: Path) -> None:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != _REVIEWS:
            raise ValueError("Unexpected V37 protein review digest")
        self._entries: dict[str, Row] = json.loads(raw)

    def propose(self, row: Row) -> tuple[str, ...]:
        """Return only additional proposed labels. An empty tuple means abstain."""
        entry = self._entries.get(str(row.get("target_id")))
        if entry is None or not _eligible(row):
            return ()
        if not _bound_review(row, entry) or not _working_compatible(row, entry):
            return ()
        return (str(entry["label"]),)
