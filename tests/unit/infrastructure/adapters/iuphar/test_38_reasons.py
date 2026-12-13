"""Phase 0 read-only harness: subclass membership reasons on Target contract 4.0.0.

Does not write working subclasses or raise biological_accuracy_accepted.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar.subclass_projection import (
    subclass_projection,
)
from iuphar_target_class.bioetl_input import (
    input_contract_for_policy,
    project_target_fields,
)
from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS, TYPE_SUBCLASS_PAIRS
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation, RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, RowResult, classify_batch

pytestmark = pytest.mark.unit

_PROFILE = Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json")
_PROFILE_SHA256 = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
_RUN_ID = "phase0-38-reasons"
_STARTED = "2026-12-13T00:00:00+00:00"
_TABLE_CONTRACT = "4.0.0"

_MEMBERSHIP_REASONS = frozenset(
    {
        "outside_single_protein",
        "invalid_input",
        "conflicting_provider_evidence",
        "no_bound_target",
        "no_bound_provider_annotation",
        "provider_families_disagree",
        "no_confirmed_provider_type",
        "provider_release_unavailable",
        "provider_type_and_family_disagree",
    }
)

_ION_CHANNEL_FAMILY_IDS = frozenset(
    str(family_id)
    for family_id, source_type, _parents in FAMILY_ROWS
    if source_type in {"lgic", "vgic", "other_ic"}
)

_REASON_COLUMNS = (
    "target_id",
    "match_status",
    "iuphar_class",
    "direct.paths",
    "family_id",
    "taxon",
    "evidence.reason",
    "working_status",
)


def _ion_channel_parent_types() -> frozenset[str]:
    return frozenset(
        source_type
        for source_type, label in TYPE_SUBCLASS_PAIRS
        if label
        in {
            "Ligand-gated ion channels",
            "Voltage-gated ion channels",
            "Other ion channels",
        }
    )


assert _ion_channel_parent_types() == frozenset({"lgic", "vgic", "other_ic"})
assert {"68", "83"}.issubset(_ION_CHANNEL_FAMILY_IDS)
assert not ({"59", "67"} & _ION_CHANNEL_FAMILY_IDS)


@pytest.fixture(scope="module")
def gold_profile():
    return load_profile(_PROFILE, _PROFILE_SHA256, require_acceptance=True)


def _adapter(profile, *, table_contract: str = _TABLE_CONTRACT):
    return IupharTargetClassificationAdapter(profile, table_contract=table_contract)


def _annotation(
    target_id: str, type_raw: str, family_ids: tuple[str, ...], taxon: str = "9606"
) -> ProviderAnnotation:
    payload = json.dumps(
        {"id": target_id, "type": type_raw, "familyIds": list(family_ids)},
        sort_keys=True,
    )
    return ProviderAnnotation(
        target_id,
        type_raw,
        family_ids,
        sha256(payload.encode()).hexdigest(),
        taxon,
        payload,
    )


def _snapshot(**changes: object) -> IndexedSnapshot:
    defaults: dict[str, object] = {
        "snapshot_id": "phase0-synthetic",
        "mapping_version": "2026.3.1",
        "complete": True,
        "catalog": (),
        "annotations": {},
        "family_nodes": (),
        "type_to_class": {},
        "family_to_class": {},
        "type_to_subclass": {},
        "family_to_subclass": {},
    }
    defaults.update(changes)
    return IndexedSnapshot.build(**defaults)


def _with_snapshot(profile, snapshot: IndexedSnapshot, *, clear_release: bool = False):
    holder = replace(profile.snapshot, snapshot=snapshot)
    if clear_release:
        manifest = dict(holder.manifest)
        manifest["provider_release"] = None
        holder = replace(holder, manifest=manifest)
    return replace(profile, snapshot=holder)


def _business(
    target_id: str,
    *,
    accession: str = "P12345",
    target_type: str = "SINGLE PROTEIN",
    taxonomy_id: int | str = 9606,
    **extra: object,
) -> dict[str, object]:
    row: dict[str, object] = {
        "target_id": target_id,
        "target_type": target_type,
        "taxonomy_id": taxonomy_id,
        "component_accessions": json.dumps([accession]),
    }
    row.update(extra)
    return row


def _row_view(
    projection: Mapping[str, str | None], business: Mapping[str, object]
) -> dict[str, Any]:
    evidence = json.loads(projection["target_subclass_evidence"] or "{}")
    family_ids = projection.get("iuphar_family_ids")
    family_id = projection.get("iuphar_family_id")
    return {
        "target_id": business.get("target_id") or evidence.get("target_id"),
        "match_status": projection.get("iuphar_match_status"),
        "iuphar_class": projection.get("iuphar_class"),
        "direct.paths": projection.get("iuphar_family_paths"),
        "family_id": family_id if family_id not in {None, ""} else family_ids,
        "taxon": evidence.get("taxon"),
        "evidence.reason": evidence.get("reason"),
        "working_status": projection.get("target_subclass_status"),
        "working": projection.get("target_working_subclass"),
        "release": evidence.get("release"),
        "provider_target_id": evidence.get("provider_target_id"),
        "entity": evidence.get("entity"),
        "annotation_payload": evidence.get("provider_payload_sha256"),
    }


def _classify(
    adapter: IupharTargetClassificationAdapter,
    business: Mapping[str, object],
    row_id: str,
):
    result = adapter.classify_record(
        business,
        input_row_id=row_id,
        run_id=_RUN_ID,
        run_started_at=_STARTED,
    )
    return _row_view(result.projection, business)


def _print_reason_table(rows: list[dict[str, Any]]) -> None:
    header = " | ".join(_REASON_COLUMNS)
    print(header)
    print("-" * len(header))
    for row in rows:
        print(" | ".join(str(row.get(column)) for column in _REASON_COLUMNS))


def _invalid_input_row(gold_profile) -> dict[str, Any]:
    """Exercise invalid_input through pipeline classify_batch (adapter wraps the same port)."""
    snapshot = _snapshot()
    policy = gold_profile.matching_policy_version
    fields = project_target_fields(
        _business("CHEMBL_INVALID"),
        "9606",
        input_contract_version=input_contract_for_policy(policy),
        matching_policy_version=policy,
    )
    fields = {**fields, "identity_channels": "{not-json"}
    provenance = RunProvenance(
        snapshot.snapshot_id,
        gold_profile.normalization_version,
        gold_profile.rules_version,
        gold_profile.classification_schema_version,
        gold_profile.snapshot.retrieved_at,
        _STARTED,
        matching_policy_version=policy,
    )
    batch = classify_batch(
        (RawTargetRow("invalid-input-row", fields, "protein"),),
        snapshot=snapshot,
        provenance=provenance,
        run_id=_RUN_ID,
    )
    assert batch.rows[0].result.input_validation_status == "invalid_input"
    projected = subclass_projection(
        _business("CHEMBL_INVALID"),
        batch.rows[0],
        release="2026.3.1",
        snapshot_id=snapshot.snapshot_id,
        profile_sha256=gold_profile.profile_sha256,
        rejected=None,
        family_snapshot=snapshot,
    )
    # Merge with the empty classification projection fields used by the adapter path.
    empty = {
        "iuphar_match_status": batch.rows[0].result.match_status,
        "iuphar_class": batch.rows[0].result.iuphar_class,
        "iuphar_family_paths": "[]",
        "iuphar_family_ids": "[]",
        "iuphar_family_id": None,
        **projected,
    }
    return _row_view(empty, _business("CHEMBL_INVALID"))


def _membership_cases(gold_profile) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    # outside_single_protein
    adapter = _adapter(_with_snapshot(gold_profile, _snapshot()))
    rows.append(
        _classify(
            adapter,
            _business("CHEMBL_OOS", target_type="PROTEIN COMPLEX"),
            "outside-single-protein",
        )
    )

    # invalid_input (pipeline classify_batch — same membership helper as adapter)
    rows.append(_invalid_input_row(gold_profile))

    # conflicting_provider_evidence (ambiguous match)
    ambiguous = _snapshot(
        catalog=(
            CatalogTarget("1", ("PAMB01",), None, None, "9606", (), ()),
            CatalogTarget("2", ("PAMB01",), None, None, "9606", (), ()),
        ),
        annotations={
            "1": _annotation("1", "gpcr", ("4",)),
            "2": _annotation("2", "gpcr", ("4",)),
        },
        family_nodes=(FamilyNode("4", (), ""),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={"4": "Receptor"},
        type_to_subclass={"gpcr": "G protein-coupled receptors"},
        family_to_subclass={"4": "G protein-coupled receptors"},
    )
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, ambiguous)),
            _business("CHEMBL_AMBIG", accession="PAMB01"),
            "conflicting-provider-evidence",
        )
    )

    # match_status passthrough (not_found) and literal no_bound_target
    miss_business = _business("CHEMBL_MISS", accession="P99999")
    miss_adapter = _adapter(_with_snapshot(gold_profile, _snapshot()))
    miss_batch = miss_adapter.classify_batch(
        (TargetClassificationInput("no-bound-target", miss_business),),
        run_id=_RUN_ID,
        run_started_at=_STARTED,
    )
    rows.append(_row_view(miss_batch.results[0].projection, miss_business))
    # Literal no_bound_target: matched_target absent with empty match_status
    # (same _membership branch as classify_batch → subclass_projection).
    miss_pipeline = classify_batch(
        (
            RawTargetRow(
                "no-bound-target-literal",
                project_target_fields(
                    miss_business,
                    "9606",
                    input_contract_version=input_contract_for_policy(
                        gold_profile.matching_policy_version
                    ),
                    matching_policy_version=gold_profile.matching_policy_version,
                ),
                "protein",
            ),
        ),
        snapshot=_snapshot(),
        provenance=RunProvenance(
            "phase0-synthetic",
            gold_profile.normalization_version,
            gold_profile.rules_version,
            gold_profile.classification_schema_version,
            gold_profile.snapshot.retrieved_at,
            _STARTED,
            matching_policy_version=gold_profile.matching_policy_version,
        ),
        run_id=_RUN_ID,
    )
    empty_match = replace(
        miss_pipeline.rows[0],
        result=replace(miss_pipeline.rows[0].result, match_status=None),
    )
    assert isinstance(empty_match, RowResult)
    no_bound = subclass_projection(
        miss_business,
        empty_match,
        release="2026.3.1",
        snapshot_id="phase0-synthetic",
        profile_sha256=gold_profile.profile_sha256,
        rejected=None,
        family_snapshot=_snapshot(),
    )
    rows.append(
        _row_view(
            {
                "iuphar_match_status": empty_match.result.match_status,
                "iuphar_class": empty_match.result.iuphar_class,
                "iuphar_family_paths": "[]",
                "iuphar_family_ids": "[]",
                "iuphar_family_id": None,
                **no_bound,
            },
            miss_business,
        )
    )

    # no_bound_provider_annotation
    no_annotation = _snapshot(
        catalog=(CatalogTarget("88", ("P88888",), None, None, "9606", (), ()),),
        annotations={},
    )
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, no_annotation)),
            _business("CHEMBL_NOANN", accession="P88888"),
            "no-bound-provider-annotation",
        )
    )

    # provider_families_disagree
    family_disagree = _snapshot(
        catalog=(CatalogTarget("55", ("P55555",), None, None, "9606", (), ()),),
        annotations={"55": _annotation("55", "gpcr", ("4", "84"))},
        family_nodes=(FamilyNode("4", (), ""), FamilyNode("84", (), "")),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={"4": "Receptor", "84": "Receptor"},
        type_to_subclass={"gpcr": "G protein-coupled receptors"},
        family_to_subclass={
            "4": "G protein-coupled receptors",
            "84": "Nuclear hormone receptors",
        },
    )
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, family_disagree)),
            _business("CHEMBL_FAMDIS", accession="P55555"),
            "provider-families-disagree",
        )
    )

    # provider_type_and_family_disagree
    type_family = _snapshot(
        catalog=(CatalogTarget("1234", ("P12345",), None, None, "9606", (), ()),),
        annotations={"1234": _annotation("1234", "gpcr", ("84",))},
        family_nodes=(FamilyNode("84", (), ""),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={"84": "Receptor"},
        type_to_subclass={"gpcr": "G protein-coupled receptors"},
        family_to_subclass={"84": "Nuclear hormone receptors"},
    )
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, type_family)),
            _business("CHEMBL_TYPEFAM", accession="P12345"),
            "provider-type-and-family-disagree",
        )
    )

    # no_confirmed_provider_type + Receptor (synthetic; Phase 1 shape)
    no_confirmed = _snapshot(
        catalog=(CatalogTarget("77", ("P77777",), None, None, "9606", (), ()),),
        annotations={"77": _annotation("77", "receptor", ())},
        type_to_class={"receptor": "Receptor"},
    )
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, no_confirmed)),
            _business("CHEMBL_NOCONF", accession="P77777"),
            "no-confirmed-provider-type",
        )
    )

    # provider_release_unavailable
    official_gpcr = _snapshot(
        catalog=(CatalogTarget("10", ("P07550",), None, None, "9606", (), ()),),
        annotations={"10": _annotation("10", "gpcr", ("4",))},
        family_nodes=(FamilyNode("4", (), ""),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={"4": "Receptor"},
        type_to_subclass={"gpcr": "G protein-coupled receptors"},
        family_to_subclass={"4": "G protein-coupled receptors"},
    )
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, official_gpcr, clear_release=True)),
            _business("CHEMBL_REL", accession="P07550"),
            "provider-release-unavailable",
        )
    )

    # official GPCR control — must not crash; working remains the official label
    rows.append(
        _classify(
            _adapter(_with_snapshot(gold_profile, official_gpcr)),
            _business("CHEMBL210", accession="P07550"),
            "official-gpcr-control",
        )
    )
    return rows


def test_38_reasons_membership_table_via_adapter_contract_4_0_0(gold_profile, capsys):
    rows = _membership_cases(gold_profile)
    _print_reason_table(rows)
    captured = capsys.readouterr()
    assert "evidence.reason" in captured.out

    by_reason = {row["evidence.reason"]: row for row in rows}
    for reason in _MEMBERSHIP_REASONS:
        assert reason in by_reason, f"missing membership reason {reason}"

    # match_status passthrough is represented by not_found (and similar) when unmatched
    assert by_reason["not_found"]["match_status"] == "not_found"
    assert by_reason["not_found"]["working"] is None

    official = by_reason["direct_provider_type"]
    assert official["match_status"] == "matched"
    assert official["iuphar_class"] == "Receptor"
    assert official["working_status"] == "official"
    assert official["working"] == "G protein-coupled receptors"

    # Harness is read-only: None working is observed, not rewritten as a change.
    for row in rows:
        if row["working_status"] in {"unassigned", "out_of_scope", "conflicting"}:
            assert row["working"] is None

    no_confirmed = by_reason["no_confirmed_provider_type"]
    assert no_confirmed["iuphar_class"] == "Receptor"
    assert no_confirmed["working_status"] == "unassigned"
    assert no_confirmed["match_status"] == "matched"
    assert no_confirmed["taxon"] == "9606"


def _phase1_gate_rows(gold_profile) -> tuple[list[dict[str, Any]], Counter[str]]:
    adapter = _adapter(gold_profile)
    snapshot = gold_profile.snapshot.snapshot
    human_uniprot = {
        target.target_id: target.uniprot_ids[0]
        for target in snapshot.catalog
        if target.species == "9606" and target.uniprot_ids
    }
    family_to_subclass = snapshot.family_to_subclass
    inputs: list[TargetClassificationInput] = []
    for key, annotation in snapshot.species_annotations.items():
        if not isinstance(key, tuple) or key[1] != "9606":
            continue
        provider_id = key[0]
        accession = human_uniprot.get(provider_id)
        if accession is None:
            continue
        type_raw = (annotation.type_raw or "").strip().lower()
        family_labels = {
            family_to_subclass.get(family_id, "").strip()
            for family_id in annotation.family_ids
        }
        receptor_families = {
            label
            for label in family_labels
            if label
            in {
                "G protein-coupled receptors",
                "Catalytic receptors",
                "Nuclear hormone receptors",
            }
        }
        family_types = {
            source_type
            for family_id, source_type, _parents in FAMILY_ROWS
            if str(family_id) in set(map(str, annotation.family_ids))
        }
        if not (
            type_raw in {"gpcr", "nhr", "catalytic_receptor"}
            or receptor_families
            or family_types & {"gpcr", "nhr", "catalytic_receptor"}
        ):
            continue
        row_id = f"phase1-{provider_id}"
        inputs.append(
            TargetClassificationInput(
                row_id,
                _business(row_id, accession=accession),
            )
        )

    batch = adapter.classify_batch(
        tuple(inputs), run_id=_RUN_ID, run_started_at=_STARTED
    )
    reason_counts: Counter[str] = Counter()
    gated: list[dict[str, Any]] = []
    for result in batch.results:
        view = _row_view(result.projection, result.projection)
        view["target_id"] = result.input_row_id
        reason_counts[str(view["evidence.reason"])] += 1
        family_ids = {
            str(item)
            for item in json.loads(result.projection.get("iuphar_family_ids") or "[]")
        }
        evidence = json.loads(result.projection["target_subclass_evidence"] or "{}")
        if (
            view["evidence.reason"] == "no_confirmed_provider_type"
            and view["iuphar_class"] == "Receptor"
            and view["match_status"] == "matched"
            and view["taxon"] == "9606"
            and evidence.get("entity") == "SINGLE PROTEIN"
            and evidence.get("release") == "2026.3.1"
            and evidence.get("provider_target_id")
            and evidence.get("provider_payload_sha256")
            and not (family_ids & _ION_CHANNEL_FAMILY_IDS)
        ):
            gated.append({**view, "family_ids": sorted(family_ids)})
    return gated, reason_counts


def test_phase1_gate_excludes_all_ion_channel_family_ids(gold_profile, capsys):
    gated, reason_counts = _phase1_gate_rows(gold_profile)
    _print_reason_table(gated)
    print(
        json.dumps(
            {
                "phase1_reachable_rows": len(gated),
                "scanned_reason_counts": dict(reason_counts),
                "ion_channel_family_ids_excluded": sorted(
                    _ION_CHANNEL_FAMILY_IDS, key=int
                ),
                "verdict": "CONTINUE" if gated else "SKIP",
            },
            sort_keys=True,
        )
    )
    captured = capsys.readouterr()
    assert "phase1_reachable_rows" in captured.out
    # Live gold snapshot: GPCR/NHR/catalytic family confirmation already yields official.
    assert len(gated) == 0
    assert reason_counts.get("no_confirmed_provider_type", 0) == 0


def test_adapter_rejects_non_v40_contract_substitution(gold_profile):
    """Go-gate 1: harness stays on Target 4.0.0, not Composite Gold contracts."""
    with pytest.raises(
        ValueError, match="unknown or unsupported target table contract"
    ):
        _adapter(gold_profile, table_contract="2.0.0")
    adapter = _adapter(gold_profile, table_contract=_TABLE_CONTRACT)
    assert adapter is not None
