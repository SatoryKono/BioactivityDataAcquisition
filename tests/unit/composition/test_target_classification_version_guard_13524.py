"""Unknown physical versions must not silently acquire legacy identities."""

from __future__ import annotations

import pytest

from bioetl.composition.bootstrap.assembly import target_classification_identity
from bioetl.infrastructure.config.target_classification_profile import _target_schemas

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("version", ["9.0.0"])
def test_unimplemented_physical_schema_fails_closed(version: str) -> None:
    with pytest.raises(ValueError, match="unknown target table contract"):
        _target_schemas(version)


def test_unknown_normalization_identity_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        target_classification_identity,
        "target_classification_contract_schema_identity",
        lambda _config: ("9.0.0", "unused"),
    )
    with pytest.raises(ValueError, match="unsupported target normalization identity"):
        target_classification_identity.target_classification_normalization_identity(
            object()
        )
