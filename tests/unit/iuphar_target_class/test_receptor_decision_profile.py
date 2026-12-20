"""Replay #14818 through the research profile without granting new assignments."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import pytest
from iuphar_target_class.receptor_decision_profile import (
    ReceptorDecisionProfile,
    connect_receptors,
    load_receptor_profile,
    verify_connection,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
REVIEW = ROOT / "reports/evidence/14818"
PACKET = ROOT / "reports/evidence/14819"


@pytest.fixture(scope="module")
def profile() -> ReceptorDecisionProfile:
    return load_receptor_profile(ROOT)


def test_portable_and_physical_replay(profile: ReceptorDecisionProfile) -> None:
    expected = json.loads((PACKET / "connection.json").read_bytes())
    assert verify_connection(ROOT) == expected
    if gold := os.environ.get("RF209_GOLD"):
        assert verify_connection(ROOT, Path(gold)) == expected
    assert (
        connect_receptors(profile, reversed(list(profile.reference.values())))
        == expected
    )
    config = (PACKET / "profile.json").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(config).hexdigest() == expected["profile_sha256"]
    assert expected["version"] == "TC-RF-209-research-v1"
    assert expected["checked_targets"] == len(profile.reference) == 176
    assert expected["unaccounted_ids"] == []
    assert expected["new_subclass_admissions"] == 0
    assert expected["production_admitted"] is False
    manifest = json.loads((REVIEW / "manifest.json").read_bytes())
    assert (
        expected["before_sha256"]
        == expected["after_sha256"]
        == manifest["evidence_lf_sha256"]["gold-slice.jsonl"]
    )
    assert expected["decisions"].keys() == profile.decisions.keys()
    assert expected["rejected_controls"].keys() == profile.controls.keys()
    assert expected["verdicts"] == {"SUPPORT": 29, "HOLD": 32, "REJECT": 29}


def test_only_supported_context_is_attached(profile: ReceptorDecisionProfile) -> None:
    assert Counter(r["cohort"] for r in profile.decisions.values()) == {
        "original": 20,
        "incoming": 21,
        "linked": 49,
    }
    counts = Counter[str]()
    for key, decision in profile.decisions.items():
        row = profile.reference[key]
        candidate = dict(row)
        result = profile.project(candidate)
        assert result.row == candidate == row
        assert result.source_ref == f"reports/evidence/14818/decisions.csv#{key}"
        assert result.class_gate == decision["class_gate"]
        assert result.role_verdict == decision["role_verdict"]
        assert "component_role_ref" not in result.row
        counts[result.role_verdict] += 1
        if result.role_verdict == "SUPPORT":
            assert result.supported_context is not None and not result.refusal_reason
            assert result.supported_context["role"] == decision["role"]
            assert (
                not {"proposed_parent", "proposed_subclass"}
                & result.supported_context.keys()
            )
            for name in (
                "source",
                "sections",
                "entry_version",
                "accession",
                "taxon",
                "component_id",
                "recognition",
                "complex_and_signal",
                "alternative_or_limit",
            ):
                assert (
                    result.supported_context[name] == decision[name] and decision[name]
                )
        else:
            assert result.supported_context is None
            assert (
                result.refusal_reason == decision["alternative_or_limit"]
                and result.refusal_reason
            )
        candidate["effective_subclasses"] = '["invented"]'
        assert result.row == row
    assert counts == {"SUPPORT": 29, "HOLD": 32, "REJECT": 29}


def test_official_conflicts_and_legacy_subgroups(
    profile: ReceptorDecisionProfile,
) -> None:
    conflicts = json.loads((REVIEW / "manifest.json").read_bytes())["official_conflict"]
    assert len(conflicts) == 15
    for key in conflicts:
        row = profile.reference[key]
        result = profile.project(row)
        assert result.class_gate == "OFFICIAL_CONFLICT"
        assert (
            result.row["effective_class"]
            == result.row["iuphar_class"]
            == "Other Protein Target"
        )
        assert result.row["effective_subclasses"] == '["Other protein targets"]'
        with pytest.raises(ValueError, match="unverified"):
            profile.project(dict(row, effective_class="Receptor"))
    rat = profile.reference["CHEMBL3875"]
    assert profile.project(rat).row["target_subgroup"] == "A"
    assert profile.project(rat).supported_context is None
    with pytest.raises(ValueError, match="unverified"):
        profile.project(dict(rat, target_subgroup=None))
    for key in ("CHEMBL5255", "CHEMBL1293266"):
        projected = profile.project(profile.reference[key])
        assert projected.row["target_subgroup"] is None
        assert projected.row["target_working_subclass"] == "Catalytic receptors"
        assert projected.supported_context is not None


def test_all_substitutions_fail_and_never_extend_the_review(
    profile: ReceptorDecisionProfile,
) -> None:
    assert Counter(r["batch"] for r in profile.controls.values()) == {
        "A20": 20,
        "RF005C_594": 44,
        "GPCR_42": 42,
    }
    assert len(profile.controls.keys() & profile.decisions.keys()) == 20
    for key, probe in profile.controls.items():
        row = profile.reference[key]
        assert row["effective_subclasses"] == "[]"
        profile.validate(row)
        label = (
            "Hydrolase" if key in profile.decisions else "G protein-coupled receptors"
        )
        assert probe["substitution"] == label
        with pytest.raises(ValueError, match="unverified"):
            profile.validate(dict(row, effective_subclasses=json.dumps([label])))
        with pytest.raises(ValueError, match="unverified"):
            profile.validate(dict(row, target_working_subclass=label))
        if key not in profile.decisions:
            with pytest.raises(ValueError, match="control-only"):
                profile.project(row)


def test_no_transfer_by_name_identity_or_scope(
    profile: ReceptorDecisionProfile,
) -> None:
    for key in profile.decisions:
        row = profile.reference[key]
        for name, value in (
            ("primary_component_id", 0),
            ("component_accessions", '["foreign"]'),
            ("component_descriptions", '["other form"]'),
            ("taxonomy_id", 0),
            ("target_class_profile_sha256", "other"),
            ("pref_name", "Nuclear receptor"),
            ("effective_subclasses", '["Nuclear hormone receptors"]'),
            ("iuphar_class", "foreign"),
            ("classification_evidence_refs", "{}"),
            ("target_subclass_evidence", "{}"),
            ("effective_source", "new"),
        ):
            with pytest.raises(ValueError, match="unverified"):
                profile.project(dict(row, **{name: value}))
        with pytest.raises(ValueError, match="unexpected"):
            profile.project(dict(row, component_role_ref="new"))
        with pytest.raises(ValueError, match="unexpected"):
            profile.project(dict(row, **{"chembl.target.effective_class": "Receptor"}))
        dropped = dict(row)
        del dropped["target_subgroup"]
        with pytest.raises(ValueError, match="missing"):
            profile.project(dropped)
    with pytest.raises(ValueError, match="outside"):
        profile.project({"target_id": "other"})


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("5139", "5742"),
        ("5742", "5139"),
        ("3308912", "6066239"),
        ("4105706", "4105907"),
        ("6066333", "4105907"),
        ("287", "4105907"),
        ("3745588", "4295675"),
        ("4295675", "3745588"),
        ("5919", "5255"),
    ],
)
def test_reject_ortholog_partner_and_alternative_accession(
    profile: ReceptorDecisionProfile, left: str, right: str
) -> None:
    row = profile.reference["CHEMBL" + left]
    partner = profile.reference["CHEMBL" + right]
    for field in (
        "component_accessions",
        "target_subclass_evidence",
        "classification_evidence_refs",
    ):
        assert row[field] != partner[field]
        with pytest.raises(ValueError, match="unverified"):
            profile.project(dict(row, **{field: partner[field]}))


def test_missing_duplicate_and_swapped_decisions(
    profile: ReceptorDecisionProfile,
) -> None:
    rows = list(profile.reference.values())
    with pytest.raises(ValueError, match="incomplete"):
        connect_receptors(profile, rows[:-1])
    with pytest.raises(ValueError, match="duplicate"):
        connect_receptors(profile, [*rows, rows[0]])
    left, right = profile.reference["CHEMBL5255"], profile.reference["CHEMBL5919"]
    swapped = {
        left["target_id"]: right["effective_subclasses"],
        right["target_id"]: left["effective_subclasses"],
    }
    with pytest.raises(ValueError, match="unverified"):
        connect_receptors(
            profile,
            [
                dict(
                    r,
                    effective_subclasses=swapped.get(
                        r["target_id"], r["effective_subclasses"]
                    ),
                )
                for r in rows
            ],
        )


@pytest.mark.parametrize(
    "path",
    [
        PACKET / "profile.json",
        REVIEW / "manifest.json",
        REVIEW / "decisions.csv",
        REVIEW / "controls.csv",
        REVIEW / "gold-slice.jsonl",
        REVIEW / "uniprot-index.json",
        REVIEW / "identity-history.json",
        ROOT / "reports/evidence/14782/decisions-979.csv",
    ],
)
def test_failure_on_untrusted_provenance(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = Path.read_bytes

    def altered(p: Path) -> bytes:
        return read(p) + (b" " if p == path else b"")

    monkeypatch.setattr(Path, "read_bytes", altered)
    with pytest.raises(ValueError, match="checksum"):
        load_receptor_profile(ROOT)
