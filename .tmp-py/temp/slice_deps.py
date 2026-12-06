"""One-off slice: drop placeholder handler class from target_candidate_dependencies."""

from pathlib import Path

path = Path(
    "D:/github/BioactivityDataAcquisition/src/bioetl/infrastructure/storage/"
    "target_candidate_dependencies.py"
)
lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
start = next(i for i, line in enumerate(lines) if line.startswith("class _CandidateDependencyHandlerBase("))
end = next(i for i, line in enumerate(lines) if line.startswith("def _sha256(raw: bytes)"))
assert start < end, (start, end)
print(f"dropping lines {start + 1}..{end} (1-based, end exclusive)")
del lines[start:end]
path.write_text("".join(lines), encoding="utf-8")
print("remaining lines:", len(lines))
