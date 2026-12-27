"""Check the immutable cascade resolver and independent-evidence guard."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from iuphar_target_class.cascade_catalog import Catalog, Hit
from iuphar_target_class.cascade_fallback import (
    COMPOSITE_CASCADE_STEPS,
    STANDALONE_CASCADE_STEPS,
    Protein,
    Resolver,
    cascade_steps,
    evidence_digest,
)

pytestmark = pytest.mark.unit
_ROOT = Path("configs/reference/iuphar/candidate-v4")
_RF112 = (
    "CHEMBL1641353",
    "CHEMBL1667666",
    "CHEMBL2364674",
    "CHEMBL2364679",
    "CHEMBL4295929",
    "CHEMBL4739666",
    "CHEMBL4888438",
    "CHEMBL5280",
    "CHEMBL5635",
    "CHEMBL6066827",
)


@pytest.fixture(scope="module")
def resolver():
    policy = CandidatePolicy((_ROOT / "admission-v1.json").read_bytes())
    catalog = Catalog.load((_ROOT / "cascade-v1.jsonl").read_bytes(), policy)
    return Resolver(catalog, policy)


def _row(target_id, component_id, taxon, accession, parent):
    return {
        "target_id": target_id,
        "primary_component_id": component_id,
        "taxonomy_id": taxon,
        "target_type": "SINGLE PROTEIN",
        "component_accessions": [accession],
        "effective_class": parent,
        "target_subclass_status": "unassigned",
        "target_working_subclass": None,
    }


def test_frozen_modes_for_all_historical_step7_ids(resolver):
    with Path("reports/evidence/15051/assignments.csv").open(encoding="utf8") as f:
        frozen = [r for r in csv.DictReader(f) if r["step"] == "7"]
    # Synthetic minimal inputs intentionally exercise the mode alone. A full
    # candidate replay additionally supplies the original feature observations.
    rows = [
        _row(r["target_id"], 1, 9606, r["uniprot"] or "fixture", r["parent"])
        for r in frozen
    ]
    expected = {
        r["target_id"]: Hit(r["subclass"], 7, "frozen_parent_mode") for r in frozen
    }
    assert len(expected) == 1694
    for batch_size in (1, 100, 1000, len(rows)):
        for ordered in (rows, rows[::-1]):
            actual = {}
            for offset in range(0, len(ordered), batch_size):
                actual.update(
                    {
                        row["target_id"]: resolver.resolve(row, composite=False)
                        for row in ordered[offset : offset + batch_size]
                    }
                )
            assert actual == expected


@pytest.mark.parametrize("key", _RF112)
def test_held_identity_has_no_mode_or_unreviewed_new_evidence(resolver, key):
    with Path("reports/evidence/14782/decisions-979.csv").open(encoding="utf8") as f:
        source = next(r for r in csv.DictReader(f) if r["target_id"] == key)
    row = _row(
        key,
        source["component_id"],
        source["taxon"],
        source["accession"],
        source["parent"],
    )
    held_digest = "a" * 64
    blocked = frozenset({held_digest})
    assert resolver.resolve(row, composite=False) is not None
    for composite in (False, True):
        assert resolver.resolve(row, composite=composite, blocked=blocked) is None
        assert (
            resolver.resolve(
                row, composite=composite, blocked=blocked, independent=blocked
            )
            is None
        )


def test_composite_steps_require_matching_uniprot_and_independent_evidence(resolver):
    row = _row("CHEMBL99999", 1, 9606, "Q12345", "Enzyme")
    protein = Protein.from_entry(
        {
            "primaryAccession": "Q12345",
            "proteinDescription": {
                "recommendedName": {"ecNumbers": [{"value": "3.1.1.1"}]}
            },
        }
    )
    hit = resolver.resolve(row, composite=True, protein=protein)
    assert hit == Hit("Hydrolase", 2, "3.1.1.1")
    assert resolver.resolve(row, composite=False, protein=protein).step == 7
    for wrong_accession in ("Q12346", None):
        assert (
            resolver.resolve(
                {**row, "component_accessions": [wrong_accession]},
                composite=True,
                protein=protein,
            )
            is None
        )
    digest = evidence_digest(row, hit)
    blocked = frozenset({"a" * 64})
    assert (
        resolver.resolve(row, composite=True, protein=protein, blocked=blocked) is None
    )
    assert (
        resolver.resolve(
            row,
            composite=True,
            protein=protein,
            blocked=blocked,
            independent=frozenset({digest}),
        )
        == hit
    )
    assert (
        resolver.resolve(
            row,
            composite=True,
            protein=protein,
            blocked=frozenset({digest}),
            independent=frozenset({digest}),
        )
        is None
    )


def test_standalone_and_composite_step_sets_are_explicit():
    assert STANDALONE_CASCADE_STEPS == (1, 2, 3, 5, 7)
    assert COMPOSITE_CASCADE_STEPS == (1, 2, 3, 4, 5, 6, 7)
    assert cascade_steps(composite=False) == STANDALONE_CASCADE_STEPS
    assert cascade_steps(composite=True) == COMPOSITE_CASCADE_STEPS


@pytest.mark.parametrize("aspect", ["F", "P", "C"])
def test_joined_go_requires_function_and_consistent_parent(resolver, aspect):
    row = {
        **_row("CHEMBL99999", 1, 9606, "Q12345", "Receptor"),
        "candidate_joined_protein": {
            "accession": "Q12345",
            "taxonomy_id": "9606",
            "source_hash": "b" * 64,
            "go_terms": [{"aspect": aspect, "id": "GO:0004930"}],
        },
    }
    protein = Protein.from_joined(row)
    assert protein is not None
    options = {"composite": True, "protein": protein, "allow_mode": False}
    hit = resolver.resolve(row, **options)
    if aspect != "F":
        assert hit is None
        return
    assert hit == Hit("G protein-coupled receptors", 3, "GO:0004930|GO:0004930")
    assert resolver.resolve(row, composite=False, allow_mode=False) is None
    for changes in (
        {"effective_class": None},
        {"effective_class": "Ion Channel"},
        {"target_subclass_status": "conflicting"},
    ):
        assert resolver.resolve({**row, **changes}, **options) is None
    blocked = frozenset({evidence_digest(row, hit)})
    assert (
        resolver.resolve(row, blocked=blocked, independent=blocked, **options) is None
    )


def test_joined_regulator_prevents_voltage_channel_vote(resolver):
    row = {
        **_row("CHEMBL99999", 1, 9606, "Q12345", "Ion Channel"),
        "target_xref_go_function": "voltage-gated channel activity",
        "candidate_joined_protein": {
            "accession": "Q12345",
            "taxonomy_id": "9606",
            "source_hash": "b" * 64,
            "go_terms": [{"aspect": "F", "id": "GO:0017080"}],
        },
    }
    protein = Protein.from_joined(row)
    assert protein is not None
    standalone = resolver.resolve(row, composite=False, protein=protein)
    assert standalone.step == 3
    assert resolver.resolve(row, composite=True, protein=protein) == Hit(
        standalone.label, 7, "frozen_parent_mode"
    )


def test_standalone_does_not_use_joined_family_or_domain_steps(resolver):
    row = {
        **_row("CHEMBL99999", 1, 9606, "Q12345", "Receptor"),
        "candidate_joined_protein": {
            "accession": "Q12345",
            "taxonomy_id": "9606",
            "source_hash": "b" * 64,
            "similarity_comment": "g protein-coupled receptor",
            "interpro_xrefs": [{"id": "IPR000276"}],
            "pfam_xrefs": [],
            "go_terms": [],
            "keywords": [],
            "protein_ec_numbers": [],
        },
    }
    protein = Protein.from_joined(row)
    assert protein is not None
    standalone = resolver.resolve(row, composite=False, protein=protein)
    composite = resolver.resolve(row, composite=True, protein=protein)
    assert standalone == Hit("G protein-coupled receptors", 7, "frozen_parent_mode")
    assert composite == Hit(
        "G protein-coupled receptors", 4, "family|g protein-coupled receptor"
    )


def test_hash_tampering_and_unknown_parent_fail_closed(resolver):
    data = (_ROOT / "cascade-v1.jsonl").read_bytes()
    with pytest.raises(ValueError, match="Unexpected Target cascade catalog"):
        Catalog.load(data + b"\n", resolver.policy)
    for parent in (None, "Other Target"):
        assert (
            resolver.resolve(
                _row("CHEMBL99999", 2, 9606, "Q12345", parent), composite=False
            )
            is None
        )


def test_all_309_nonliteral_residual_pairs(resolver):
    with Path("reports/evidence/15153/rf004-baseline-audit.csv").open(
        encoding="utf8"
    ) as f:
        records = list(csv.DictReader(f))
    gold = {r["target_id"]: r for r in records if r["layer"] == "gold"}
    silver = {r["target_id"]: r for r in records if r["layer"] == "silver"}
    assert len(gold) == 471 and len(silver) == 552
    assert gold.keys() <= silver.keys()
    residual = [r for r in gold.values() if r["route"] == "RF004_RESIDUAL"]
    assert Counter(r["target_subclass_status"] for r in residual) == {
        "official": 305,
        "local": 4,
    }
    assert Counter(r["relationship"] for r in residual) == {
        "BROAD_TO_SPECIFIC_CANDIDATE": 241,
        "PARENT_OR_UNADMITTED_LABEL_CONFLICT": 65,
        "DIFFERENT_SPECIFIC_LABEL_HOLD": 2,
        "ADR066_ACTIVITY_ONLY": 1,
    }
    assert gold["CHEMBL1075094"]["relationship"] == "BROAD_TO_SPECIFIC_CANDIDATE"
    for r in residual:
        assert (
            resolver.catalog.nonliteral_relationship(
                r["effective_class"],
                r["target_working_subclass"],
                json.loads(r["effective_subclasses"]),
                ec_status=r["ec_assignment_status"],
            )
            == r["relationship"]
        )


def test_approved_control_criterion_has_authentic_compact_registers() -> None:
    root = Path("reports/evidence/15153/control-criterion-v1")
    publication = json.loads((root / "publication-manifest.json").read_bytes())
    assert publication["criterion_status"] == "OWNER_APPROVED_2026-12-22"
    assert publication["qualification_status"] == "PENDING"
    assert (
        publication["original_aud017_status"]
        == "MISSING_AUTHENTICATED_ORIGINAL_CONTROL_27"
    )
    for name, digest in publication["published_files"].items():
        raw = (root / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(raw).hexdigest() == digest
    proposal = (root / "acceptance-proposal-manifest.json").read_bytes()
    assert (
        hashlib.sha256(proposal.replace(b"\r\n", b"\n")).hexdigest()
        == publication["proposal_manifest_sha256"]
    )
    parent = json.loads((root / "parent-compatibility-manifest.json").read_bytes())
    cohorts = {}
    for scope, count, conflicts, owner_count in (
        ("control", 27, 25, 1),
        ("full", 383, 381, 43),
    ):
        name = f"{scope}-incompatible-or-unadmitted-{count}.csv"
        with (root / name).open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        keys = {row["target_id"] for row in rows}
        assert len(keys) == len(rows) == count
        assert (
            sum(row["known_label_parent_conflict"] == "True" for row in rows)
            == conflicts
        )
        assert sum(row["owner_979"] == "True" for row in rows) == owner_count
        assert all(
            row["incompatible_or_unadmitted_relationship"] == "True" for row in rows
        )
        digest = hashlib.sha256(
            "".join(key + "\n" for key in sorted(keys)).encode()
        ).hexdigest()
        for layer in ("silver", "gold"):
            cohort = (
                "15101_control_subset_" + layer
                if scope == "control"
                else "15101_full_" + layer
            )
            assert (
                parent["categories"][cohort]["incompatible_or_unadmitted_relationship"][
                    "ids_sha256_lf"
                ]
                == digest
            )
        cohorts[scope] = keys
    assert cohorts["control"] <= cohorts["full"]


def test_canonical_parent_array_scalar_dispositions(resolver):
    catalog = resolver.catalog
    assert catalog.canonical_pair_disposition("Transporter", "SLC", ["SLC"]) == (
        "COMPATIBLE_PAIR"
    )
    assert catalog.canonical_pair_disposition("Transporter", None, ["SLC"]) == (
        "MISSING_SCALAR"
    )
    assert catalog.canonical_pair_disposition(None, "SLC", ["SLC"]) == (
        "UNKNOWN_CLASS_NONEMPTY_SUBCLASS"
    )
    assert (
        catalog.canonical_pair_disposition("Enzyme", "Hydrolase", ["Kinase"])
        == "DIFFERENT_SPECIFIC_LABEL_HOLD"
    )
    assert (
        catalog.canonical_pair_disposition("Enzyme", "Not a label", ["Not a label"])
        == "PARENT_OR_UNADMITTED_LABEL_CONFLICT"
    )
