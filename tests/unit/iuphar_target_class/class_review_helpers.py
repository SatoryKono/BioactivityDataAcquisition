"""Replay the same offline v3 target inputs with a caller-selected rule version."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile, load_profile
from bioetl.infrastructure.adapters.iuphar.adapter_inputs import adapt_inputs
from bioetl.infrastructure.adapters.iuphar.ec_projection import prepare_ec_input
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline import RowResult, classify_batch


@cache
def load_review_profile() -> LoadedIupharProfile:
    return load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
        require_acceptance=True,
    )


def classify_rows(
    profile: LoadedIupharProfile, rows: Iterable[Mapping[str, object]], rules: str
) -> tuple[RowResult, ...]:
    inputs = tuple(
        TargetClassificationInput(
            str(data["target_id"]), prepare_ec_input(data, joined=False)
        )
        for data in rows
    )
    eligible, rejected = adapt_inputs(inputs, profile, include_detail=True)
    assert not rejected, tuple(rejected)
    snapshot = profile.snapshot.snapshot
    return classify_batch(
        tuple(eligible),
        snapshot=snapshot,
        provenance=RunProvenance(
            snapshot.snapshot_id,
            profile.normalization_version,
            rules,
            profile.classification_schema_version,
            profile.snapshot.retrieved_at,
            "2026-12-14T06:24:39+00:00",
            matching_policy_version=profile.matching_policy_version,
        ),
        run_id="class-review",
    ).rows
