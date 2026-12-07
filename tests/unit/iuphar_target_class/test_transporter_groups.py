"""Check distinct fallback causes after a class has independently been confirmed."""

import pytest
from iuphar_target_class.hierarchy import FamilyPath
from iuphar_target_class.transporter_groups import transporter_group

pytestmark = pytest.mark.unit


def test_transporter_fallback_records_the_evidence_limit():
    other = FamilyPath("999", ("691", "999"), "")
    slc = FamilyPath("181", ("691", "863", "181"), "")
    abc = FamilyPath("152", ("691", "136", "152"), "")
    assert transporter_group((), conflicting=False) == (
        "Other Transporter",
        None,
        "transporter_class_only",
    )
    assert transporter_group((other,), conflicting=False) == (
        "Other Transporter",
        None,
        "other_transporter_branch",
    )
    assert transporter_group((slc, abc), conflicting=False) == (
        "Other Transporter",
        None,
        "conflicting_transporter_branches",
    )
    assert transporter_group((slc,), conflicting=True) == (
        "Other Transporter",
        None,
        "conflicting_transporter_branches",
    )
