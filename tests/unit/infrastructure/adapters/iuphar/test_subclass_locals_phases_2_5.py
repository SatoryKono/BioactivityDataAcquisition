"""Phases 2–5 working-subclass locals (plan v2.1 §§3–6). Phase 1 GPCR local is SKIP."""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest
from bioetl.domain.normalization.target_subclass_decision import (
    NUCLEAR_RECEPTOR_MEMBERSHIP,
    projects_effective_subclass,
)
from bioetl.domain.normalization.target_subclass_reviews import TRANSPORTER_REVIEWS
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation
from iuphar_target_class.other_protein_review import REVIEWED_PROTEINS
from iuphar_target_class.pipeline import IndexedSnapshot

pytestmark = pytest.mark.unit

_PROFILE = Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json")
_PROFILE_SHA = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
_STARTED = "2026-12-13T00:00:00+00:00"
_LOCAL_RULE = "target-subclass-1.1.0"


def _adapter(snapshot: IndexedSnapshot) -> IupharTargetClassificationAdapter:
    profile = load_profile(_PROFILE, _PROFILE_SHA, require_acceptance=True)
    return IupharTargetClassificationAdapter(
        replace(profile, snapshot=replace(profile.snapshot, snapshot=snapshot)),
        table_contract="3.4.0",
    )


def _annotation(
    provider_id: str, type_token: str, family_ids: tuple[str, ...], taxon: str = "9606"
) -> ProviderAnnotation:
    payload = json.dumps(
        {"id": provider_id, "type": type_token, "familyIds": list(family_ids)}
    )
    return ProviderAnnotation(
        provider_id,
        type_token,
        family_ids,
        sha256(payload.encode()).hexdigest(),
        taxon,
        payload,
    )


def _classify(
    adapter: IupharTargetClassificationAdapter,
    *,
    target_id: str,
    accession: str,
    taxon: int = 9606,
    entity: str = "SINGLE PROTEIN",
) -> dict[str, object]:
    return adapter.classify_record(
        {
            "target_id": target_id,
            "target_type": entity,
            "taxonomy_id": taxon,
            "component_accessions": json.dumps([accession]),
        },
        input_row_id=target_id,
        run_id="phases-2-5",
        run_started_at=_STARTED,
    ).projection


def test_phase2_unassigned_ion_channel_family_consensus_is_local() -> None:
    """Custom parent type → Ion Channel without official subclass; FAMILY_ROWS votes lgic."""
    snap = IndexedSnapshot.build(
        snapshot_id="phase2-channel-local",
        mapping_version="2026.3.1",
        complete=True,
        catalog=(CatalogTarget("77001", ("P12345",), None, None, "9606", (), ()),),
        annotations={
            "77001": _annotation("77001", "ion_parent", ("75",)),
        },
        family_nodes=(
            FamilyNode("697", (), ""),
            FamilyNode("75", ("697",), ""),
        ),
        type_to_class={"ion_parent": "Ion Channel"},
        family_to_class={"75": "Ion Channel"},
        # Intentionally omit family/type subclass maps so membership stays unassigned.
    )
    result = _classify(
        adapter=_adapter(snap), target_id="CHEMBL77001", accession="P12345"
    )
    evidence = json.loads(str(result["target_subclass_evidence"]))
    assert result["iuphar_class"] == "Ion Channel"
    assert result["target_working_subclass"] == "Ligand-gated ion channels"
    assert result["target_subclass_status"] == "local"
    assert evidence["rule_version"] == _LOCAL_RULE
    assert evidence["reason"] == "family_consensus_ion_channel"
    assert evidence["source"] == "BioETL"
    assert evidence["provider_source"] == "GtoPdb"
    # Official subclasses stay empty when membership did not confirm a provider type.
    assert not json.loads(str(result["iuphar_subclasses"] or "[]"))
    assert "Auxiliary" not in str(result["target_working_subclass"])


def test_phase2_channel_local_requires_taxon_9606() -> None:
    snap = IndexedSnapshot.build(
        snapshot_id="phase2-channel-taxon",
        mapping_version="2026.3.1",
        complete=True,
        catalog=(CatalogTarget("77002", ("P12346",), None, None, "10090", (), ()),),
        annotations={
            "77002": _annotation("77002", "ion_parent", ("75",), taxon="10090"),
        },
        family_nodes=(
            FamilyNode("697", (), ""),
            FamilyNode("75", ("697",), ""),
        ),
        type_to_class={"ion_parent": "Ion Channel"},
        family_to_class={"75": "Ion Channel"},
    )
    result = _classify(
        adapter=_adapter(snap),
        target_id="CHEMBL77002",
        accession="P12346",
        taxon=10090,
    )
    assert result["target_working_subclass"] is None
    assert result["target_subclass_status"] == "unassigned"


