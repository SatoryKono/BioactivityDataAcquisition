"""Guard the complete offline Grafana baseline before visual comparison."""

import json
import struct
from hashlib import sha256
from pathlib import Path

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
