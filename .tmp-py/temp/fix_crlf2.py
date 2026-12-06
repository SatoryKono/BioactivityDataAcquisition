"""Convert worktree generated files to LF."""

from pathlib import Path

ROOT = Path("D:/github/BioactivityDataAcquisition")
files = [
    "docs/02-architecture/generated/module-dependency-map.json",
    "docs/02-architecture/generated/module-dependency-map.md",
    "reports/quality/dead-code-inventory.json",
    "reports/quality/dead-code-inventory.md",
    "reports/quality/module-coverage-inventory.json",
    "configs/quality/external_resource_inventory_pr13730_ci_remediation_review.json",
]
for rel in files:
    p = ROOT / rel
    data = p.read_bytes()
    if b"\r\n" in data:
        p.write_bytes(data.replace(b"\r\n", b"\n"))
        print("LF:", rel)
    else:
        print("already LF:", rel)