@pytest.mark.parametrize(
    ("family_id", "parents", "expected"),
    [
        ("75", ("697",), "Ligand-gated ion channels"),
        ("82", ("696",), "Voltage-gated ion channels"),
        ("119", ("861",), "Other ion channels"),
    ],
)
def test_phase2_channel_labels_are_full_official_strings(
    family_id: str, parents: tuple[str, ...], expected: str
) -> None:
    root = parents[0]
    snap = IndexedSnapshot.build(
        snapshot_id=f"phase2-channel-{family_id}",
        mapping_version="2026.3.1",
        complete=True,
        catalog=(CatalogTarget("77010", ("P99999",), None, None, "9606", (), ()),),
        annotations={
            "77010": _annotation("77010", "ion_parent", (family_id,)),
        },
        family_nodes=(
            FamilyNode(root, (), ""),
            FamilyNode(family_id, parents, ""),
        ),
        type_to_class={"ion_parent": "Ion Channel"},
        family_to_class={family_id: "Ion Channel"},
    )
    result = _classify(
        adapter=_adapter(snap), target_id="CHEMBL77010", accession="P99999"
    )
    assert result["target_working_subclass"] == expected
    assert result["target_subclass_status"] == "local"


def test_phase3_unassigned_transporter_local_with_slc18_subgroup() -> None:
    snap = IndexedSnapshot.build(
        snapshot_id="phase3-transport-local",
        mapping_version="2026.3.1",
        complete=True,
        catalog=(CatalogTarget("88001", ("Q05940",), None, None, "9606", (), ()),),
        annotations={
            "88001": _annotation("88001", "transporter_parent", ("193",)),
        },
        family_nodes=(
            FamilyNode("691", (), ""),
            FamilyNode("863", ("691",), ""),
            FamilyNode("193", ("863",), ""),
        ),
        type_to_class={"transporter_parent": "Transporter"},
        family_to_class={"193": "Transporter"},
    )
    result = _classify(
        adapter=_adapter(snap), target_id="CHEMBL88001", accession="Q05940"
    )
    evidence = json.loads(str(result["target_subclass_evidence"]))
    assert result["iuphar_class"] == "Transporter"
    assert result["target_working_subclass"] == "SLC"
    assert result["target_subgroup"] == "SLC18"
    assert result["target_subclass_status"] == "local"
    assert evidence["rule_version"] == _LOCAL_RULE
    assert evidence["reason"] == "reviewed_transporter_branch"
    assert evidence["taxon"] == "9606"


def test_phase3_unassigned_transporter_local_requires_taxon_9606() -> None:
    snap = IndexedSnapshot.build(
        snapshot_id="phase3-transport-taxon",
        mapping_version="2026.3.1",
        complete=True,
        catalog=(CatalogTarget("88002", ("Q05940",), None, None, "10116", (), ()),),
        annotations={
            "88002": _annotation(
                "88002", "transporter_parent", ("193",), taxon="10116"
            ),
        },
        family_nodes=(
            FamilyNode("691", (), ""),
            FamilyNode("863", ("691",), ""),
            FamilyNode("193", ("863",), ""),
        ),
        type_to_class={"transporter_parent": "Transporter"},
        family_to_class={"193": "Transporter"},
    )
    result = _classify(
        adapter=_adapter(snap),
        target_id="CHEMBL88002",
        accession="Q05940",
        taxon=10116,
    )
    assert result["target_working_subclass"] is None
    assert result["target_subclass_status"] == "unassigned"


def test_phase3_does_not_invent_chembl3313_human_or_overwrite_reviews() -> None:
    assert "CHEMBL3313_human" not in TRANSPORTER_REVIEWS
    assert TRANSPORTER_REVIEWS["CHEMBL3313"].taxon == "7787"
    assert TRANSPORTER_REVIEWS["CHEMBL3313"].subgroup == "SLC18"


def test_phase4_other_protein_catalog_excludes_q13477_and_chembl4467() -> None:
    assert "CHEMBL4467" not in REVIEWED_PROTEINS
    assert all(protein.accession != "Q13477" for protein in REVIEWED_PROTEINS.values())
    assert len(REVIEWED_PROTEINS) == 11


def test_phase4_enzyme_hydrolase_is_not_an_effective_subclass_parent() -> None:
    assert not projects_effective_subclass(
        {"effective_class": "Enzyme.Hydrolase", "target_subclass_status": "local"}
    )
    assert projects_effective_subclass(
        {
            "effective_class": "Enzyme",
            "target_subclass_status": "local",
            "target_working_subclass": "Hydrolase",
        }
    )


def test_phase5_nuclear_hormone_official_gate_not_weakened() -> None:
    assert NUCLEAR_RECEPTOR_MEMBERSHIP == {
        "iuphar_class": "Receptor",
        "iuphar_match_status": "matched",
        "target_subclass_status": "official",
        "target_working_subclass": "Nuclear hormone receptors",
    }
    # Local / unassigned NHR working labels must not satisfy confirmed membership.
    assert NUCLEAR_RECEPTOR_MEMBERSHIP["target_subclass_status"] == "official"


def test_phase1_gpcr_local_not_present() -> None:
    from bioetl.infrastructure.adapters.iuphar import subclass_projection as mod
    from iuphar_target_class import subclass_locals

    assert not hasattr(mod, "_gpcr_local_consensus")
    assert hasattr(subclass_locals, "working_channel_membership")
    assert hasattr(subclass_locals, "working_unassigned_transport_membership")
    assert not hasattr(subclass_locals, "ION_CHANNEL_AUX_REVIEWS")
    assert not hasattr(mod, "ION_CHANNEL_AUX_REVIEWS")
