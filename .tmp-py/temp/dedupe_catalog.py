"""Remove byte-identical duplicate delegation entries from the inventory catalog."""

import json
from pathlib import Path

CATALOG = Path(
    "D:/github/BioactivityDataAcquisition/configs/quality/external_resource_inventory.json"
)
payload = json.loads(CATALOG.read_text(encoding="utf-8"))
entries = payload.get("delegations_and_exclusions", [])
print(f"before: {len(entries)}")
seen: set[str] = set()
kept: list = []
removed = 0
for entry in entries:
    key = json.dumps(entry, sort_keys=True)
    if key in seen:
        removed += 1
        continue
    seen.add(key)
    kept.append(entry)
payload["delegations_and_exclusions"] = kept
print(f"removed duplicates: {removed}, after: {len(kept)}")
assert removed == 2, f"expected exactly 2 duplicates, got {removed}"
CATALOG.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("catalog deduped")
