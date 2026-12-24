"""Build the isolated V40 cascade from explicitly pinned candidate inputs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.reference_ids import agreed_target_id
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_CATALOG_SHA256,
    CASCADE_EVIDENCE_FIELD,
    CASCADE_RULE,
    CASCADE_SOURCE,
    PROTEIN_CLASS_SHA256,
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
from iuphar_target_class.candidate_protein_class import (
    ProteinClassCatalog,
    ProteinClassHit,
)
from iuphar_target_class.cascade_catalog import Catalog, Hit
from iuphar_target_class.cascade_fallback import (
    Protein,
    Resolver,
    component_scope,
    evidence_digest,
)

from .snapshot_models import LoadedIupharProfile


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
            return self._preserve_existing_hold(row, review)
        if not isinstance(prior, dict):
            return {}
        blocked = self._blocked_for(prior, review)
        independent = self._independent_for(row, review, blocked)
        if blocked and review is not None:
            self._record_hold(prior, review, blocked)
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

    def _independent_for(
        self,
        row: Mapping[str, object],
        review: OwnerReview | None,
        blocked: frozenset[str] | None = None,
    ) -> frozenset[str]:
        """Admit only explicitly listed independent digests, never the blocked hash."""
        if blocked is not None:
            held = blocked
        elif review is not None:
            held = review.blocked_evidence
        else:
            held = frozenset()
        if review is None or not held:
            return frozenset()
        listed = self.independent_evidence.get(str(row.get("target_id")), frozenset())
        return frozenset(
            digest
            for digest in listed
            if digest not in held and review.allows_evidence(digest, independent=listed)
        )

    @staticmethod
    def _qualified_hold(prior: Mapping[str, object]) -> dict[str, object] | None:
        hold = prior.get("owner_review_hold")
        disposition = prior.get("owner_review_disposition")
        if isinstance(hold, dict) and "owner_review_disposition" in prior:
            return hold
        if isinstance(disposition, dict):
            return disposition
        return None

    def _blocked_for(
        self, prior: Mapping[str, object], review: OwnerReview | None
    ) -> frozenset[str]:
        sealed = self._qualified_hold(prior)
        if sealed is not None:
            raw = sealed.get("blocked_evidence")
            if isinstance(raw, list) and raw:
                return frozenset(str(item) for item in raw)
        return review.blocked_evidence if review is not None else frozenset()

    @staticmethod
    def _record_hold(
        prior: dict[str, object],
        review: OwnerReview,
        blocked: frozenset[str],
    ) -> None:
        if CandidateCascade._qualified_hold(prior) is not None:
            return
        prior["owner_review_hold"] = {
            "reason": review.reason,
            "decision_id": review.request.decision_id,
            "blocked_evidence": sorted(blocked),
        }

    @staticmethod
    def _preserve_existing_hold(
        row: Mapping[str, object],
        review: OwnerReview | None,
    ) -> dict[str, str | None]:
        """Record the refusal without replacing or authorizing the populated value."""
        raw = row.get("target_subclass_evidence")
        prior = json.loads(raw) if isinstance(raw, str) else None
        if isinstance(prior, dict) and CandidateCascade._qualified_hold(prior):
            return {}
        if review is None or not review.blocked_evidence:
            return {}
        if agreed_target_id(row) != review.request.target_id:
            raise ValueError("Conflicting owner hold target identity")
        if not isinstance(raw, str):
            raise ValueError("Missing original subclass evidence for owner hold")
        if not isinstance(prior, dict):
            raise ValueError("Invalid original subclass evidence for owner hold")
        prior["owner_review_hold"] = review.existing_hold_audit()
        return {"target_subclass_evidence": serialize_json_canonical(prior)}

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
        class_hit = (
            self.protein_classes.resolve(row, scope)
            if composite and self.protein_classes is not None
            else None
        )
        details: dict[str, object] = {}
        hit: Hit | None = None
        parent_projection: dict[str, str] = {}
        if class_hit is not None:
            classification = self._class_hit(row, class_hit)
            if classification is None:
                return self._terminal(prior, "PARENT_REVIEW_REQUIRED")
            hit, details, parent_projection = classification
            digest = evidence_digest({**row, **parent_projection}, hit)
            if blocked and digest not in independent:
                hit = None
                class_hit = None
                details = {}
                parent_projection = {}
        if class_hit is None:
            hit = self.resolver.resolve(
                row,
                composite=composite,
                protein=Protein.from_joined(row) if composite else None,
                blocked=blocked,
                independent=independent,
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

    @staticmethod
    def _class_hit(
        row: Mapping[str, object], class_hit: ProteinClassHit
    ) -> tuple[Hit, dict[str, object], dict[str, str]] | None:
        """Validate a source-bound class hit without replacing an incompatible parent."""
        hit = Hit(
            class_hit.label,
            0,
            f"ChEMBL_37:{class_hit.class_id}:{class_hit.level}:{class_hit.source_hash}",
        )
        details: dict[str, object] = {
            "protein_class_id": class_hit.class_id,
            "protein_class_level": class_hit.level,
            "protein_class_catalog_sha256": PROTEIN_CLASS_SHA256,
        }
        parent_projection: dict[str, str] = {}
        if row.get("effective_class") is None and row.get("iuphar_class") is None:
            parent_projection.update(
                effective_class=class_hit.parent,
                effective_source="local_rule",
                local_class=class_hit.parent,
                local_status="supported",
                local_rule_ids=serialize_json_canonical([CASCADE_RULE]),
                local_subclasses=serialize_json_canonical([hit.label]),
            )
        elif row.get("effective_class") != class_hit.parent:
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
