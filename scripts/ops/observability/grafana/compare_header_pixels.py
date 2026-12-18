"""Strict pixel comparison of independently captured Grafana header PNGs.

No resizing, masks, tolerance, or baseline generation. Missing evidence fails.
Run: python -m scripts.ops.observability.grafana.compare_header_pixels MANIFEST
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageChops

DASHBOARDS = ("run-explorer", "replay-readiness", "run-overview", "data-quality", "incident-workspace")
PROFILES = ("native", "adaptive")
THEMES = ("dark", "light")
WIDTHS = (1280, 1440, 1920, 2560)
ZOOMS = (100, 125, 150, 200)


def compare(reference: Path, actual: Path) -> dict[str, object]:
    with Image.open(reference) as ref, Image.open(actual) as got:
        if ref.format != "PNG" or got.format != "PNG":
            raise ValueError("Both captures must be PNG")
        if ref.size != got.size:
            return {"pass": False, "reference_size": ref.size, "actual_size": got.size}
        diff = ImageChops.difference(ref.convert("RGBA"), got.convert("RGBA"))
        changed = sum(any(pixel) for pixel in diff.getdata())
        return {"pass": changed == 0, "changed_pixels": changed,
                "total_pixels": ref.width * ref.height}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    expected = {(d, p, t, w, z) for d in DASHBOARDS for p in PROFILES
                for t in THEMES for w in WIDTHS for z in ZOOMS}
    seen = set()
    results = []
    for row in manifest["captures"]:
        key = tuple(row[k] for k in ("dashboard", "profile", "theme", "width", "zoom"))
        if key in seen or key not in expected:
            raise ValueError(f"Duplicate or unexpected capture: {key}")
        seen.add(key)
        ref = (args.manifest.parent / row["reference"]).resolve()
        actual = (args.manifest.parent / row["actual"]).resolve()
        if ref == actual:
            raise ValueError("Reference and actual must be independent files")
        try:
            result = compare(ref, actual)
        except (OSError, ValueError) as exc:
            result = {"pass": False, "error": str(exc)}
        results.append({"case": key, **result})
    missing = sorted(expected - seen)
    passed = not missing and all(row["pass"] for row in results)
    print(json.dumps({"pass": passed, "missing": missing, "results": results}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
