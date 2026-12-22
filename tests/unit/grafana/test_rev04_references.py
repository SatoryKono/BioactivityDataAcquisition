"""Guard the complete offline Grafana baseline before visual comparison."""

import json
import runpy
import struct
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "grafana" / "rev04"


def test_capture_inputs() -> None:
    """Check pinned source, distinct navigation states and both default themes."""
    spec = json.loads((ROOT / "capture.json").read_text(encoding="utf-8"))
    source = (ROOT / spec["html"]).read_bytes()
    assert sha256(source).hexdigest() == spec["sha256"]
    assert b"SIL OPEN FONT LICENSE" in source
    assert b"DEMO" in source and b"Offline" in source
    frames = spec["frames"].values()
    states = {(f["route"], f["theme"], f["fullPage"]) for f in frames}
    assert len(states) == len(frames) == 38
    for number in range(1, 8):
        route = f"#{number}"
        assert (route, "dark", False) in states
        assert (route, "light", False) in states
        assert (route, "dark", True) in states


def test_reference_bytes_and_dimensions() -> None:
    """Reject missing, stale, additional or incorrectly sized frames."""
    spec = json.loads((ROOT / "capture.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    folder = ROOT / "reference"
    assert (
        manifest.keys()
        == spec["frames"].keys()
        == {p.name for p in folder.glob("*.png")}
    )
    for name, digest in manifest.items():
        frame = spec["frames"][name]
        content = (folder / name).read_bytes()
        assert sha256(content).hexdigest() == digest == frame["sha256"], name
        assert content.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack(">II", content[16:24]) == (frame["width"], frame["height"])
        assert frame["width"] == 1366
        assert frame["height"] >= 768 if frame["fullPage"] else frame["height"] == 768
        assert frame["role"] == "Viewer"


def test_compare_detects_one_changed_pixel_and_records_coordinates(
    tmp_path: Path,
) -> None:
    """Keep the entire frame and report the exact one-pixel box."""
    Image = pytest.importorskip("PIL.Image")

    check = runpy.run_path(str(ROOT / "compare_png.py"))["check"]
    expected, actual, difference = (
        tmp_path / f"{label}.png" for label in ("a", "b", "delta")
    )
    image = Image.new("RGBA", (4, 3), (22, 33, 44, 255))
    image.save(expected)
    image.putpixel((2, 1), (22, 33, 44, 254))
    image.save(actual)
    result = check(expected, actual, difference)
    assert result == {
        "status": "FAIL",
        "pixels": 1,
        "bbox": (2, 1, 3, 2),
        "difference": "delta.png",
    }
    with Image.open(difference) as rendered:
        assert rendered.size == (4, 3)
        assert rendered.getpixel((2, 1)) == 255


def test_compare_detects_size_missing_extra_and_hash_errors(tmp_path: Path) -> None:
    """Fail closed on missing inputs, unexpected frames or corrupt provenance."""
    Image = pytest.importorskip("PIL.Image")

    compare = runpy.run_path(str(ROOT / "compare_png.py"))["compare"]
    reference, candidate = (tmp_path / label for label in ("expected", "actual"))
    reference.mkdir()
    candidate.mkdir()
    correct = Image.new("RGBA", (3, 2))
    manifest: dict[str, str] = {}
    for name in ("size.png", "missing.png", "invalid.png"):
        expected = reference / name
        correct.save(expected)
        manifest[name] = sha256(expected.read_bytes()).hexdigest()
    manifest["invalid.png"] = "0" * 64
    manifest["absent.png"] = "1" * 64
    Image.new("RGBA", (4, 2)).save(candidate / "size.png")
    correct.save(candidate / "extra.png")
    results = compare(reference, candidate, manifest, None)
    assert results == {
        "size.png": {"status": "SIZE", "expected": (3, 2), "actual": (4, 2)},
        "missing.png": {"status": "MISSING"},
        "invalid.png": {"status": "BLOCKED", "reason": "reference SHA-256 differs"},
        "absent.png": {"status": "BLOCKED", "reason": "reference missing"},
        "extra.png": {"status": "EXTRA"},
    }


@pytest.mark.parametrize("script", ["compare_png.py", "verify_triplet.py"])
def test_fixture_scripts_import_without_site_packages(script: str) -> None:
    """Import the fixture as the CI collector does, without Pillow or sibling imports."""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import runpy, sys; runpy.run_path(sys.argv[1])",
            str(ROOT / script),
        ],
        check=True,
        timeout=30,
    )
    assert result.returncode == 0


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("frames", [], "frame inventory differs"),
        ("frames", {"image.png": None}, "capture settings must be an object"),
        ("session", 123, "session must be a UUID string"),
        ("fontconfigSha256", "0" * 64, "unexpected fontconfigSha256"),
        ("fixedFontSha256", "0" * 64, "unexpected fixedFontSha256"),
    ],
)
def test_linux_capture_rejects_invalid_provenance(
    tmp_path: Path, key: str, value: object, reason: str
) -> None:
    """Block invalid receipts before comparing any images."""
    validate = runpy.run_path(str(ROOT / "verify_triplet.py"))["capture_receipt"]
    spec = json.loads((ROOT / "capture.json").read_bytes())
    spec["frames"] = {"image.png": {}}
    receipt = {
        "commit": "a" * 40,
        "profile": "offline-reference",
        "fixtureSha256": spec["sha256"],
        "browser": spec["chromium"],
        "locale": spec["locale"],
        "timezone": spec["timezone"],
        "clock": "2026-12-16T23:05:00Z",
        "intendedRole": "Viewer",
        "authenticatedRole": None,
        "platform": "linux",
        "osRelease": "test",
        "architecture": "x64",
        "assets": "test",
        "session": "24fe9a61-64ef-425a-b790-837bc3afceca",
        "browserSha256": "a" * 64,
        "fixedFont": "DejaVu Sans Mono",
        "fixedFontSha256": "54bf827eb99404e8f430c330ad30f063334f637eba0109b6a18d4f566a8e9dd8",
        "fontconfigSha256": sha256(
            (ROOT / "fontconfig-rev04.conf").read_bytes()
        ).hexdigest(),
    }
    receipt[key] = value
    (tmp_path / "capture-receipt.json").write_text(json.dumps(receipt), encoding="utf8")
    with pytest.raises(ValueError, match=reason):
        validate(
            tmp_path, spec, receipt["commit"], receipt["profile"], receipt["clock"]
        )
