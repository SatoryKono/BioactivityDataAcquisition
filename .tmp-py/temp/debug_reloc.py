"""Debug which ref fails relocation."""

import json
import sys
from pathlib import Path

sys.path.insert(0, "D:/github/BioactivityDataAcquisition/scripts/engineering/qa")
sys.path.insert(0, "D:/github/BioactivityDataAcquisition")

import requalify_external_resource_inventory as R

ROOT = Path("D:/github/BioactivityDataAcquisition")
review = json.loads(
    (
        ROOT
        / "configs/quality/external_resource_inventory_pr13730_ci_remediation_review.json"
    ).read_text(encoding="utf-8")
)
catalog_ref = review["catalog_ref"]
source_ref = review["source_ref"]


def fake_snapshot(commit):
    # minimal: only needed for ancestry + sources
    import subprocess

    def git(*args):
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": str(ROOT)}
        import os

        e = dict(os.environ)
        e.update(env)
        return subprocess.check_output(["git", "-C", str(ROOT), *args], env=e)

    return commit


orig_validate = R.build_requalification.__code__
# Monkeypatch _relocate to dump the ref on failure.
orig_relocate = R._relocate


def debug_relocate(ref, old, new, replacements, segments, updated_line):
    try:
        return orig_relocate(ref, old, new, replacements, segments, updated_line)
    except ValueError as exc:
        print("FAILING REF:")
        print(json.dumps(ref, indent=2)[:2000])
        raise


R._relocate = debug_relocate
try:
    R.build_requalification(ROOT, review)
except ValueError as exc:
    print("ERROR:", exc)
