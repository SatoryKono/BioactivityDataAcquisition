"""Count PR-added/removed src files via plumbing (no shell text mangling)."""

import subprocess

ROOT = "D:/github/BioactivityDataAcquisition"


def git(*args):
    import os

    env = dict(os.environ)
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "safe.directory"
    env["GIT_CONFIG_VALUE_0"] = ROOT
    return subprocess.check_output(["git", "-C", ROOT, *args], env=env)


base = "7b91ed547a4b379f93e27eb80522687c03d3396d"
head = "ae5ad3f7ca9b601a6deacc745682fce8132ebfd6"
out = git("diff", "--name-status", "-z", base, head, "--", "src/bioetl").decode()
parts = [p for p in out.split("\0") if p]
added, deleted, modified = [], [], []
i = 0
while i < len(parts):
    status = parts[i]
    if status.startswith("R"):
        added.append(parts[i + 2])
        i += 3
    elif status == "A":
        added.append(parts[i + 1])
        i += 2
    elif status == "D":
        deleted.append(parts[i + 1])
        i += 2
    else:
        modified.append(parts[i + 1])
        i += 2
print(f"added={len(added)} deleted={len(deleted)} modified={len(modified)}")
for f in added[:40]:
    print("A", f)
