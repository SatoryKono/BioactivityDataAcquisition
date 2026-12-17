"""Check three independently acquired rev.04 builds, preserving each diff report."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path
from uuid import UUID


def capture_receipt(
    folder: Path, spec: dict[str, object], commit: str, profile: str, clock: str
) -> dict[str, object]:
    """Validate the recorded build, environment and digests of the captured frames."""
    receipt = json.loads((folder / "capture-receipt.json").read_text("utf-8"))
    if not isinstance(receipt, dict):
        raise ValueError("capture receipt must be an object")
    role = None if profile == "offline-reference" else "Viewer"
    expected = {
        "commit": commit,
        "profile": profile,
        "fixtureSha256": spec["sha256"],
        "browser": spec["chromium"],
        "locale": spec["locale"],
        "timezone": spec["timezone"],
        "clock": clock,
        "intendedRole": "Viewer",
        "authenticatedRole": role,
    }
    if profile == "offline-reference":
        expected["fixedFont"] = "DejaVu Sans Mono"
        if receipt.get("platform") == "linux":
            config = Path(__file__).with_name("fontconfig-rev04.conf")
            expected["fontconfigSha256"] = sha256(config.read_bytes()).hexdigest()
            expected["fixedFontSha256"] = (
                "54bf827eb99404e8f430c330ad30f063334f637eba0109b6a18d4f566a8e9dd8"
            )
    for key, value in expected.items():
        if key not in receipt or receipt[key] != value:
            raise ValueError(f"capture receipt has unexpected {key}")
    for key in (
        "platform",
        "osRelease",
        "architecture",
        "browserSha256",
        "assets",
        "clock",
    ):
        if not receipt.get(key):
            raise ValueError(f"capture receipt has no {key}")
    if not re.fullmatch("[a-f0-9]{64}", receipt["browserSha256"]):
        raise ValueError("capture receipt browser SHA-256 is invalid")
    if not isinstance(receipt["session"], str):
        raise ValueError("capture session must be a UUID string")
    receipt["session"] = str(UUID(receipt["session"]))
    _validate_frames(folder, spec, receipt["frames"])
    return receipt


def _validate_frames(folder: Path, spec: dict[str, object], frames: object) -> None:
    """Validate the frame inventory before reading any image data."""
    frame_spec = spec["frames"]
    if (
        not isinstance(frame_spec, dict)
        or not isinstance(frames, dict)
        or frames.keys() != frame_spec.keys()
    ):
        raise ValueError("capture receipt frame inventory differs")
    for name, frame in frames.items():
        if not isinstance(frame, dict):
            raise ValueError(f"{name}: capture settings must be an object")
        expected_frame = frame_spec[name]
        if (
            frame["route"] != expected_frame["route"]
            or frame["light"] != (expected_frame["theme"] == "light")
            or [frame["width"], frame["height"]] != spec["viewport"]
            or frame["zoom"] != 1
            or frame["dpr"] != spec["deviceScaleFactor"]
            or frame["expanded"] != (True if expected_frame["expanded"] else None)
        ):
            raise ValueError(f"{name}: capture settings differ")
        if sha256((folder / name).read_bytes()).hexdigest() != frame["sha256"]:
            raise ValueError(f"{name}: candidate SHA-256 differs from receipt")


def main() -> int:
    """Collect full-frame reports without changing reference or candidate images."""
    from compare_png import compare

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidates", nargs=3, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument(
        "--profile", choices=("offline-reference", "native", "adaptive"), required=True
    )
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{40}", args.commit):
        parser.error("The commit must be a full Git SHA")
    folder = Path(__file__).resolve().parent
    reference = folder / "reference"
    dirs = {path.resolve() for path in args.candidates}
    if len(dirs) != 3 or reference.resolve() in dirs:
        parser.error(
            "Supply three distinct candidate folders outside the reference folder"
        )
    if any(args.output.resolve().is_relative_to(path) for path in {*dirs, reference}):
        parser.error("Report output must be outside the image inputs")
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    spec = json.loads((folder / "capture.json").read_text("utf-8"))
    scenario = json.loads((folder / "scenarios/rev04.json").read_text("utf-8"))
    if len(manifest) != 38 or manifest != {
        name: frame["sha256"] for name, frame in spec["frames"].items()
    }:
        parser.error("The reference inventory conflicts with capture.json")
    runs = []
    sessions: set[str] = set()
    environment = None
    for index, path in enumerate(args.candidates, 1):
        problems = []
        try:
            receipt = capture_receipt(
                path, spec, args.commit, args.profile, scenario["now"]
            )
            session = str(receipt["session"])
            if session in sessions:
                problems.append("capture session reused")
            sessions.add(session)
            current = tuple(
                receipt[key]
                for key in (
                    "browserSha256",
                    "chromiumArgs",
                    "platform",
                    "osRelease",
                    "architecture",
                    "assets",
                    "clock",
                )
            )
            if environment is None:
                environment = current
            elif current != environment:
                problems.append("capture environment differs")
        except (ValueError, KeyError, TypeError, OSError) as exc:
            problems.append(str(exc))
        results = compare(
            reference, path, manifest, args.output / f"differences-{index}"
        )
        report = args.output / f"run-{index}.json"
        report.write_text(
            json.dumps({"provenanceIssues": problems, "frames": results}, indent=2),
            encoding="utf-8",
        )
        runs.append(
            {
                "id": index,
                "report": report.name,
                "provenanceIssues": problems,
                "passed": sum(row["status"] == "PASS" for row in results.values()),
                "frames": len(results),
            }
        )
    passed = all(
        not run["provenanceIssues"] and run["passed"] == run["frames"] == 38
        for run in runs
    )
    summary = {
        "commit": args.commit,
        "profile": args.profile,
        "runs": runs,
        "comparisons": sum(run["frames"] for run in runs),
        "passed": sum(run["passed"] for run in runs),
        "status": "PASS" if passed else "BLOCKED_OR_DIFFERENT",
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
