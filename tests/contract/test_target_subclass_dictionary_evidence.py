"""TC-RF-212 evidence reconciliation against committed Gold v13 artifacts."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_family_subclass_catalog import (
    LOCAL_OTHER_PROTEIN_LABELS,
    OPT_LABELS_SHA256,
)
from bioetl.domain.normalization.target_subclass_dictionary import (
    DICTIONARY_VERSION,
    EXCEPTION_REGISTRY,
    observed_label_status,
    resolve_label,
)
from bioetl.infrastructure.audit.gold_v13_audit import tier
from bioetl.infrastructure.audit.registry_sync_audit import verify_registry

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

_ROOT = Path(__file__).resolve().parents[2]
_EVIDENCE = _ROOT / "reports/evidence/target-gold-v13"
_COVERAGE = _EVIDENCE / "rf005c-coverage.json"
_PROFILE_005 = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"
_SPECIFIC_005 = {
    "ABC",
    "Catalytic receptors",
    "Enzyme cofactor",
    "Enzyme inhibitor",
    "Enzyme-associated protein",
    "F-type ATPases",
    "G protein-coupled receptors",
    "Hydrolase",
    "Isomerase",
    "Ligand-gated ion channels",
    "Ligase",
    "Lyase",
    "Multifunctional",
    "Nuclear receptor",
    "Other ion channels",
    "Oxidoreductase",
    "P-type ATPases",
    "Regulatory enzyme subunit",
    "SLC",
    "Transferase",
    "Translocase",
    "V-type ATPases",
    "Voltage-gated ion channels",
}
_DIMENSION = {
    "ABC": ("Transporter", "family"),
    "Catalytic receptors": ("Receptor", "pharmacology"),
    "Enzyme cofactor": ("Enzyme", "role"),
    "Enzyme inhibitor": ("Enzyme", "role"),
    "Enzyme-associated protein": ("Enzyme", "role"),
    "F-type ATPases": ("Transporter", "family"),
    "G protein-coupled receptors": ("Receptor", "pharmacology"),
    "Hydrolase": ("Enzyme", "catalysis"),
    "Isomerase": ("Enzyme", "catalysis"),
    "Ligand-gated ion channels": ("Ion Channel", "gating"),
    "Ligase": ("Enzyme", "catalysis"),
    "Lyase": ("Enzyme", "catalysis"),
    "Multifunctional": ("Enzyme", "catalysis"),
    "Nuclear receptor": ("Receptor", "family"),
    "Other ion channels": ("Ion Channel", "gating"),
    "Oxidoreductase": ("Enzyme", "catalysis"),
    "P-type ATPases": ("Transporter", "family"),
    "Regulatory enzyme subunit": ("Enzyme", "role"),
    "SLC": ("Transporter", "family"),
    "Transferase": ("Enzyme", "catalysis"),
    "Translocase": ("Enzyme", "catalysis"),
    "V-type ATPases": ("Transporter", "family"),
    "Voltage-gated ion channels": ("Ion Channel", "gating"),
}


def _coverage() -> dict[str, object]:
    payload = json.loads(_COVERAGE.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_profile_005_specific_slice_reproduces_pinned_counts() -> None:
    coverage = _coverage()
    baseline = coverage["baseline"]
    timeline = coverage["timeline"]
    assert isinstance(baseline, dict)
    assert isinstance(timeline, list)
    first = timeline[0]
    assert isinstance(first, dict)
    assert first["iteration"] == "005"
    assert first["sha256"] == _PROFILE_005
    assert baseline["profile_sha256"] == _PROFILE_005
    assert baseline["denominator"] == 9142
    assert baseline["effective_subclasses"]["specific"] == 5525
    labels: set[str] = set()
    specific_rows = 0
    transitions = first["transitions"]
    assert isinstance(transitions, list)
    for item in transitions:
        assert isinstance(item, dict)
        row_labels = item["labels_to"]
        assert isinstance(row_labels, list)
        fake = {"effective_subclasses": json.dumps(row_labels)}
        if tier(fake) != "specific":
            continue
        specific_rows += int(item["n"])
        labels.update(str(label) for label in row_labels)
    assert specific_rows == 5525
    assert labels == _SPECIFIC_005
    assert len(labels) == 23
    for label in sorted(labels):
        parent, dimension = _DIMENSION[label]
        resolved = resolve_label(
            source="bioetl",
            layer="effective",
            target_class=parent,
            version=DICTIONARY_VERSION,
            dimension_id=dimension,
            original_label=label,
        )
        assert resolved.status == "resolved"
        assert resolved.canonical_label == label
        assert resolved.original_label == label


def test_approved_vocabulary_labels_are_mapped() -> None:
    path = _EVIDENCE / "rf001b-vocabulary.csv"
    assert path.is_file()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert OPT_LABELS_SHA256
    for row in rows:
        for label in (row["input_label"], row["proposed_local_label"], row["alias"]):
            if label:
                assert observed_label_status(label) == "mapped"
    assert len(LOCAL_OTHER_PROTEIN_LABELS) == 57


def test_research_proposals_outside_vocabulary_stay_hold() -> None:
    held: set[str] = set()
    for path in sorted(_EVIDENCE.glob("rf*-review.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if not rows:
            continue
        for row in rows:
            for column, value in row.items():
                if "subclass" not in column and "label" not in column:
                    continue
                text = (value or "").strip()
                if not text or text.startswith("["):
                    continue
                if observed_label_status(text) == "hold":
                    held.add(text)
    assert held
    assert (
        "TEAD (transcriptional enhanced associate domain) transcription factors"
        not in held
    )
    codes = {item.code for item in EXCEPTION_REGISTRY}
    assert "research_proposal_outside_vocabulary" in codes


def test_missing_owner_registry_and_appendix_stay_blocked() -> None:
    manifest = json.loads(
        (
            _ROOT / "configs/reference/iuphar/reviewed-subclasses/v1/manifest.json"
        ).read_text(encoding="utf-8")
    )
    assert manifest["status"] == "EXTERNAL_INPUT_REQUIRED"
    assert manifest["composition"]["Other Protein Target"] == 501
    assert manifest["total"] == 979
    report = verify_registry()
    assert report["status"] == "BLOCKED"
    assert report["A"] == "BLOCKED"
    codes = {item.code: item.status for item in EXCEPTION_REGISTRY}
    assert codes["owner_registry_979_absent"] == "BLOCKED"
    assert codes["appendix_a_absent"] == "BLOCKED"
    assert codes["live_gold_v13_absent"] == "BLOCKED"
    owner_csv = list(_ROOT.glob("**/*979*.csv"))
    assert owner_csv == []
