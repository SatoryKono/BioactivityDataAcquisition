"""Publication boundaries for the offline Stream C registry generator."""

import hashlib
from pathlib import Path

import pytest

from scripts.engineering.qa import report_target_class_stream_c_audit as report

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("key", [None, "missing", "empty", "no_id", "duplicate"])
def test_missing_or_invalid_registry_blocks_all_writes(
    tmp_path: Path, key: str | None
) -> None:
    out = tmp_path / "out"
    args = ["--scope", "c2", "--scope", "coverage", "--out-dir", str(out)]
    if key is not None:
        approvals = tmp_path / "review.csv"
        if key != "missing":
            rows = {"empty": "", "no_id": ",Kinase\n", "duplicate": "X,A\nX,B\n"}
            approvals.write_text("target_id,approved\n" + rows[key], encoding="utf8")
        args.extend(["--approvals", str(approvals)])
    assert report.main(args) != 0
    assert not out.exists()


def test_unrelated_approvals_do_not_inflate_the_residual(tmp_path: Path) -> None:
    key = tmp_path / "unrelated.csv"
    key.write_text("target_id,approved\nOUTSIDE,Kinase\n", encoding="utf8")
    result = report.build_coverage_registry(report.EVIDENCE_RELATIVE, approvals=key)
    assert result["status"] == "BLOCKED"
    assert "outside" in result["reason"]


def test_absent_gold_preserves_previous_registry(tmp_path: Path) -> None:
    prior = tmp_path / "rf006a-class-conflict-registry.json"
    prior.write_bytes(b"original")
    assert report.main(["--scope", "c1", "--out-dir", str(tmp_path)]) != 0
    assert prior.read_bytes() == b"original"


def test_serialization_has_stable_utf8_and_lf(tmp_path: Path) -> None:
    path = tmp_path / "registry.json"
    report._write_json(path, {"label": "β"})
    assert path.read_bytes() == '{\n  "label": "β"\n}\n'.encode()


def test_approval_ids_and_digest_share_one_snapshot(tmp_path: Path) -> None:
    data = b"target_id,approved\nX,Kinase\nY,\n"
    key = tmp_path / "key.csv"
    key.write_bytes(data)
    assert report._approval_registry(key) == ({"X"}, hashlib.sha256(data).hexdigest())
