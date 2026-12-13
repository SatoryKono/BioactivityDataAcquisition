"""Checks for the parent-structure opt-in resolution (PARENT-06).

The parent extraction is an explicit opt-in: a pipeline without the block or
with a disabled block never loads the reviewed whitelist, so a run without the
flag cannot touch the reference bundle or a toolkit.
"""

from __future__ import annotations

import pytest

from bioetl.infrastructure.config.settings_api import (
    PARENT_FRAGMENT_MANIFEST_SHA256,
    resolve_parent_execution_config,
)
from bioetl.infrastructure.schemas.pipeline_config_common import (
    ParentPolicyOverrideSchema,
)

pytestmark = pytest.mark.unit


def test_absent_opt_in_resolves_to_nothing() -> None:
    """A pipeline without the block never loads the whitelist."""
    assert resolve_parent_execution_config(yaml_config=None) is None


def test_disabled_opt_in_resolves_to_nothing() -> None:
    """A disabled block never loads the whitelist."""
    config = ParentPolicyOverrideSchema(enabled=False)
    assert resolve_parent_execution_config(yaml_config=config) is None


def test_enabled_opt_in_resolves_the_pinned_whitelist() -> None:
    """An enabled block loads the reviewed bundle with its pinned digest."""
    config = ParentPolicyOverrideSchema(enabled=True)
    resolved = resolve_parent_execution_config(yaml_config=config)
    assert resolved is not None
    assert resolved.policy.enabled is True
    assert resolved.catalog.version == "1.0.0"
    assert resolved.catalog.sha256 == PARENT_FRAGMENT_MANIFEST_SHA256


def test_unknown_neutralization_profile_is_rejected() -> None:
    """An unsigned neutralization profile never reaches the toolkit."""
    config = ParentPolicyOverrideSchema(enabled=True, neutralization_profile="custom")
    with pytest.raises(ValueError):
        resolve_parent_execution_config(yaml_config=config)
