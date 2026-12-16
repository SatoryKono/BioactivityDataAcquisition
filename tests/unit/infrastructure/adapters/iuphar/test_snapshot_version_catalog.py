"""Version catalog compatibility and fail-closed selection."""

import pytest

from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import (
    _ADMITTED_PROFILE_VERSIONS,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    ACCEPTANCE_CONTRACTS,
    EXTENDED_PROFILE_VERSIONS,
    OUTPUT_NAMES,
    REQUIRED_ACCEPTANCE_CHECKS,
    RF006_RELEASE_PROFILE_VERSIONS,
    acceptance_contract,
)

pytestmark = pytest.mark.unit


def test_catalog_matches_existing_receipt_admissions() -> None:
    historical = {
        (receipt, *versions)
        for receipt in (1, 2)
        for versions in _ADMITTED_PROFILE_VERSIONS
    }
    assert set(ACCEPTANCE_CONTRACTS) == historical | {
        (2, *EXTENDED_PROFILE_VERSIONS),
        (2, *RF006_RELEASE_PROFILE_VERSIONS),
    }
    for receipt, *versions in historical:
        contract = acceptance_contract(receipt, tuple(versions))
        assert contract.required_checks == REQUIRED_ACCEPTANCE_CHECKS
        assert contract.output_names == OUTPUT_NAMES
        assert len(contract.output_names) == 6


def test_extended_receipt_contract_does_not_admit_old_receipts() -> None:
    with pytest.raises(ValueError):
        acceptance_contract(1, EXTENDED_PROFILE_VERSIONS)
    extended = acceptance_contract(2, EXTENDED_PROFILE_VERSIONS)
    assert extended.required_checks > REQUIRED_ACCEPTANCE_CHECKS
    assert extended.capabilities


def test_rf006_receipt_requires_current_schema() -> None:
    with pytest.raises(ValueError):
        acceptance_contract(1, RF006_RELEASE_PROFILE_VERSIONS)
    contract = acceptance_contract(2, RF006_RELEASE_PROFILE_VERSIONS)
    assert contract.required_checks == REQUIRED_ACCEPTANCE_CHECKS
    assert contract.output_names == OUTPUT_NAMES


@pytest.mark.parametrize("receipt", [0, 3, True, "1"])
def test_unknown_receipt_rejected(receipt: object) -> None:
    versions = next(iter(_ADMITTED_PROFILE_VERSIONS))
    with pytest.raises(ValueError):
        acceptance_contract(receipt, versions)


def test_proposed_and_mixed_versions_rejected() -> None:
    versions = next(iter(_ADMITTED_PROFILE_VERSIONS))
    for changed in (
        (versions[0], versions[1], "3.3.0", versions[3]),
        ("unknown", *versions[1:]),
    ):
        with pytest.raises(ValueError):
            acceptance_contract(1, changed)
