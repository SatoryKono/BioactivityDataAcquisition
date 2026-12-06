"""Transplant proven qualification fixtures + tests from main into the PR test."""

from pathlib import Path

MAIN = Path(
    "D:/github/BioactivityDataAcquisition/.tmp-py/temp/main_test_migration_utf8.py"
)
TEST = Path(
    "D:/github/BioactivityDataAcquisition/tests/unit/infrastructure/storage/"
    "test_target_classification_migration.py"
)

main_lines = MAIN.read_text(encoding="utf-8").splitlines(keepends=True)

# 1-based ranges from the mapped structure.
FIXTURES = "".join(main_lines[220:518])  # qualification_candidate_sources + saved
MAIN_TEST = "".join(main_lines[518:713])
FROZEN_TEST = "".join(main_lines[713:738])
assert FIXTURES.startswith("@pytest.fixture\n")
assert "def saved_candidate_qualification" in FIXTURES
assert MAIN_TEST.startswith('@pytest.mark.parametrize("include_raw", [0, 1, 2])')
assert FROZEN_TEST.startswith('@pytest.mark.parametrize("include_raw", [0])')

text = TEST.read_text(encoding="utf-8")
test_lines = text.splitlines(keepends=True)

# Broken PR test spans lines 201..330 (1-based): def .. trailing blanks.
assert test_lines[200].startswith("def test_migration_replays_saved_candidate_")
assert test_lines[330].startswith("@pytest.mark.parametrize")
replacement = FIXTURES + "\n\n" + MAIN_TEST + "\n" + FROZEN_TEST
test_lines[200:330] = [replacement]
text = "".join(test_lines)

anchor = "from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle, write_fixture_json\n"
assert anchor in text
extra_imports = """import io

import pyarrow as pa
from deltalake import DeltaTable, write_deltalake

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_FIELDS
from bioetl.infrastructure.adapters.iuphar import _raw_candidate_qualification
from bioetl.infrastructure.adapters.iuphar._raw_candidate_qualification import (
    render_raw_candidate,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V2,
    KERNEL_EXTENDED_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
    export_canonical_cohort,
)
from iuphar_target_class.stage0.io import (
    canonical_csv_bytes,
    canonical_json_bytes,
    sha256_bytes,
)
from iuphar_target_class.stage0.v2 import (
    Stage0MaterialV2,
    Stage0V2Request,
    publish_stage0_v2,
)
"""
text = text.replace(anchor, anchor + extra_imports)
TEST.write_text(text, encoding="utf-8")
print("transplanted")
