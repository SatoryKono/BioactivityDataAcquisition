"""Check three independently acquired rev.04 builds, preserving each diff report."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    """Collect full-frame reports without changing reference or candidate images."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidates", nargs=3, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--profile", required=True)
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    reference = folder / "reference"
    dirs = {path.resolve() for path in args.candidates}
    if len(dirs) != 3 or reference.resolve() in dirs:
        parser.error(
            "Supply three distinct candidate folders outside the reference folder"
        )
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"commit": args.commit, "profile": args.profile, "runs": []}
    passed = True
    for index, path in enumerate(args.candidates, 1):
        run = subprocess.run(
            [sys.executable, str(folder / "compare_png.py"), str(reference), str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        passed = passed and run.returncode == 0
        output = args.output / f"run-{index}.json"
        output.write_text(
            run.stdout or json.dumps({"status": "BLOCKED"}), encoding="utf-8"
        )
        report["runs"].append(
            {"id": index, "code": run.returncode, "report": output.name}
        )
        if run.stderr:
            sys.stderr.write(run.stderr)
    report["status"] = "PASS" if passed else "BLOCKED_OR_DIFFERENT"
    (args.output / "summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
