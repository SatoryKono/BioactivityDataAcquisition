"""Replay the actual frozen #13802 evidence and exercise failure boundaries."""

import gzip
import json
import shutil
from pathlib import Path

import pytest

from iuphar_target_class import gold_qualification_reconciliation as audit

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def inputs():
    subjects = audit.DATA / "gold-qualification"
    return (
        {i: subjects / str(i) for i in audit.SUBJECT_SHA256},
        audit.DATA / "gold-cohort-v21",
        subjects / "independent" / "blind-review.json.gz",
    )


@pytest.fixture(scope="module")
def release(inputs):
    return audit.reconcile_subjects(*inputs)


def test_release_exact_and_sorted(inputs, release):
    subjects, cohort, blind = inputs
    assert release == audit.reconcile_subjects(
        dict(reversed(subjects.items())), cohort, blind
    )
    assert release == {name: (blind.parent / name).read_bytes() for name in release}
    approvals = json.loads(release["approvals.json"])["approved"]
    ids = [r["target_id"] for r in approvals]
    assert ids == sorted(set(ids))
    assert all(set(r) == set(audit.APPROVAL_FIELDS) for r in approvals)
    ledger = list(map(json.loads, release["adjudication.jsonl"].splitlines()))
    assert len(ledger) == len({r["target_id"] for r in ledger}) == 329
    score = json.loads(release["qualification.json"])
    assert score["assessment"] == {
        "agree": 325,
        "disagree": 2,
        "insufficient_evidence": 2,
    }
    assert score["qualified"] == len(approvals) == 323 and score["held"] == 6
    assert score["approvals_sha256"] == audit.digest(release["approvals.json"])
    assert 323 >= score["minimum_needed"] == 308
    assert {r["target_id"] for r in ledger if r["status"] == "hold"}.isdisjoint(ids)


def test_checks_actual_frozen_bytes(inputs, tmp_path):
    subjects, cohort, blind = inputs
    changed = tmp_path / blind.name
    changed.write_bytes(
        gzip.compress(gzip.decompress(blind.read_bytes()) + b"\n", mtime=0)
    )
    with pytest.raises(ValueError, match="frozen review"):
        audit.reconcile_subjects(subjects, cohort, changed)


def test_missing_subject_and_untrusted_self_hash(inputs, tmp_path):
    subjects, cohort, blind = inputs
    with pytest.raises(ValueError, match="exactly four"):
        audit.reconcile_subjects(dict(list(subjects.items())[1:]), cohort, blind)
    folder = tmp_path / "13798"
    shutil.copytree(subjects[13798], folder)
    changed = (folder / "decisions.jsonl").read_bytes() + b"\n"
    (folder / "decisions.jsonl").write_bytes(changed)
    with pytest.raises(ValueError, match=r"decisions\.jsonl: SHA"):
        audit._subject(folder, 13798)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    manifest["sha256"]["decisions.jsonl"] = audit.digest(changed)
    (folder / "manifest.json").write_bytes(audit.canonical_json_bytes(manifest))
    with pytest.raises(ValueError, match=r"manifest\.json: SHA"):
        audit._subject(folder, 13798)


def test_duplicate_and_below_minimum(inputs, monkeypatch):
    with pytest.raises(ValueError, match="duplicate"):
        audit.indexed([{"target_id": "X"}, {"target_id": "X"}], "test")
    monkeypatch.setattr(audit, "MINIMUM", 324)
    with pytest.raises(ValueError, match="323 qualified, 324 required"):
        audit.reconcile_subjects(*inputs)


@pytest.mark.parametrize(
    "key,value",
    [
        ("accession", "OTHER"),
        ("taxon", "0"),
        ("component_id", "0"),
        ("source_evidence", "unrelated primary assertion"),
        ("review_sha256", "0" * 64),
        ("reference", "https://example.invalid"),
        ("input_sha256", "a" * 64),
        ("independent_class", "unverified"),
        ("rule_id", "other_rule"),
    ],
)
def test_row_substitution(inputs, key, value):
    subjects, cohort, blind = inputs
    rows, observations = audit._subject(subjects[13798], 13798)
    tid = next(t for t, row in rows.items() if row["status"] == "qualified")
    sources = audit.indexed(audit._rows((cohort / "source.jsonl").read_bytes()), "s")
    candidates = audit.indexed(
        audit._rows((cohort / "candidates.jsonl").read_bytes()), "c"
    )
    reviews = audit.indexed(json.loads(gzip.decompress(blind.read_bytes())), "r")
    with pytest.raises(ValueError, match=tid):
        audit._adjudicate(
            13798,
            {**rows[tid], key: value},
            observations[tid],
            candidates[tid],
            sources[tid],
            reviews[tid],
        )


def test_archive_and_candidate_bytes_are_bound(inputs, tmp_path):
    subjects, cohort, blind = inputs
    for name in (blind.name, "blind-input.json.gz"):
        shutil.copyfile(blind.parent / name, tmp_path / name)
    (tmp_path / "provider-snapshots.zip").write_bytes(b"replacement")
    with pytest.raises(ValueError, match=r"provider-snapshots\.zip: SHA"):
        audit.load_reviews(tmp_path / blind.name)
    (tmp_path / "candidates.jsonl").write_bytes(
        (cohort / "candidates.jsonl").read_bytes() + b"\n"
    )
    with pytest.raises(ValueError, match=r"candidates\.jsonl: SHA"):
        audit.reconcile_subjects(subjects, tmp_path, blind)


def test_cli_readback_and_export(inputs, release, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subjects, cohort, blind = inputs
    args = [
        "--subjects",
        str(subjects[13798].parent),
        "--cohort",
        str(cohort),
        "--review",
        str(blind.parent),
    ]
    assert audit.main(args) == 0
    out = tmp_path / "release"
    assert audit.main([*args, "--export", "release"]) == 0
    assert {f.name: f.read_bytes() for f in out.iterdir()} == release
    with pytest.raises(FileExistsError):
        audit.export_new(out, release)
    empty = tmp_path / "existing"
    empty.mkdir()
    with pytest.raises(FileExistsError):
        audit.export_new(empty, release)
    assert list(empty.iterdir()) == []


def test_interrupted_export_never_publishes(release, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write = Path.write_bytes

    def fail_on_approvals(self, data):
        if self.name == "approvals.json":
            raise OSError("simulated interrupted write")
        return write(self, data)

    monkeypatch.setattr(Path, "write_bytes", fail_on_approvals)
    with pytest.raises(OSError, match="interrupted write"):
        audit.export_new(tmp_path / "release", release)
    assert list(tmp_path.iterdir()) == []


def test_competing_export_does_not_replace_empty_destination(
    release, tmp_path, monkeypatch
):
    from iuphar_target_class import gold_qualification_export as export

    monkeypatch.chdir(tmp_path)
    publish = export._publish_new

    def compete(staging, destination):
        destination.mkdir()
        publish(staging, destination)

    monkeypatch.setattr(export, "_publish_new", compete)
    destination = tmp_path / "release"
    with pytest.raises(FileExistsError):
        audit.export_new(destination, release)
    assert list(destination.iterdir()) == []
    assert list(tmp_path.iterdir()) == [destination]


def test_export_rejects_destinations_outside_the_working_directory(
    release, tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(workspace)
    for destination in (workspace, other / "release"):
        with pytest.raises(ValueError, match="inside the working directory"):
            audit.export_new(destination, release)
    assert list(workspace.iterdir()) == []
    assert list(other.iterdir()) == []
