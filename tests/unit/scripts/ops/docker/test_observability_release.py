"""Contract of the read-only local observability delivery preflight."""

import hashlib
import json
from pathlib import Path

import pytest
from scripts.ops.runtime.docker import _observability_release as release
from scripts.ops.runtime.docker import docker_runtime_preflight as preflight

pytestmark = pytest.mark.unit


def test_release_models_are_complete_and_repeatable():
    result = release._models(release.ROOT)
    assert [len(result[k]) for k in release.MODELS] == [7, 7, 5]
    assert result == release._models(release.ROOT)
    assert "rpfmFFz7z" not in result["dashboards"]


def test_replacement_module_under_same_version_is_rejected(tmp_path):
    base = tmp_path / release.SELECTOR
    base.mkdir(parents=True)
    p = base / "module.js"
    p.write_bytes(b"old")
    (base / "plugin.json").write_text('{"info":{"version":"1.1.15"}}')
    (tmp_path / "entry.ts").write_bytes(b"entry")
    proof = {
        "inputs_sha256_lf": {"entry.ts": hashlib.sha256(b"entry").hexdigest()},
        "outputs_sha256": {"module.js": hashlib.sha256(b"current").hexdigest()},
    }
    (base / "build-provenance.json").write_text(json.dumps(proof))
    with pytest.raises(ValueError, match="output drift"):
        release._check_bundle(tmp_path)
    p.write_bytes(b"current")
    release._check_bundle(tmp_path)


def test_rejects_old_image_even_with_expected_tag():
    image_id = "sha256:" + "a" * 64
    revision = "b" * 40
    info = {
        "Id": image_id,
        "Config": {"Labels": {"org.opencontainers.image.revision": "old"}},
        "RepoDigests": ["prom/prometheus@" + image_id],
    }
    with pytest.raises(ValueError, match="revision drift"):
        release._verify_image("bioetl", info, "local:latest", revision)
    with pytest.raises(ValueError, match="Image drift"):
        release._verify_image(
            "prometheus", info, "prom/prometheus@sha256:" + "f" * 64, revision
        )
    assert (
        release._verify_image("prometheus", info, info["RepoDigests"][0], revision)
        == image_id
    )


def test_foreign_rule_directory_is_rejected_and_state_paths_stay_private(
    tmp_path: Path,
):
    root = tmp_path / "candidate"
    root.mkdir()
    other = tmp_path / "foreign"
    other.mkdir()
    target = "/etc/prometheus/rules"
    external = {
        "type": "bind",
        "target": target,
        "source": str(other),
        "read_only": True,
    }
    with pytest.raises(ValueError, match="Foreign"):
        release._binds(root, {"volumes": [external]}, {})
    reports = "/app/reports"
    external["target"] = reports
    receipt = release._binds(root, {"volumes": [external]}, {reports: other})
    assert str(other) not in str(receipt) and receipt[reports].startswith("external:")
    external["read_only"] = False
    with pytest.raises(ValueError, match="external state"):
        release._binds(root, {"volumes": [external]}, {reports: other})


def test_read_only_preflight_never_accepts_drift_or_swallows_missing_inputs(
    monkeypatch, tmp_path
):
    import sys

    args = [
        "preflight",
        "release",
        "--data",
        "data",
        "--reports",
        "reports",
        "--app-image",
        "local:current",
        "--profile",
        "dashboards-adaptive",
        "--check",
        "release.json",
    ]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "build", lambda *_: {"revision": "abc"})
    assert preflight.main() == 2
    p = tmp_path / "release.json"
    p.write_text('{"revision":"stale"}')
    assert preflight.main() == 2
    p.write_text('{"revision":"abc"}')
    assert preflight.main() == 0


def test_docker_receipt_excludes_environment_and_checks_volume_identity(monkeypatch):
    digest = "sha256:" + "a" * 64
    ref = "prom/prometheus@" + digest
    cfg = {
        "services": {
            "prometheus": {
                "image": ref,
                "environment": {"UNRELATED": "private-value"},
                "volumes": [
                    {"type": "volume", "target": "/prometheus", "source": "tsdb"}
                ],
            }
        },
        "volumes": {"tsdb": {"name": "dev_tsdb"}},
    }

    def run(*args, **kwargs):
        if args[1] == "compose":
            return json.dumps(cfg)
        return json.dumps([{"Id": digest, "RepoDigests": [ref]}])

    monkeypatch.setattr(release, "_run", run)
    first = release._stack(
        "testing.yml", {"OBS_RELEASE_REVISION": "a" * 40}, {}, "local"
    )
    assert "private-value" not in json.dumps(first)
    assert first["prometheus"]["volumes"]["/prometheus"] == "dev_tsdb"
    cfg["volumes"]["tsdb"]["name"] = "other_tsdb"
    second = release._stack(
        "testing.yml", {"OBS_RELEASE_REVISION": "a" * 40}, {}, "local"
    )
    assert first != second
