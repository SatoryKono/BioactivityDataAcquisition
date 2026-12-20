"""Replay the #14818 evidence in memory. No candidate or production writes."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from iuphar_target_class.hierarchy import FamilyPath
from iuphar_target_class.receptor_groups import receptor_group

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
PACKAGE = EVIDENCE / "14818"
RAW = (
    ROOT
    / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
)
GPCR = "G protein-coupled receptors"
OTHER = "Other Protein Target"
LINKED = {
    "Immune receptor-associated proteins",
    "Receptor-associated proteins",
    "Endogenous ligands",
    "Soluble ligand-binding proteins",
    "Sigma receptors",
    "TSPO proteins",
    "Signaling and adaptor proteins",
    "Extracellular signaling modulators",
}
EXTRA = {
    "CHEMBL4153",
    "CHEMBL5465309",
    "CHEMBL5169104",
    "CHEMBL3875",
    "CHEMBL2406898",
    "CHEMBL5949",
    "CHEMBL6116",
    "CHEMBL4295797",
    "CHEMBL1293266",
    "CHEMBL5255",
    "CHEMBL5919",
}

type Row = dict[str, Any]


def _json(path: Path) -> Row:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _csv(path: Path, skip: int = 0) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for _ in range(skip):
            next(stream)
        return list(csv.DictReader(stream))


def _by_id(rows: list[Row]) -> dict[str, Row]:
    index = {r["target_id"]: r for r in rows}
    assert len(index) == len(rows)
    return index


def _slice() -> dict[str, Row]:
    with (PACKAGE / "gold-slice.jsonl").open(encoding="utf-8") as stream:
        return _by_id([json.loads(line) for line in stream])


def _decisions() -> dict[str, Row]:
    return _by_id(_csv(PACKAGE / "decisions.csv"))


def _key(row: Row) -> tuple[str, str, str, str]:
    return row["target_id"], row["component_id"], row["accession"], row["taxon"]


def _gold_key(row: Row) -> tuple[str, str, str, str]:
    (accession,) = json.loads(row["component_accessions"])
    return (
        row["target_id"],
        str(int(row["primary_component_id"])),
        accession,
        str(int(row["taxonomy_id"])),
    )


def test_scope_and_source_hashes() -> None:
    manifest = _json(PACKAGE / "manifest.json")
    assert manifest["independent_review"] == "NOT_PERFORMED"
    assert manifest["production_admitted"] is False
    for root, section in ((ROOT, "sources_lf_sha256"), (PACKAGE, "evidence_lf_sha256")):
        for name, expected in manifest[section].items():
            raw = (root / name).read_bytes().replace(b"\r\n", b"\n")
            assert hashlib.sha256(raw).hexdigest() == expected, name
    prior = _json(EVIDENCE / "14794/input-manifest.json")
    for name, digest in manifest["appendix_sha256"].items():
        assert prior["appendix_A"]["sha256"][name] == digest
    decisions = _decisions()
    assert len(decisions) == 90
    for name, count in (("original", 20), ("incoming", 21), ("linked", 49)):
        group = manifest["cohorts"][name]
        members = [row for row in decisions.values() if row["cohort"] == name]
        assert len(members) == count
        assert [r["target_id"] for r in members] == group["ids"]
        assert Counter(r["role_verdict"] for r in members) == group["verdicts"]
        assert [
            r["target_id"] for r in members if r["role_verdict"] == "HOLD"
        ] == group["hold"]
    original = {k for k, r in decisions.items() if r["parent"] == "Receptor"}
    assert original == set(manifest["cohorts"]["original"]["ids"])
    incoming = {
        k
        for k, r in decisions.items()
        if r["parent"] == OTHER and r["proposed_parent"] == "Receptor"
    }
    assert incoming == set(manifest["cohorts"]["incoming"]["ids"])
    assert not original & incoming and manifest["intersection"] == []
    assert {
        k for k, r in decisions.items() if r["proposed_subclass"] in LINKED
    } | EXTRA == decisions.keys() - original - incoming
    assert original == {
        r["target_id"]
        for r in prior["cases"]
        if r["group"] == "RECONSTRUCTED_103" and r["parent_l2c"] == "Receptor"
    }
    excluded = {
        r["target_id"]
        for r in prior["cases"]
        if r["parent_l2c"] == "Ion Channel" and r["parent_operational"] == "Receptor"
    }
    assert len(excluded) == 15 and not excluded & decisions.keys()
    assert sorted(excluded) == manifest["excluded_channel_ids"]
    conflicts = {k for k in incoming if decisions[k]["iuphar_class"] == OTHER}
    assert len(conflicts) == 15 and conflicts == set(manifest["official_conflict"])
    assert conflicts == {
        k for k, r in decisions.items() if r["class_gate"] == "OFFICIAL_CONFLICT"
    }


def test_exact_component_sources_and_limits() -> None:
    gold = _slice()
    index = _json(PACKAGE / "uniprot-index.json")
    cases = _decisions()
    assert set(index["records"]) == {r["accession"] for r in cases.values()}
    assert {s["release"] for s in index["sources"]} == {"2026_04"}
    assert sum(s["records"] for s in index["sources"]) == 90
    for k, r in cases.items():
        row = gold[k]
        assert _gold_key(row) == _key(r)
        assert (
            row["target_type"] == "SINGLE PROTEIN" and row["entity_id"] == "chembl:" + k
        )
        assert (
            r["effective_class"]
            == row["effective_class"]
            == (r["parent"] or row["effective_class"])
        )
        assert r["effective_subclasses"] == row["effective_subclasses"]
        assert r["iuphar_class"] == (row["iuphar_class"] or "")
        assert r["gold_reason"] == json.loads(row["target_subclass_evidence"])["reason"]
        assert r["production_admitted"] == "0"
        assert all(
            r[field]
            for field in (
                "role",
                "recognition",
                "complex_and_signal",
                "alternative_or_limit",
            )
        )
        assert r["role_verdict"] in {"SUPPORT", "REJECT", "HOLD"}
        source = index["records"][r["accession"]]
        assert (
            r["source"] == f"https://www.uniprot.org/uniprotkb/{r['accession']}/entry"
        )
        if source["taxon"] is None:
            assert (
                r["accession"] == "G3H8F4"
                and r["sections"] == "INACTIVE"
                and r["role_verdict"] == "HOLD"
            )
            continue
        assert int(r["taxon"]) == source["taxon"]
        assert int(r["entry_version"]) == source["entry"]["entryVersion"]
        sections = [s.upper() for s in ("function", "subunit") if s in source]
        assert r["sections"] == ("|".join(sections) or "NO_COMMENTS")
        if not sections or not source["reviewed"]:
            assert r["role_verdict"] == "HOLD"


def test_official_family_paths_per_path_and_combined() -> None:
    gold = _slice()
    provider = list(enumerate(_csv(RAW, 1), 3))
    for k, r in _decisions().items():
        row = gold[k]
        assert r["gtopdb"] == (row["iuphar_target_id"] or "")
        hits = [
            (i, p) for i, p in provider if p["Target id"] == row["iuphar_target_id"]
        ]
        assert r["gtopdb_lines"] == "|".join(str(i) for i, p in hits)
        assert r["type_and_family"] == "|".join(
            f"{p['Type']} / {p['Family id']} / {p['Family name']}" for i, p in hits
        )
        if hits:
            column = {"9606": "Human", "10090": "Mouse", "10116": "Rat"}[
                r["taxon"]
            ] + " SwissProt"
            assert {p[column] for i, p in hits} == {r["species_swissprot"]}
            assert r["identity_check"] == (
                "MATCH" if r["species_swissprot"] == r["accession"] else "HOLD"
            )
        else:
            assert r["identity_check"] == "NO_SELECTED_NODE"
        paths = [
            FamilyPath(p["family_id"], tuple(p["root_to_leaf"]), "")
            for p in json.loads(row["iuphar_family_paths"])
        ]
        assert {p.family_id for p in paths} == {p["Family id"] for i, p in hits}
        label = row["target_working_subclass"] or ""
        assert json.loads(r["per_path"]) == [
            [list(p.root_to_leaf), *receptor_group(label, (p,), "2026.3.1")]
            for p in paths
        ]
        assert json.loads(r["combined"]) == list(
            receptor_group(label, paths, "2026.3.1")
        )
    a = FamilyPath("63", ("688", "694", "63"), "")
    b = FamilyPath("11", ("688", "694", "11"), "")
    assert receptor_group(GPCR, (a, b), "2026.3.1") == (
        None,
        "conflicting_receptor_families",
    )
    assert receptor_group(GPCR, (), "2026.3.1") == (None, "unmapped_receptor_family")


def test_reproduce_bound_projection_and_reject_106_substitutions() -> None:
    gold = _slice()
    cases = _decisions()
    controls = _by_id(_csv(PACKAGE / "controls.csv"))
    approved = _by_id(
        [
            r
            for r in _csv(EVIDENCE / "14782/decisions-979.csv")
            if r["parent"] == "Receptor" and r["approved_label"] == GPCR
        ]
    )
    scenarios = {
        r["target_id"]: r["scenario_id"]
        for r in _json(EVIDENCE / "14794/input-manifest.json")["cases"]
        if r["parent_l2c"] == "Receptor"
    }
    assert (
        controls.keys()
        == scenarios.keys()
        == approved.keys() | {k for k, r in cases.items() if r["cohort"] == "original"}
    )
    assert not approved.keys() & cases.keys()
    assert Counter(r["batch"] for r in controls.values()) == {
        "A20": 20,
        "RF005C_594": 44,
        "GPCR_42": 42,
    }
    assert gold.keys() == cases.keys() | approved.keys()
    assert len(gold) == 176
    for k, row in gold.items():
        assert valid_effective_subclasses(row, accepted=row), k
        assert valid_effective_subclasses(row), k
        if k not in controls:
            continue
        record = controls[k]
        assert _key(record) == _gold_key(row)
        assert scenarios[k] == record["scenario_14794"]
        assert (
            row["effective_class"] == "Receptor" and row["effective_subclasses"] == "[]"
        )
        if k in approved:
            assert _key(record) == _key(approved[k])
            assert record["batch"] == approved[k]["batch"]
        label = GPCR if k in approved else "Hydrolase"
        assert record["substitution"] == label
        changed = row | {"effective_subclasses": json.dumps([label])}
        assert not valid_effective_subclasses(changed, accepted=row), k
        assert not valid_effective_subclasses(
            row | {"target_working_subclass": label}
        ), k
        assert record["bound_label_ok"] == record["unbound_working_ok"] == "0"
        assert record["original_ok"] == record["bound_original_ok"] == "1"


def test_human_tspo_and_rodent_aliases() -> None:
    history = _json(PACKAGE / "identity-history.json")
    review = _by_id(_csv(EVIDENCE / "target-gold-v13/rf002b-review.csv"))
    decisions = _decisions()
    gold = _slice()
    for k, component, accession, other in (
        ("CHEMBL5139", 3443, "B1AH88", "P30536"),
        ("CHEMBL5742", 4097, "P30536", "B1AH88"),
    ):
        row = gold[k]
        assert _gold_key(row) == (k, str(component), accession, "9606")
        assert history[k]["links"] == [[component, accession]]
        assert history[accession]["uniprot"]["HGNC"] == ["HGNC:1158"]
        assert other not in history[accession]["uniprot"]["secondary"]
        assert history[accession]["last"]["entryVersion"] == int(
            review[k]["entry_version"]
        )
        assert (
            decisions[k]["gtopdb"] == "2879"
            and decisions[k]["species_swissprot"] == "P30536"
        )
        assert not valid_effective_subclasses(
            row | {"component_accessions": json.dumps([other])}, accepted=row
        )
    assert (
        decisions["CHEMBL5139"]["role_verdict"]
        == decisions["CHEMBL5139"]["identity_check"]
        == "HOLD"
    )
    assert decisions["CHEMBL5742"]["identity_check"] == "MATCH"
    rat = gold["CHEMBL3875"]
    assert history["CHEMBL3875"]["links"] == [[2195, "A6IZR3"]]
    assert _gold_key(rat) == ("CHEMBL3875", "2195", "A6IZR3", "10116")
    assert {"Trhr2", "Mlnr"} <= set(rat["target_gene_synonyms"].split("|"))
    provider = _csv(RAW, 1)
    for query, expected in (
        ({"Trhr2"}, set()),
        ({"Mlnr"}, {"754"}),
        ({"Mlnr", "Trhr2"}, {"754"}),
    ):
        hits = [p for p in provider if p["RGD symbol"] in query]
        assert {p["Target id"] for p in hits} == expected
        assert all(
            p["Rat Entrez Gene"] == "252859" and not p["Rat SwissProt"] for p in hits
        )
        assert not any(p["Rat SwissProt"] == "A6IZR3" for p in hits)
    mouse = [p for p in provider if p["MGI symbol"] == "Trhr2"]
    assert [(p["Target id"], p["Mouse Entrez Gene"]) for p in mouse] == [
        ("754", "170732")
    ]
    assert decisions["CHEMBL3875"]["identity_check"] == "HOLD"
    assert rat["target_subgroup"] == "A"
    assert not valid_effective_subclasses(rat | {"target_subgroup": None}, accepted=rat)


def test_reference_substitution_does_not_establish_a_partner_role() -> None:
    # A reference indexed for one protein cannot be used as a sole entry-specific
    # citation for another. A shared paper still needs figure and taxon checks.
    records = _json(PACKAGE / "uniprot-index.json")["records"]
    for accession, own, partner in (
        ("O75197", "11336703", "11357136"),
        ("O75581", "11357136", "11336703"),
        ("O00264", "25675345", "28559337"),
        ("O15173", "28111073", "28559337"),
    ):
        citations = records[accession]["function"]["pmids"]
        assert own in citations and partner not in citations
    assert all(
        "11448771" in records[a]["function"]["pmids"] for a in ("O75197", "O75581")
    )
    assert {
        (a, r["taxon"])
        for a, r in records.items()
        if "28559337" in r.get("function", {}).get("pmids", [])
    } == {("Q5BJF2", 9606), ("Q3MHW7", 9913)}


def test_role_controls_do_not_authorize_transfer() -> None:
    decisions = _decisions()
    gold = _slice()
    for k, role, verdict in (
        ("CHEMBL5255", "positive_immune", "SUPPORT"),
        ("CHEMBL1293266", "positive_intracellular", "SUPPORT"),
        ("CHEMBL2754", "positive_coreceptor", "SUPPORT"),
        ("CHEMBL2364157", "negative_ligand", "REJECT"),
        ("CHEMBL5919", "negative_adapter", "REJECT"),
        ("CHEMBL2406898", "corepressor", "REJECT"),
        ("CHEMBL5949", "corepressor", "REJECT"),
        ("CHEMBL6116", "coactivator", "REJECT"),
        ("CHEMBL4295797", "membrane_organization", "REJECT"),
    ):
        assert decisions[k]["cohort"] == "linked"
        assert (decisions[k]["role"], decisions[k]["role_verdict"]) == (role, verdict)
        assert not valid_effective_subclasses(
            gold[k]
            | {"effective_subclasses": json.dumps(["Nuclear hormone receptors"])},
            accepted=gold[k],
        )
    assert decisions["CHEMBL4105907"]["role_verdict"] == "SUPPORT"
    for k in ("CHEMBL4105706", "CHEMBL6066333", "CHEMBL287"):
        assert "28559337" in decisions[k]["alternative_or_limit"]
        assert decisions[k]["role_verdict"] != "SUPPORT"
    for target, other in (
        ("3745588", "4295675"),
        ("4295675", "3745588"),
        ("4105706", "4105907"),
        ("6066333", "4105907"),
        ("3308912", "6066239"),
        ("5919", "5255"),
    ):
        row, partner = gold["CHEMBL" + target], gold["CHEMBL" + other]
        assert _gold_key(row) != _gold_key(partner)
        assert not valid_effective_subclasses(
            row
            | {
                "target_subclass_evidence": partner["target_subclass_evidence"],
                "target_subgroup": None,
            },
            accepted=row,
        )
        assert not valid_effective_subclasses(
            row
            | {"classification_evidence_refs": partner["classification_evidence_refs"]},
            accepted=row,
        )
    for k in _json(PACKAGE / "manifest.json")["official_conflict"]:
        assert not valid_effective_subclasses(
            gold[k] | {"effective_class": "Receptor"}, accepted=gold[k]
        )


def _physical(gold: Path, appendix: Path) -> None:
    """Read the pinned Delta snapshot and the technical transcription outside CI."""
    import pyarrow.parquet as pq
    from deltalake import DeltaTable

    manifest = _json(PACKAGE / "manifest.json")
    meta = manifest["gold"]
    for name, digest in manifest["appendix_sha256"].items():
        path = (
            appendix
            if name == "A-transcription-normalized.csv"
            else appendix.with_name(name)
        )
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name
    a = _by_id(_csv(appendix))
    assert len(a) == 254
    assert _by_id(_csv(appendix.with_name("ids-all.csv"))).keys() == a.keys()
    original = {k for k, r in a.items() if r["parent"] == "Receptor"}
    assert _by_id(_csv(appendix.with_name("ids-Receptor.csv"))).keys() == original
    selected = {
        k
        for k, r in a.items()
        if r["parent"] == "Receptor" or r["proposed_parent"] == "Receptor"
    }
    assert len(selected) == 41
    expected = (
        selected | EXTRA | {k for k, r in a.items() if r["proposed_subclass"] in LINKED}
    )
    cases = _decisions()
    assert expected == cases.keys()
    for k in expected & a.keys():
        assert all(cases[k][field] == value for field, value in a[k].items())
    table = DeltaTable(str(gold), version=13)
    assert (
        table.version() == meta["version"] == 13
        and table.metadata().id == meta["table_id"]
    )
    (active,) = table.file_uris()
    assert Path(active).name == meta["active_file"]
    part = gold / meta["active_file"]
    assert hashlib.sha256(part.read_bytes()).hexdigest() == meta["sha256"]
    current = _by_id([r for r in pq.read_table(part).to_pylist() if r["_is_current"]])
    assert len(current) == meta["current_rows"] == 9142
    assert {k for k in a if current[k]["effective_class"] == "Receptor"} == original
    for k, row in _slice().items():
        assert {f: current[k][f] for f in meta["projection_fields"]} == row, k
        assert current[k]["target_class_profile_sha256"] == meta["profile_sha256"]
        assert valid_effective_subclasses(current[k], accepted=row), k
    unbound = Counter[str]()
    for control in _csv(PACKAGE / "controls.csv"):
        k = control["target_id"]
        candidate = current[k] | {
            "effective_subclasses": json.dumps([control["substitution"]])
        }
        assert not valid_effective_subclasses(candidate, accepted=current[k]), k
        if valid_effective_subclasses(candidate):
            unbound[control["batch"]] += 1
    print("PASS Gold v13: 9142 current, 176 projections, A=254, 106 bound refusals")
    print("Unbound acceptances (diagnostic only)", dict(unbound))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Replaying evidence requires assertions")
    parser = argparse.ArgumentParser(description=_physical.__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--appendix", type=Path, required=True)
    args = parser.parse_args()
    test_scope_and_source_hashes()
    test_reproduce_bound_projection_and_reject_106_substitutions()
    _physical(args.gold, args.appendix)
