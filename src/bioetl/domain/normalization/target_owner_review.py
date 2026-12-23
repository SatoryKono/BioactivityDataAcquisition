"""Bound RF-003 decisions for the isolated Target candidate."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType

from bioetl.domain.normalization.target_candidate_correction import validate_binding
from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction import (
    CANDIDATE_RULES_VERSION,
    CandidateCorrection,
    WorkingSubclassSync,
    admitted_working_subclasses,
)
from bioetl.domain.normalization.target_owner_projection import (
    project_owner as project_owner,
)

type Row = Mapping[str, object]
_SYNC = "SYNC_WORKING_SUBCLASS"
# SHA-256 of the LF-encoded owner-decisions-v1.jsonl in candidate-v4.
OWNER_REVIEW_SHA256 = "f2ac082aecc470344e11dec4d7bc8966b8b998ef2fbadf73ad02a362f7aeb76e"  # pragma: allowlist secret


@dataclass(frozen=True, slots=True)
class OwnerReview:
    """A per-layer proposal. Only the policy-bound writer may activate it."""

    request: CandidateCorrection
    approved_label: str
    identity_status: str
    reason: str
    historical_reason: str
    activity: str | None

    @property
    def blocked_evidence(self) -> frozenset[str]:
        """Prevent fallback through the rejected source even under a new step."""
        if self.request.review_status == "APPLY":
            return frozenset()
        return frozenset((self.request.evidence_hash,))

    def allows_evidence(self, digest: str, *, independent: frozenset[str]) -> bool:
        """A different hash alone cannot establish independent support."""
        if not self.blocked_evidence:
            return True
        return digest in independent and digest not in self.blocked_evidence

    def existing_hold_audit(self) -> dict[str, object]:
        """Record the frozen refusal without authorizing the existing assignment."""
        if not self.blocked_evidence:
            raise ValueError("An admitted review cannot produce a frozen hold audit")
        return {
            "reason": self.reason,
            "decision_id": self.request.decision_id,
            "blocked_evidence": sorted(self.blocked_evidence),
            "review_status": self.request.review_status,
            "identity_status": self.identity_status,
            "registry_sha256": OWNER_REVIEW_SHA256,
            "disposition": "PRESERVE_EXISTING",
        }

    def check_original(self, original: Row) -> None:
        """Tie the review to the target-layer partner of a compact snapshot."""
        req = self.request
        validate_binding(req, original)
        before = {
            "effective_class": req.previous_class,
            "target_working_subclass": req.previous_working_subclass,
            "target_subclass_status": req.previous_status,
            "decision_status": req.previous_decision_status,
            "iuphar_class": req.iuphar_class,
        }
        labels = _labels(original)
        if not before.items() <= original.items() or sorted(labels) != sorted(
            req.previous_subclasses
        ):
            raise ValueError("Stale owner before-state")


def _labels(original: Row) -> list[str]:
    labels = json.loads(str(original["effective_subclasses"] or "[]"))
    if not isinstance(labels, list) or not all(isinstance(v, str) for v in labels):
        raise ValueError("Invalid baseline subclass array")
    return labels


def _review(line: bytes, policy: CandidatePolicy, layer: str) -> OwnerReview:
    data = json.loads(line)
    fields = data["request"]
    label = data["approved_label"]
    if (fields["previous_class"], label) not in policy.vocabulary:
        raise ValueError("Unrecognized owner membership")
    fields.update(
        snapshot_version=f"{BASELINES[layer]}:0",
        candidate_sha256=CANDIDATE_SHA256,
        baseline_sha256=policy.baseline_sha256,
        rules_version=CANDIDATE_RULES_VERSION,
        known_decision_ids=frozenset((data["historical_id"],)),
    )
    for key in ("approvals", "previous_subclasses", "proposed_subclasses"):
        fields[key] = frozenset(fields[key])
    req: CandidateCorrection
    if fields["operation"] == _SYNC:
        req = WorkingSubclassSync(
            **fields, approved_label=label, proposed_working_subclass=label
        )
    else:
        req = CandidateCorrection(**fields)
    return OwnerReview(
        req,
        label,
        data["identity_status"],
        data["reason"],
        data["historical_reason"],
        data["activity"],
    )


def owner_reviews(
    raw: bytes, policy: CandidatePolicy, *, layer: str
) -> Mapping[str, OwnerReview]:
    """Read a complete immutable release. Ignore no rows on identity conflicts."""
    raw = raw.replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != OWNER_REVIEW_SHA256:
        raise ValueError("Unrecognized owner release")
    result = {}
    for line in raw.splitlines():
        entry = _review(line, policy, layer)
        result[entry.request.target_id] = entry
    if len(result) != 979:
        raise ValueError("Incomplete owner release")
    return MappingProxyType(result)


def _selected(review: OwnerReview) -> WorkingSubclassSync | None:
    req = review.request
    if req.review_status in ("HOLD", "REJECT"):
        return None
    if review.identity_status != "MATCHED_RF112" or req.review_status != "APPLY":
        raise ValueError("Missing owner admission")
    if not isinstance(req, WorkingSubclassSync):
        raise ValueError("Owner replacement requires separate qualification")
    return req


@contextmanager
def admitted_owner_rows(
    raw: bytes,
    policy: CandidatePolicy,
    *,
    layer: str,
    originals: Mapping[str, Row],
    candidates: Mapping[str, Row],
) -> Iterator[Mapping[str, Row]]:
    """Yield admitted scalar changes only. No changes to the unqualified rows."""
    reviews = owner_reviews(raw, policy, layer=layer)
    selected = []
    for key, row in candidates.items():
        if row["target_id"] != key:
            raise ValueError("Inconsistent candidate key")
        if key in reviews:
            review = reviews[key]
            review.check_original(originals[key])
            req = _selected(review)
            if req is not None:
                selected.append((req, row))
    with admitted_working_subclasses(policy, selected, layer=layer) as changes:
        yield changes
