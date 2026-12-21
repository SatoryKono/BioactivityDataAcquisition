"""RF-105 GPCR cohort. Evidence, canonical labels and admission are separate."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
R = ROOT / "reports/evidence"
OUT = R / "14833"
CATALOG = ROOT / "configs/reference/iuphar/2026.3.1"
LABEL = "G protein-coupled receptors"
DISPUTED = "CHEMBL4892"
PIN = "4bf5de0c1b80d548b413ecf4bb29f33c011783191ba704790903816267df6635"
type Row = dict[str, str]
type Record = dict[str, Any]


def _rows(path: Path) -> list[Row]:
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(
            csv.DictReader(src, delimiter="\t" if path.suffix == ".tsv" else ",")
        )


def _index(rows: list[Row], field: str = "target_id") -> dict[str, Row]:
    result = {row[field]: row for row in rows}
    assert len(result) == len(rows)
    return result


def _manifest() -> Record:
    content = (OUT / "manifest.json").read_bytes()
    assert sha256(content).hexdigest() == PIN
    doc = json.loads(content)
    assert isinstance(doc, dict)
    return doc


def _verify(row: Row, registry: Row, review: Row, entry: Row) -> None:
    for field in (
        "target_id",
        "component_id",
        "accession",
        "taxon",
        "form_sha256",
        "batch",
    ):
        assert row[field] == registry[field]
    assert row["raw"] == {"RF005C_594": LABEL, "GPCR_42": "GPCR"}[row["batch"]]
    assert row["canonical"] == registry["approved_label"] == LABEL
    assert registry["parent"] == "Receptor" and registry["previous_labels"] == "[]"
    assert entry["Entry"] == row["accession"] and entry["Organism (ID)"] == row["taxon"]
    assert entry["Reviewed"] == "reviewed"
    assert (
        row["entry_version"] == entry["Entry version"]
        and row["sequence_version"] == entry["Sequence version"]
    )
    assert row["family"] == entry["Protein families"].split(",")[0]
    assert row["family"].startswith("G protein-coupled receptor ")
    assert (
        review["target_id"] == row["target_id"]
        and review["gold_v13_binding"] == "MATCHED"
    )
    assert review["reason"] == row["reason"] and review["rf102_flags"] == row["flags"]
    assert (
        review["l2d_admission"] == "DENIED"
        and row["admitted"] == "0"
        and row["disposition"] == "HOLD"
    )


def test_disjoint_batches_match_individual_evidence_and_reasons() -> None:
    spec = _manifest()
    for name, digest in spec["source_sha256"].items():
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    cases = _index(_rows(OUT / "review.csv"))
    registry = _index(
        [x for x in _rows(R / "14782/decisions-979.csv") if x["parent"] == "Receptor"]
    )
    reviews = _index(_rows(R / "14812/eligibility.csv"))
    entries = _index(_rows(OUT / "uniprot.tsv"), "Entry")
    earlier = R / "target-gold-v13"
    a = _index(_rows(earlier / "rf001a-review.csv"))
    b = _index(_rows(earlier / "rf003b-review.csv"))
    history = _index(_rows(earlier / "rf005c-remaining.csv"))
    controls = _index(
        [x for x in _rows(R / "14818/controls.csv") if x["target_id"] in cases]
    )
    assert cases.keys() == registry.keys() == controls.keys() and len(cases) == 86
    assert (
        set(entries) == {v["accession"] for v in cases.values()} and len(entries) == 86
    )
    for k, row in cases.items():
        _verify(row, registry[k], reviews[k], entries[row["accession"]])
        prior = a[k] if k in a else b[k]
        assert (
            prior["component_id"] == row["component_id"]
            and prior["accession"] == row["accession"]
        )
        assert prior.get("taxon", prior.get("taxonomy_id")) == row["taxon"]
        assert (
            prior.get("ai_review", prior.get("decision"))
            == row["review"]
            == history[k]["decision"]
        )
        assert (
            controls[k]["bound_label_ok"] == "0"
            and controls[k]["bound_original_ok"] == "1"
        )
    for batch, n in (("RF005C_594", 44), ("GPCR_42", 42)):
        ids = sorted(k for k, v in cases.items() if v["batch"] == batch)
        assert (
            len(ids) == n
            and sha256(("\n".join(ids) + "\n").encode()).hexdigest()
            == spec["ids_lf"][batch]
        )
    assert Counter(v["review"] for v in cases.values()) == spec["counts"]
    assert {k for k, v in cases.items() if v["scope"] == "FRAGMENT"} == {
        "CHEMBL4104",
        "CHEMBL4105",
    }
    assert {k for k, v in cases.items() if v["review"] == "REVIEW_DISAGREEMENT"} == {
        DISPUTED
    }
    assert not spec["accepted"] and not spec["unexamined"] and not spec["qualified_l2d"]


def test_multivalued_provider_target_stays_excluded() -> None:
    audit = json.loads((CATALOG / "projection-audit.json").read_bytes())
    (excluded,) = [x for x in audit["excluded_targets"] if x["target_id"] == "34"]
    assert excluded["source_records"] == [65] and "multivalued" in excluded["rationale"]
    path = CATALOG / "sources/acquisition/raw/targets_and_families.csv"
    with path.open(encoding="utf-8-sig", newline="") as src:
        next(src)
        item = list(csv.DictReader(src))[64]
    assert item["Target id"] == "34" and item["Human SwissProt"] == "P30556"
    assert set(item["Rat SwissProt"].split("|")) == {"P29089", "P25095"}
    assert {
        v["accession"]
        for v in _rows(OUT / "review.csv")
        if v["provider_exclusion"] == "34/65"
    } == {"P30556", "P25095"}


@pytest.mark.parametrize(
    "change",
    [
        {"target_id": "CHEMBL3071"},
        {"component_id": "1"},
        {"taxon": "9606"},
        {"accession": "P35348"},
        {"form_sha256": "0" * 64},
        {"raw": LABEL},
        {"canonical": "GPCR"},
        {"canonical": "Nuclear receptor"},
        {"canonical": "Hydrolase"},
        {"batch": "RF005C_594"},
        {"flags": ""},
        {"reason": "APPROVED"},
        {"admitted": "1"},
        {"disposition": "ACCEPT"},
        {"family": "receptor"},
        {"entry_version": "1"},
    ],
)
def test_disputed_form_cannot_borrow_a_label_or_approval(change: Row) -> None:
    case = _index(_rows(OUT / "review.csv"))[DISPUTED]
    registry = _index(_rows(R / "14782/decisions-979.csv"))[DISPUTED]
    review = _index(_rows(R / "14812/eligibility.csv"))[DISPUTED]
    entry = _index(_rows(OUT / "uniprot.tsv"), "Entry")["P18130"]
    _verify(case, registry, review, entry)
    with pytest.raises(AssertionError):
        _verify({**case, **change}, registry, review, entry)


@pytest.fixture(scope="module")
def archive() -> Path:
    path = os.environ.get("BIOETL_RF105_ARCHIVE")
    if not path:
        pytest.skip("requires the archived primary records and Delta tables")
    return Path(path)


def test_original_batches_and_reviewed_uniprot_files(archive: Path) -> None:
    files = {}
    for relative, digest in _manifest()["archive_sha256"].items():
        path = archive / relative
        assert sha256(path.read_bytes()).hexdigest() == digest
        assert path.name not in files
        files[path.name] = path
    merged = _index(_rows(files["rf005c-user-approved-979.csv"]))
    packets = {
        name: _rows(path)
        for name, path in files.items()
        if name.startswith("rf005c-user")
    }
    archived = {
        name: json.loads(path.read_bytes())["results"]
        for name, path in files.items()
        if name.startswith("KB-")
    }
    for row in _rows(OUT / "review.csv"):
        key = row["target_id"]
        original = packets[row["owner_source"]][int(row["owner_position"]) - 1]
        for source in (original, merged[key]):
            assert source["target_id"] == key and source["proposed_only"] == row["raw"]
            assert (
                source["uniprot_accession"] == row["accession"]
                and source["taxon"] == row["taxon"]
            )
            assert (
                source["component_id"] == row["component_id"]
                and source["production_admitted"] == "0"
            )
        assert merged[key]["approved_subclass"] == row["canonical"]
        entry = archived[row["kb_source"]][int(row["kb_position"]) - 1]
        assert (
            entry["primaryAccession"] == row["accession"]
            and str(entry["organism"]["taxonId"]) == row["taxon"]
        )
        assert (
            entry["proteinDescription"].get("flag", "ENTRY_ONLY").upper()
            == row["scope"]
        )
        for group in ("FUNCTION", "SIMILARITY"):
            texts = [
                t
                for c in entry["comments"]
                if c["commentType"] == group
                for t in c["texts"]
            ]
            proofs = [p for t in texts for p in t.get("evidences", [])]
            assert (
                "|".join(sorted({p["evidenceCode"] for p in proofs}))
                == row[group.lower() + "_eco"]
            )
            if group == "SIMILARITY":
                assert any(row["family"] in t["value"] for t in texts)
            else:
                assert (
                    "|".join(
                        sorted({p["id"] for p in proofs if p.get("source") == "PubMed"})
                    )
                    == row["function_pmids"]
                )
    outside = [
        v
        for v in _rows(files["outside-controls.csv"])
        if v["anchor_parent"] == "Receptor"
    ]
    assert [
        {k: v[k] for k in _manifest()["controls"][0]} for v in outside
    ] == _manifest()["controls"]


def test_bovine_clone_identity_does_not_resolve_the_function_dispute(
    archive: Path,
) -> None:
    folder = archive / "audit-runs/l2-14531"
    spec = _manifest()["case_4892"]
    records = ElementTree.parse(folder / "gpcr.xml").getroot()
    (clone,) = [
        x for x in records if x.findtext("GBSeq_accession-version") == spec["ncbi"]
    ]
    qualifiers = {
        q.findtext("GBQualifier_name"): q.findtext("GBQualifier_value")
        for q in clone.iter("GBQualifier")
    }
    assert qualifiers["protein_id"] == spec["translation"]
    entry = json.loads((folder / "full-0120.json").read_bytes())["results"][28]
    assert (
        entry["primaryAccession"] == "P18130" and entry["organism"]["taxonId"] == 9913
    )
    protein = entry["sequence"]["value"]
    assert qualifiers["translation"] == protein and len(protein) == spec["length"]
    assert sha256(protein.encode()).hexdigest() == spec["protein_sha256"]
    assert (
        _index(_rows(OUT / "review.csv"))[DISPUTED]["disposition"]
        == spec["resolution"]
        == "HOLD"
    )


def test_physical_identity_and_reference_bound_controls(archive: Path) -> None:
    from deltalake import DeltaTable

    root = archive / "local/gold13-0025-a58d6f14/a2/full/data/output"
    spec = _manifest()
    rows = _index(_rows(OUT / "review.csv"))
    controls = _index(spec["controls"])
    keys = set(rows) | set(controls)
    assert len(keys) == 88
    layers = {}
    for layer, pin in json.loads((R / "14830/manifest.json").read_bytes())[
        "inputs"
    ].items():
        if layer not in {"silver", "gold"}:
            continue
        t = DeltaTable(str(root / layer / "chembl/target"), version=pin["version"])
        assert t.metadata().id == pin["delta_id"]
        (part,) = t.file_uris()
        assert sha256(Path(part).read_bytes()).hexdigest() == pin["file_sha256"]
        values = t.to_pyarrow_table(
            filters=[("target_id", "in", sorted(keys))]
        ).to_pylist()
        layers[layer] = {v["target_id"]: v for v in values}
        assert len(values) == len(keys) and set(layers[layer]) == keys
    fields = target_classification_fields_for_version("3.7.0")
    for key, item in layers["gold"].items():
        expected = {f: layers["silver"][key][f] for f in fields}
        assert valid_effective_subclasses(item, accepted=expected)
        if key in controls:
            assert item["effective_subclasses"] == controls[key]["existing_subclasses"]
            assert item["taxonomy_id"] != int(rows[controls[key]["anchor_id"]]["taxon"])
        else:
            row = rows[key]
            protein = json.loads(item["target_components"])
            assert (
                protein["component_id"]
                == item["primary_component_id"]
                == int(row["component_id"])
            )
            assert protein["accession"] == row["accession"] and item[
                "taxonomy_id"
            ] == int(row["taxon"])
            assert (
                sha256(item["component_descriptions"].encode()).hexdigest()
                == row["form_sha256"]
            )
            assert (
                item["effective_class"] == "Receptor"
                and item["iuphar_target_id"] is None
            )
            assert item["iuphar_match_status"] == "source_unavailable"
            assert (
                item["effective_subclasses"]
                == item["iuphar_subclasses"]
                == item["local_subclasses"]
                == "[]"
            )
        for label in (LABEL, "Nuclear receptor", "Hydrolase", "GPCR"):
            changed = json.dumps([label])
            if changed != item["effective_subclasses"]:
                assert not valid_effective_subclasses(
                    {**item, "effective_subclasses": changed}, accepted=expected
                )
