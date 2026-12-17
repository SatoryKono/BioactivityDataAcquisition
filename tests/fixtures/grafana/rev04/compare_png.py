"""Check complete RGBA frames against the reviewed rev.04 manifest."""

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path


def check(reference: Path, candidate: Path) -> dict[str, object]:
    """Return the differing pixel count and bounding box, including alpha."""
    from PIL import Image, ImageChops

    if not candidate.is_file():
        return {"status": "MISSING"}
    with Image.open(reference) as expected, Image.open(candidate) as actual:
        if expected.size != actual.size:
            return {"status": "SIZE", "expected": expected.size, "actual": actual.size}
        delta = ImageChops.difference(expected.convert("RGBA"), actual.convert("RGBA"))
    mask = delta.getchannel(0)
    for channel in range(1, 4):
        mask = ImageChops.lighter(mask, delta.getchannel(channel))
    count = delta.width * delta.height - mask.histogram()[0]
    return {
        "status": "FAIL" if count else "PASS",
        "pixels": count,
        "bbox": mask.getbbox(),
    }


def main() -> int:
    """Require exactly 38 known references with matching candidate images."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    spec = json.loads(Path(__file__).with_name("manifest.json").read_text("utf-8"))
    results = {}
    for name, digest in spec.items():
        source = args.reference / name
        if not source.is_file() or sha256(source.read_bytes()).hexdigest() != digest:
            results[name] = {"status": "BLOCKED"}
        else:
            results[name] = check(source, args.candidate / name)
    for path in args.candidate.glob("*.png"):
        if path.name not in spec:
            results[path.name] = {"status": "EXTRA"}
    json.dump(results, sys.stdout, indent=2)
    return int(
        len(results) != 38 or any(row["status"] != "PASS" for row in results.values())
    )


if __name__ == "__main__":
    raise SystemExit(main())
