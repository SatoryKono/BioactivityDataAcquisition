"""Check complete RGBA frames against the reviewed rev.04 manifest."""

from __future__ import annotations

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path


def check(
    reference: Path, candidate: Path, diff_file: Path | None = None
) -> dict[str, object]:
    """Return the differing pixel count and half-open bounding box, including alpha."""
    if not candidate.is_file():
        return {"status": "MISSING"}
    from PIL import Image, ImageChops, UnidentifiedImageError

    try:
        with Image.open(reference) as expected, Image.open(candidate) as actual:
            if expected.size != actual.size:
                return {
                    "status": "SIZE",
                    "expected": expected.size,
                    "actual": actual.size,
                }
            delta = ImageChops.difference(
                expected.convert("RGBA"), actual.convert("RGBA")
            )
    except (UnidentifiedImageError, OSError):
        return {"status": "UNREADABLE"}

    changes = delta.getchannel(0)
    for channel in range(1, 4):
        changes = ImageChops.lighter(changes, delta.getchannel(channel))
    count = delta.width * delta.height - changes.histogram()[0]
    result: dict[str, object] = {
        "status": "FAIL" if count else "PASS",
        "pixels": count,
        "bbox": changes.getbbox(),
    }
    if count and diff_file is not None:
        diff_file.parent.mkdir(parents=True, exist_ok=True)
        # White marks any RGBA difference; keep the full frame size.
        changes.point([0] + [255] * 255).save(diff_file)
        result["difference"] = diff_file.name
    return result


def compare(
    reference: Path,
    candidate: Path,
    manifest: dict[str, str],
    differences: Path | None,
) -> dict[str, dict[str, object]]:
    """Check the manifest, reference integrity and the exact candidate inventory."""
    results: dict[str, dict[str, object]] = {}
    for name, digest in manifest.items():
        source = reference / name
        if not source.is_file():
            results[name] = {"status": "BLOCKED", "reason": "reference missing"}
        elif sha256(source.read_bytes()).hexdigest() != digest:
            results[name] = {
                "status": "BLOCKED",
                "reason": "reference SHA-256 differs",
            }
        else:
            diff_file = differences / name if differences is not None else None
            results[name] = check(source, candidate / name, diff_file)
    for path in candidate.glob("*.png"):
        if path.name not in manifest:
            results[path.name] = {"status": "EXTRA"}
    return results


def main() -> int:
    """Require exactly 38 known references with matching candidate images."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--differences", type=Path)
    args = parser.parse_args()
    spec = json.loads(Path(__file__).with_name("manifest.json").read_text("utf-8"))
    if args.differences is not None and any(
        args.differences.resolve().is_relative_to(directory.resolve())
        for directory in (args.reference, args.candidate)
    ):
        parser.error("Difference output must be separate from image inputs")
    results = compare(args.reference, args.candidate, spec, args.differences)
    json.dump(results, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return int(
        len(results) != 38 or any(row["status"] != "PASS" for row in results.values())
    )


if __name__ == "__main__":
    raise SystemExit(main())
