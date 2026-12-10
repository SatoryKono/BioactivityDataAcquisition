"""The dry cutover keeps its inputs and outputs private to each occurrence."""

import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from deltalake import DeltaTable

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[4]
_SCRIPT = _ROOT / "scripts/ops/run_v37_dry_rehearsal.ps1"


def test_dry_rehearsal_scripts_select_their_regression() -> None:
    for path in (
        "scripts/ops/run_v37_dry_rehearsal.ps1",
        "scripts/ops/_dry_create_v37_data.py",
    ):
        selection = build_shadow_compare([path], repo_root=_ROOT)
        owner = Path(__file__).relative_to(_ROOT)
        assert any(owner.is_relative_to(target) for target in selection["selected"])
        assert selection["covers_full_suite"] is False


@pytest.mark.serial
def test_concurrent_rehearsals_keep_independent_delta_tables(tmp_path: Path) -> None:
    # Native Delta/pyarrow aborts under xdist worker pressure when this case
    # also spawns concurrent pwsh rehearsals; keep it on the serial lane.
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if pwsh is None:
        pytest.skip("PowerShell is unavailable")

    def rehearse() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                pwsh,
                "-NoProfile",
                "-File",
                str(_SCRIPT),
                "-PythonExecutable",
                sys.executable,
                "-ReportsRoot",
                str(tmp_path),
            ],
            cwd=_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(rehearse) for _ in range(2)]
        for attempt in attempts:
            result = attempt.result()
            assert result.returncode == 0, result.stdout + result.stderr

    occurrences = sorted(tmp_path.iterdir())
    assert len(occurrences) == 2
    candidate_ids: set[str] = set()
    for occurrence in occurrences:
        matrix = json.loads((occurrence / "matrix.json").read_bytes())
        assert matrix["matrix"]
        switched = json.loads((occurrence / "tables.json").read_bytes())
        assert switched["phase"] == "active"
        baseline = json.loads((occurrence / "candidate-baseline.json").read_bytes())
        assert switched["candidate_baseline"] == baseline
        assert len(baseline["tables"]) == 4
        rollback = json.loads((occurrence / "rollback.json").read_bytes())
        assert rollback["phase"] == "rolled_back"
        binding = json.loads((occurrence / "active-deployment.json").read_bytes())
        assert Path(binding["config_root"]) == occurrence / "dry-data/legacy/configs"
        assert Path(binding["data_root"]) == occurrence / "dry-data/legacy/data"
        assert (
            Path(baseline["config_root"]) == occurrence / "dry-data/candidate/configs"
        )
        candidate_root = Path(switched["candidate_data_root"])
        assert candidate_root == occurrence / "dry-data/candidate/data"
        table = DeltaTable(str(candidate_root / "output/gold/chembl/target"))
        candidate_ids.add(table.metadata().id)
    assert len(candidate_ids) == 2
