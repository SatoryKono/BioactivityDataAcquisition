"""Produce reviewable Native/Adaptive destinations from dashboard source JSON."""

import argparse
import csv
import json
import sys
from pathlib import Path


def inventory(source: Path, profile: str) -> list[list[str]]:
    """Identify rows and panels by their UID plus numeric ID, including collapsed rows."""
    rows = []
    paths = [*source.glob("bioetl-*.json"), *(source / "service").glob("*.json")]
    for path in sorted(paths):
        document = json.loads(path.read_text(encoding="utf-8"))
        uid = document["uid"]
        for panel in document["panels"]:
            for item in [panel, *panel.get("panels", [])]:
                panel_id = str(item["id"])
                parent = str(panel["id"]) if panel is not item else ""
                url = f"/d/{uid}/"
                if item["type"] != "row":
                    url += f"?viewPanel={panel_id}"
                rows.append([profile, uid, panel_id, item["type"], parent, url])
    return sorted(rows)


def main() -> None:
    """Write an inventory or fail on drift from the seven full models."""
    parser = argparse.ArgumentParser()
    parser.add_argument("native", type=Path)
    parser.add_argument("adaptive", type=Path)
    args = parser.parse_args()
    output = csv.writer(sys.stdout, lineterminator="\n")
    output.writerow(["profile", "uid", "id", "type", "parentRow", "nativePath"])
    for profile, source in (("Native", args.native), ("Adaptive", args.adaptive)):
        rows = inventory(source, profile)
        if (
            len({r[1] for r in rows}) != 7
            or len(rows) != 172
            or len({(r[1], r[2]) for r in rows}) != 172
        ):
            raise ValueError(
                f"Review {profile} dashboard inventory before replacing destinations"
            )
        output.writerows(rows)


if __name__ == "__main__":
    main()
