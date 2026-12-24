"""Build the isolated V40 cascade from explicitly pinned candidate inputs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_ACCOUNTING_STEP,
    CASCADE_CATALOG_SHA256,
    CASCADE_EVIDENCE_FIELD,
    CASCADE_RULE,
    CASCADE_SOURCE,
    STEP8_RULE,
    STEP8_SOURCE,
    STEP8_UNCHARACTERIZED,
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
    protein_class_projection,
    qualified_hold,
    record_hold,
)
from .snapshot_models import LoadedIupharProfile

_SINGLE_PROTEIN = "SINGLE PROTEIN"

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
    def _terminal(
        prior: dict[str, object],
        reason: str,
        *,
        row: Mapping[str, object] | None = None,
        scope: Mapping[str, str] | None = None,
    ) -> dict[str, str | None]:
        """ADR-068 1.3.0 step 8: Variant B for a missing parent, else a named skip."""
        if (
            reason == "UNKNOWN_PARENT"
            and row is not None
            and scope is not None
            and qualified_hold(prior) is None
        ):
            return CandidateCascade._variant_b(row, prior, scope)
        evidence = {
            **prior,
            "candidate_step8": {"reason": reason, "decision": "preserve_nullable"},
        }
        return {"target_subclass_evidence": serialize_json_canonical(evidence)}

    @staticmethod
    def _variant_b(
        row: Mapping[str, object],
        prior: dict[str, object],
        scope: Mapping[str, str],
    ) -> dict[str, str | None]:
        """Assign the accounting fallback without changing iuphar_* or decision_status."""
        evidence = {
            **prior,
            **scope,
            "source": STEP8_SOURCE,
            "scope": "target",
            "entity": _SINGLE_PROTEIN,
            "rule_version": STEP8_RULE,
            "reason": "candidate_step_8",
            "admission": "qualification_only",
            "provider_target_id": row.get("iuphar_target_id"),
            "profile_sha256": row.get("target_class_profile_sha256"),
            "candidate_step8": {
                "reason": "UNKNOWN_PARENT",
                "decision": "variant_b_fallback",
                "step": CASCADE_ACCOUNTING_STEP,
            },
            "prior_subclass_evidence": prior,
        }
        return {
            "effective_class": "Other Protein Target",
            "effective_subclasses": serialize_json_canonical([STEP8_UNCHARACTERIZED]),
            "target_working_subclass": STEP8_UNCHARACTERIZED,
            "target_subgroup": None,
            "target_subclass_status": "fallback",
            "target_subclass_evidence": serialize_json_canonical(evidence),
        }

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
        """Project an admitted cascade hit or the ADR-068 step 8 terminal."""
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
                if row.get("target_type") != _SINGLE_PROTEIN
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
            classed = protein_class_projection(
                self.protein_classes,
                row,
                scope,
                composite=composite,
                blocked=blocked,
                independent=independent,
            )
            if isinstance(classed, str):
                return self._terminal(prior, classed)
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
            return self._terminal(prior, reason, row=row, scope=scope)
        evidence = {
            **prior,
            **scope,
            "source": CASCADE_SOURCE,
            "scope": "target",
            "entity": _SINGLE_PROTEIN,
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
