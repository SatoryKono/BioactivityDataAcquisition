"""Replay the frozen three-cohort review against an active V37 projection."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterable
from pathlib import Path

from .gold_cohort_source import verify_ids
from .primary_component import project_primary_component
from .subclass_review import (
    V37_PROFILE_SHA256,
    ProteinReviews,
    ReactionEvidence,
    Row,
    review_ec,
)

# Independent of row order. These SHA-256 values identify inputs, not approvals.
_IDS = "1da67e5c60c5cf39da90f993bf20543bd52376043df1003df8dd3d8ada666170"  # pragma: allowlist secret
_EC = "76c1d3360387a39ab3fbe80fafe0d4593fba38b258a1b5a7c894b03568326753"  # pragma: allowlist secret
_PROTEIN = "70ce824c40a621107d83a4da98280eaba38ef2db3457635ecbe06a2d0f623f4a"  # pragma: allowlist secret


def _evidence(path: Path, expected: str) -> dict[str, dict[str, str]]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Unexpected evidence digest for {path.name}")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    result = {r["target_id"]: r for r in rows}
    if len(rows) != len(result):
        raise ValueError(f"Duplicate review in {path.name}")
    return result


def _check_enzyme(row: Row, record: dict[str, str]) -> None:
    def codes(key: str) -> frozenset[str]:
        return frozenset(record[key].split("|")) if record[key] else frozenset()

    observed = ReactionEvidence(
        accession=record["accession"],
        taxon=record["taxon"],
        reviewed=record["reviewed"] == "1",
        reactions=codes("reaction_ec"),
        linked=codes("linked_ec"),
        active=codes("active_ec"),
        experimental=codes("experimental_ec"),
        role_hold=bool(record["cautions"]),
    )
    evidence = json.loads(str(row.get("ec_evidence")))
    if (
        not isinstance(evidence, dict)
        or evidence.get("component_id") != record["component_id"]
        or not isinstance(evidence.get("component_codes"), list)
        or not all(isinstance(code, str) for code in evidence["component_codes"])
        or set(evidence["component_codes"]) != codes("component_ec")
        or row.get("effective_subclasses") != json.dumps([record["label"]])
        or review_ec(row, observed) != record["disposition"]
    ):
        raise ValueError(f"EC evidence changed for {record['target_id']}")


class SubclassReview:
    """A frozen, replayable offline assessment. No production writes or admission."""

    def __init__(self, directory: Path) -> None:
        self._proteins = ProteinReviews(directory / "proteins.json")
        self._ec = _evidence(directory / "enzymes.csv", _EC)
        self._other = _evidence(directory / "other-proteins.csv", _PROTEIN)

    def assess(self, row: Row) -> Row:
        """Return the baseline and proposal for a single observed target."""
        key = str(row["target_id"])
        if (
            row.get("target_class_profile_sha256") != V37_PROFILE_SHA256
            or row.get("effective_subclass_projection_version") != "1.1.0"
            or row.get("_is_current", True) is not True
        ):
            raise ValueError(f"Unexpected V37 baseline for {key}")
        review = self._ec.get(key) or self._other.get(key)
        if review:
            _check_identity(row, review)
        if key in self._ec:
            _check_enzyme(row, self._ec[key])
        proposed = self._proteins.propose(row)
        baseline = row["effective_subclasses"]
        if key in self._other and (
            row.get("effective_class") != "Other Protein Target"
            or baseline != "[]"
            or self._other[key]["proposed_label"] != next(iter(proposed), "")
        ):
            raise ValueError(f"Protein evidence changed for {key}")
        return {
            "target_id": key,
            "baseline_effective_subclasses": baseline,
            "proposed_effective_subclasses": json.dumps(proposed)
            if proposed
            else baseline,
            "review": review["disposition"] if review else "outside_review",
        }


def _check_identity(row: Row, record: dict[str, str]) -> None:
    taxon = record["taxon"]
    identity = project_primary_component(row, taxon=taxon, include_annotations=False)
    if (
        identity.reason == "target_taxon_not_specific"
        and record["disposition"] == "identity_or_record_hold"
    ):
        identity = project_primary_component(row, taxon=taxon)
    if (
        identity.features is None
        or identity.features.component_id != record["component_id"]
        or identity.features.accession != record["accession"]
    ):
        raise ValueError(f"Review identity changed for {record['target_id']}")


def replay_subclass_review(rows: Iterable[Row], directory: Path) -> list[Row]:
    """Verify the entire pinned population and produce one review row per target."""
    source = list(rows)
    verify_ids(source, 9142, _IDS)
    review = SubclassReview(directory)
    return [
        review.assess(row) for row in sorted(source, key=lambda r: str(r["target_id"]))
    ]
