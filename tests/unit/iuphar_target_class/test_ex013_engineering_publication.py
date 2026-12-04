"""EX-013 shadow evidence must not seal or replace a released profile."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.engineering.qa import iuphar_ex013_self_qualify as producer

pytestmark = pytest.mark.unit


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def test_another_run_preserves_the_first_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(producer, "LOCAL_ROOT", tmp_path)
    parent = tmp_path / "ex013"
    first = producer._prepare_work(parent)
    receipt = first / "receipt.json"
    receipt.write_bytes(b'{"bounded":true}')
    second = producer._prepare_work(parent)
    assert first != second
    assert receipt.read_bytes() == b'{"bounded":true}'
    assert not (second / receipt.name).exists()


def test_publish_engineering_evidence_does_not_seal_or_replace(
    tmp_path: Path,
) -> None:
    source = tmp_path / "metrics.json"
    source.write_bytes(b'{"bounded":true}')
    acceptance = tmp_path / "input.json"
    acceptance.write_text(
        json.dumps(
            {
                "status": "PASS",
                "biological_accuracy_accepted": False,
                "artifact_references": [
                    {
                        "kind": "metrics.json",
                        "immutable_uri": source.as_uri(),
                        "sha256": _sha(source.read_bytes()),
                    },
                ],
            },
        ),
        encoding="utf-8",
    )
    passport = b'{"pytest_nodes_executed":false}'

    def publish() -> tuple[Path, str]:
        return producer._publish_engineering_evidence(
            work=tmp_path,
            snapshot_sha256="b" * 64,
            acceptance_path=acceptance,
            pipeline_run_id="bounded-shadow",
            passport_evidence_bytes=passport,
            passport_evidence_sha256=_sha(passport),
        )

    final, digest = publish()
    raw = (final / "acceptance.json").read_bytes()
    saved = json.loads(raw)
    assert digest == _sha(raw)
    assert saved["status"] == "ENGINEERING_ONLY"
    assert saved["bounded_integration_status"] == "PASS"
    assert saved["artifact"] == "bioetl_iuphar_ex013_bounded_shadow_receipt"
    assert saved["engineering_evidence_only"] is True
    assert saved["final_profile_sealed"] is False
    assert not (tmp_path / "profile.json").exists()
    assert not (tmp_path / "seal-current.json").exists()
    uri = saved["artifact_references"][0]["immutable_uri"]
    assert uri.startswith("file:proofs/")
    assert (final / uri.removeprefix("file:")).read_bytes() == source.read_bytes()
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        publish()
    assert (final / "acceptance.json").read_bytes() == raw


def test_windows_overlay_falls_back_without_symlink_privilege(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class MissingSymlinkPrivilege(OSError):
        winerror = 1314

    def missing_privilege(*_args: object, **_kwargs: object) -> None:
        raise MissingSymlinkPrivilege("missing symlink privilege")

    monkeypatch.setattr(Path, "symlink_to", missing_privilege)
    config = tmp_path / "config"
    config.mkdir()
    (config / "entity.yaml").write_bytes(b"mode: shadow")
    producer._copy_or_link_config(config, tmp_path / "overlay")
    assert (tmp_path / "overlay/entity.yaml").read_bytes() == b"mode: shadow"
    producer._copy_or_link_config(config / "entity.yaml", tmp_path / "entity.yaml")
    assert (tmp_path / "entity.yaml").read_bytes() == b"mode: shadow"
