"""Checks for the frozen V37 scientific review, separate from operational admission."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.subclass_replay import SubclassReview, replay_subclass_review
from iuphar_target_class.subclass_review import (
    ProteinReviews,
    ReactionEvidence,
    review_ec,
)

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3] / "configs/reference/iuphar"
_DATA = _ROOT / "v37-subclasses-offline"
_REF = _ROOT / "2026.3.1/profile-gold-family-v3.1.json"
_PROFILE = hashlib.sha256(_REF.read_bytes()).hexdigest()
_OTHER = "Other Protein Target"


def _single(
    key: str, acc: str, component: int, taxon: int, name: str
) -> dict[str, Any]:
    return {
        "target_id": key,
        "pref_name": name,
        "target_type": "SINGLE PROTEIN",
        "primary_component_id": component,
        "taxonomy_id": taxon,
        "species_group_flag": False,
        "component_accessions": [acc],
        "target_components": {
            "component_id": component,
            "accession": acc,
            "component_type": "PROTEIN",
            "relationship": "SINGLE PROTEIN",
            "component_description": name,
        },
        "local_status": "supported",
        "iuphar_match_status": "source_unavailable",
        "conflict_codes": '["source_unavailable"]',
        "target_class_profile_sha256": _PROFILE,
        "effective_subclass_projection_version": "1.1.0",
        "iuphar_family_ids": "[]",
        "iuphar_family_paths": "[]",
        "iuphar_subclasses": "[]",
        "local_subclasses": "[]",
    }


def _cluh() -> dict[str, Any]:
    row = _single(
        "CHEMBL4295673", "O75153", 18094, 9606, "Clustered mitochondria protein homolog"
    )
    row.update(
        effective_class=_OTHER,
        local_class=_OTHER,
        effective_source="local_rule",
        decision_status="resolved",
        effective_subclasses="[]",
        target_ec_numbers="unknown",
        target_subclass_status="unassigned",
        target_subclass_evidence=json.dumps(
            {
                "target_id": "CHEMBL4295673",
                "entity": "SINGLE PROTEIN",
                "component_id": "18094",
                "accession": "O75153",
                "taxon": "9606",
                "scope": "target",
                "profile_sha256": _PROFILE,
                "reason": "source_unavailable",
            }
        ),
    )
    part = row["target_components"]
    part["target_component_synonyms"] = [
        {"syn_type": "GENE_SYMBOL", "component_synonym": "CLUH"}
    ]
    part["target_component_xrefs"] = [
        {"xref_src_db": "GO_" + aspect, "xref_id": "GO:" + code, "xref_name": name}
        for aspect, code, name in (
            ("FUNCTION", "0003723", "RNA binding"),
            ("FUNCTION", "0003729", "mRNA binding"),
            ("FUNCTION", "0005515", "protein binding"),
            ("COMPONENT", "0005737", "cytoplasm"),
            ("COMPONENT", "0005739", "mitochondrion"),
            ("PROCESS", "0007005", "mitochondrion organization"),
        )
    ]
    return row


def test_exact_role_is_local_optional_subgroup_and_deterministic() -> None:
    catalog = ProteinReviews(_DATA / "proteins.json")
    row = _cluh()
    original = deepcopy(row)
    assert catalog.propose(row) == ("RNA-binding proteins (RBPs)",)
    assert row == original
    row["target_components"]["target_component_xrefs"].reverse()
    assert catalog.propose(row | {"target_subgroup": None}) == catalog.propose(original)
    row["target_components"]["target_component_xrefs"].pop()
    assert catalog.propose(row) == ()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("taxonomy_id", 10090),
        ("component_accessions", ["O75153-2"]),
        ("primary_component_id", 7),
        ("target_type", "PROTEIN COMPLEX"),
        ("species_group_flag", True),
        ("decision_status", "requires_review"),
        ("target_class_profile_sha256", "new"),
        ("effective_class", "Enzyme"),
        ("effective_subclasses", '["Other protein targets"]'),
        ("target_subclass_status", "conflicting"),
        ("target_working_subclass", "Cyclins"),
        ("iuphar_family_ids", "[1123]"),
        ("conflict_codes", '["ambiguous_match"]'),
        ("target_subclass_evidence", "null"),
        ("target_subclass_evidence", "{"),
        ("target_ec_numbers", "2.7.1.1"),
        ("pref_name", "CLUH-associated protein"),
    ],
)
def test_no_cross_scope_or_overwrite(field: str, value: object) -> None:
    assert not ProteinReviews(_DATA / "proteins.json").propose(_cluh() | {field: value})


def test_multiple_components_and_changed_form() -> None:
    reviews = ProteinReviews(_DATA / "proteins.json")
    row = _cluh()
    part = row["target_components"]
    assert not reviews.propose(row | {"target_components": [part, part]})
    part["component_description"] = "Unreviewed precursor"
    assert not reviews.propose(row)


def _enzyme(*codes: str) -> dict[str, Any]:
    row = _single(
        "CHEMBL1075041",
        "Q9FV53",
        4104,
        3702,
        "Peptide deformylase 1A, chloroplastic/mitochondrial",
    )
    row.update(
        effective_class="Enzyme",
        local_class="Enzyme",
        effective_source="ec_rule",
        decision_status="requires_review",
        effective_subclasses='["Hydrolase"]',
        target_working_subclass="Hydrolase",
        target_subclass_status="local",
        ec_top_level_categories="[3]",
        ec_assignment_status="single_group",
        target_ec_numbers="|".join(codes),
        ec_evidence=json.dumps(
            {
                "target_id": row["target_id"],
                "entity": "SINGLE PROTEIN",
                "component_id": "4104",
                "taxon": "3702",
                "accession": "Q9FV53",
                "component_form": row["pref_name"],
                "status": "single_group",
                "component_codes": list(codes),
                "reported_groups": [3],
                "target_ec_numbers_raw": "|".join(codes),
            }
        ),
    )
    return row


def _observed() -> ReactionEvidence:
    known = frozenset({"3.5.1.88"})
    return ReactionEvidence("Q9FV53", "3702", True, known, known, known, known, False)


def test_concordance_preserves_review_and_distinguishes_attribution() -> None:
    row = _enzyme("3.5.1.88")
    before = deepcopy(row)
    obs = _observed()
    assert review_ec(row, obs) == "experimental_concordance"
    assert (
        review_ec(row, replace(obs, experimental=frozenset())) == "curated_concordance"
    )
    assert review_ec(row, replace(obs, role_hold=True)) == "component_role_hold"
    assert review_ec(row, replace(obs, reviewed=False)) == "identity_or_record_hold"
    assert review_ec(row, replace(obs, active=frozenset())) == "inactive_ec"
    assert review_ec(row, replace(obs, linked=frozenset())) == "reaction_disagreement"
    assert (
        review_ec(row | {"effective_subclasses": '["Ligase"]'}, obs)
        == "classification_disagreement"
    )
    assert before == row


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        (("3.5.1.88", "3.5.-.-"), "redundant_partial_ec"),
        (("3.5.1.88", "3.4.-.-"), "incomplete_ec"),
        (("3.5.1.88", "3.5.1.n3"), "incomplete_ec"),
        (("3.5.1.-",), "incomplete_ec"),
        (("3.5.1.\uff18\uff18",), "incomplete_ec"),
        (("3.5.1.88", "2.7.1.1"), "reaction_disagreement"),
        ((), "missing_component_ec"),
    ],
)
def test_no_confirmation_from_prefix_or_conflict(
    codes: tuple[str, ...], expected: str
) -> None:
    assert review_ec(_enzyme(*codes), _observed()) == expected


@pytest.mark.parametrize("code", ["3.6.4.10", "3.6.4.12", "3.6.4.13"])
def test_transferred_even_if_sources_agree(code: str) -> None:
    old = frozenset({code})
    assert (
        review_ec(
            _enzyme(code),
            ReactionEvidence("Q9FV53", "3702", True, old, old, old, old, False),
        )
        == "transferred_ec"
    )


def test_incomplete_replay_or_altered_catalog_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unique target_id"):
        replay_subclass_review([_cluh(), _cluh()], _DATA)
    broken = tmp_path / "invalid.json"
    broken.write_bytes((_DATA / "proteins.json").read_bytes() + b" ")
    with pytest.raises(ValueError, match="digest"):
        ProteinReviews(broken)


def test_three_disjoint_cohorts_and_negative_controls() -> None:
    def read(name: str) -> list[dict[str, str]]:
        with (_DATA / name).open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    ec = read("enzymes.csv")
    proteins = read("other-proteins.csv")
    assert len(ec) == 2057
    assert Counter(r["queue"] for r in proteins) == {"family": 1265, "no_family": 503}
    assert len({r["target_id"] for r in ec + proteins}) == 3825
    catalog = json.loads((_DATA / "proteins.json").read_bytes())
    assert {
        r["target_id"]: r["proposed_label"] for r in proteins if r["proposed_label"]
    } == {k: v["label"] for k, v in catalog.items()}
    assert all(v["pmids"] and v["reason"] and v["limitation"] for v in catalog.values())
    assert sum(r["disposition"] == "transferred_ec" for r in ec) == 58
    # Lipocalin, kinase substrate, VEGFA long form, EGF and eIF2B subunits.
    for key in (
        "1075053",
        "6067090",
        "1783",
        "5734",
        "6066508",
        "6067328",
        "6067331",
        "4524032",
    ):
        assert "CHEMBL" + key not in catalog
    assert catalog["CHEMBL5465263"]["label"] == "RNA-binding proteins (RBPs)"


def test_replay_reads_frozen_observations_and_never_writes_the_row() -> None:
    catalog = SubclassReview(_DATA)
    row = _enzyme("3.5.1.88")
    before = deepcopy(row)
    assert catalog.assess(row)["review"] == "experimental_concordance"
    assert before == row
    candidate = catalog.assess(_cluh())
    assert candidate["baseline_effective_subclasses"] == "[]"
    assert (
        candidate["proposed_effective_subclasses"] == '["RNA-binding proteins (RBPs)"]'
    )
    assert catalog.assess(_cluh()) == candidate
    with pytest.raises(ValueError, match="identity changed"):
        catalog.assess(row | {"primary_component_id": 987})
    with pytest.raises(ValueError, match="Protein evidence changed"):
        catalog.assess(_cluh() | {"decision_status": "requires_review"})
    with pytest.raises(ValueError, match="EC evidence changed"):
        catalog.assess(row | {"ec_evidence": "null"})
    with pytest.raises(ValueError, match="baseline"):
        catalog.assess(row | {"_is_current": False})
    outside = catalog.assess(row | {"target_id": "CHEMBL_OUTSIDE"})
    assert outside["review"] == "outside_review"
    assert (
        outside["baseline_effective_subclasses"]
        == outside["proposed_effective_subclasses"]
    )


def test_evidence_digest_binds_the_ec_decisions(tmp_path: Path) -> None:
    (tmp_path / "proteins.json").write_bytes((_DATA / "proteins.json").read_bytes())
    (tmp_path / "enzymes.csv").write_bytes((_DATA / "enzymes.csv").read_bytes() + b"\n")
    with pytest.raises(ValueError, match="Unexpected evidence digest"):
        SubclassReview(tmp_path)


def test_rf107_domain_reviews_keep_subgroup_optional_and_reject_name_only() -> None:
    """RF-107 (#14622): domain reviews stay exact-component and subgroup-optional."""
    from bioetl.domain.normalization.target_effective_subclass import (
        project_effective_subclass,
    )
    from bioetl.domain.normalization.target_subclass_reviews import (
        ION_CHANNEL_REVIEWS,
        TRANSPORTER_REVIEWS,
    )

    assert TRANSPORTER_REVIEWS["CHEMBL6184"].form == "Transporter"
    assert TRANSPORTER_REVIEWS["CHEMBL6184"].subgroup is None
    assert ION_CHANNEL_REVIEWS["CHEMBL4169"].subgroup is None
    row = {
        "target_id": "CHEMBL6184",
        "effective_class": "Transporter",
        "component_accessions": '["Q63380"]',
        "primary_component_id": 4763,
        "target_subclass_evidence": json.dumps(
            {
                "target_id": "CHEMBL6184",
                "taxon": "9606",
                "component_id": "4763",
                "accession": "Q63380",
                "entity": "SINGLE PROTEIN",
                "status": "unassigned",
                "sources": [],
                "reason": "source_unavailable",
            }
        ),
    }
    assert project_effective_subclass(row)["effective_subclasses"] == (
        '["Unresolved transporter subclass"]'
    )
