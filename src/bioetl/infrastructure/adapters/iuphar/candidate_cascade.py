"""Build the isolated V40 cascade from explicitly pinned candidate inputs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_CATALOG_SHA256,
    CASCADE_EVIDENCE_FIELD,
    CASCADE_RULE,
    CASCADE_SOURCE,
)
from bioetl.domain.normalization.target_owner_review import (
    OwnerReview,
    owner_reviews,
    project_owner,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.target_candidate_admission import (
    load_candidate_policy,
)
from iuphar_target_class.candidate_protein_class import ProteinClassCatalog
from iuphar_target_class.cascade_catalog import Catalog, Hit
from iuphar_target_class.cascade_fallback import (
    Protein,
    Resolver,
    cascade_steps,
    component_scope,
    evidence_digest,
)

from .candidate_owner_holds import (
    blocked_for,
    independent_for,
    preserve_existing_hold,
    project_class_hit,
    record_hold,
)
from .snapshot_models import LoadedIupharProfile

_PRE_PROTEIN_CLASS_STEPS = frozenset({1, 2})


@dataclass(frozen=True, slots=True)
class CandidateCascade:
    """Qualification-only candidate resolver with the frozen owner holds."""

    resolver: Resolver
    reviews: Mapping[str, OwnerReview]
    protein_classes: ProteinClassCatalog | None = None
    composite_reviews: Mapping[str, OwnerReview] | None = None
    # Current main admits no independent packet. #15158 may publish one later.
    independent_evidence: Mapping[str, frozenset[str]] = MappingProxyType({})
    owner_raw: bytes = b""

    @staticmethod
    def _terminal(prior: dict[str, object], reason: str) -> dict[str, str | None]:
        """ADR-068 terminal audit leaves the unknown value nullable."""
        evidence = {
            **prior,
            "candidate_step8": {"reason": reason, "decision": "preserve_nullable"},
        }
        return {"target_subclass_evidence": serialize_json_canonical(evidence)}

    def _review_for(
        self, row: Mapping[str, object], *, composite: bool
    ) -> OwnerReview | None:
        reviews = (
            self.reviews
            if not composite or self.composite_reviews is None
            else self.composite_reviews
        )
        return reviews.get(str(row.get("target_id")))

    def project_owner(
        self, row: Mapping[str, object], *, composite: bool
    ) -> dict[str, str | None] | None:
        """Apply an externally admitted operation before independent fallbacks."""
        review = self._review_for(row, composite=composite)
        return project_owner(review, row, self.resolver.policy, composite=composite)

    def project(
        self, row: Mapping[str, object], *, composite: bool
    ) -> dict[str, str | None]:
        """Project an admitted cascade hit or an explicit nullable terminal reason."""
        review = self._review_for(row, composite=composite)
        raw = row.get("target_subclass_evidence")
        prior = json.loads(raw) if isinstance(raw, str) else None
        if isinstance(prior, dict) and "owner_admission" in prior:
            return {}
        if row.get("target_working_subclass") is not None:
            return preserve_existing_hold(row, review)
        if not isinstance(prior, dict):
            return {}
        blocked = blocked_for(prior, review)
        independent = independent_for(row, review, blocked, self.independent_evidence)
        if blocked and review is not None:
            record_hold(prior, review, blocked)
            # Frozen parent mode cannot prove independence from a held decision.
            if not independent:
                return self._terminal(prior, "OWNER_REVIEW_HOLD")
        scope = component_scope(row)
        if scope is None:
            return self._terminal(
                prior,
                "OUT_OF_SCOPE"
                if row.get("target_type") != "SINGLE PROTEIN"
                else "INCOMPLETE_IDENTITY_KEY",
            )
        if row.get("target_subclass_status") != "unassigned":
            return self._terminal(prior, "SUBCLASS_REVIEW_REQUIRED")
        projected = self._project_subclass(
            row,
            prior,
            scope,
            composite=composite,
            blocked=blocked,
            independent=independent,
        )
        if blocked and "target_working_subclass" not in projected:
            return self._terminal(prior, "OWNER_REVIEW_HOLD")
        return projected

    def _project_subclass(
        self,
        row: Mapping[str, object],
        prior: dict[str, object],
        scope: Mapping[str, str],
        *,
        composite: bool,
        blocked: frozenset[str] = frozenset(),
        independent: frozenset[str] = frozenset(),
    ) -> dict[str, str | None]:
        """Select and serialize a hit only after owner and identity guards pass."""
        protein = Protein.from_joined(row) if composite else None
        hit: Hit | None = self.resolver.resolve(
            row,
            composite=composite,
            protein=protein,
            blocked=blocked,
            independent=independent,
            steps=_PRE_PROTEIN_CLASS_STEPS,
            allow_mode=False,
        )
        details: dict[str, object] = {}
        parent_projection: dict[str, str] = {}
        if hit is None:
            classed = self._protein_class_hit(
                row, prior, scope, composite, blocked, independent
            )
            if isinstance(classed, dict):
                return classed
            if classed is not None:
                hit, details, parent_projection = classed
        if hit is None:
            late = (
                frozenset(cascade_steps(composite=composite)) - _PRE_PROTEIN_CLASS_STEPS
            )
            hit = self.resolver.resolve(
                row,
                composite=composite,
                protein=protein,
                blocked=blocked,
                independent=independent,
                steps=late,
                allow_mode=True,
            )
        if hit is None:
            reason = (
                "UNKNOWN_PARENT"
                if row.get("effective_class") is None
                else "NO_ADMITTED_SUBCLASS_EVIDENCE"
            )
            return self._terminal(prior, reason)
        evidence = {
            **prior,
            **scope,
            "source": CASCADE_SOURCE,
            "scope": "target",
            "entity": "SINGLE PROTEIN",
            "rule_version": CASCADE_RULE,
            "reason": f"candidate_step_{hit.step}",
            "admission": "qualification_only",
            CASCADE_EVIDENCE_FIELD: {
                **details,
                "step": hit.step,
                "basis": hit.basis,
                "catalog_sha256": CASCADE_CATALOG_SHA256,
                "evidence_hash": evidence_digest({**row, **parent_projection}, hit),
            },
            "prior_subclass_evidence": prior,
        }
        return {
            **parent_projection,
            "effective_subclasses": serialize_json_canonical([hit.label]),
            "target_working_subclass": hit.label,
            "target_subgroup": None,
            "target_subclass_status": "fallback" if hit.step == 7 else "local",
            "target_subclass_evidence": serialize_json_canonical(evidence),
        }

    def _protein_class_hit(
        self,
        row: Mapping[str, object],
        prior: dict[str, object],
        scope: Mapping[str, str],
        composite: bool,
        blocked: frozenset[str],
        independent: frozenset[str],
    ) -> tuple[Hit, dict[str, object], dict[str, str]] | dict[str, str | None] | None:
        """Return a class hit, a terminal parent hold, or None to continue."""
        if not composite or self.protein_classes is None:
            return None
        class_hit = self.protein_classes.resolve(row, scope)
        if class_hit is None:
            return None
        classification = project_class_hit(row, class_hit)
        if classification is None:
            return self._terminal(prior, "PARENT_REVIEW_REQUIRED")
        hit, details, parent_projection = classification
        digest = evidence_digest({**row, **parent_projection}, hit)
        if blocked and digest not in independent:
            return None
        return hit, details, parent_projection


def load_candidate_cascade(
    root: Path, profile: LoadedIupharProfile
) -> CandidateCascade:
    """Load the hash-pinned candidate catalog, owner holds and ChEMBL lineage."""
    policy = load_candidate_policy(root, profile)
    candidate = root / "candidate-v4"
    catalog = Catalog.load((candidate / "cascade-v1.jsonl").read_bytes(), policy)
    owner_raw = (candidate / "owner-decisions-v1.jsonl").read_bytes()
    reviews = owner_reviews(owner_raw, policy, layer="target_silver")
    joined_reviews = owner_reviews(
        owner_raw, policy, layer="composite_silver_classification_projection"
    )
    protein_classes = ProteinClassCatalog.load(
        (candidate / "chembl-protein-class-v1.json").read_bytes()
    )
    return CandidateCascade(
        Resolver(catalog, policy),
        reviews,
        protein_classes,
        joined_reviews,
        owner_raw=owner_raw,
    )


def load_for_contract(
    table_contract: str, profile: LoadedIupharProfile
) -> CandidateCascade | None:
    """Load pinned V4 references through the active runtime configuration root."""
    if table_contract != "4.0.0":
        return None
    return load_candidate_cascade(resolve_configs_root() / "reference/iuphar", profile)
