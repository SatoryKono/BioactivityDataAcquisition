# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for source configuration normalizer functions."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from bioetl.domain.types import JsonDict
from bioetl.infrastructure.config.source_config_loader import (
    load_source_config_uncached,
)
from bioetl.infrastructure.config.source_normalizers.source import (
    _copy_keys,
    _get_dict_or_empty,
    _normalize_rate_limit,
    _reject_retired_source_pagination_aliases,
    _sync_timeout_aliases,
    normalize_source_config,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("key", ["authenticated", "with_api_key"])
@pytest.mark.parametrize("value", ["invalid", 12, [], {"burst": 0}])
def test_rate_limit_bucket_validation_on_load(
    tmp_path: Path, key: str, value: object
) -> None:
    """The registered alias and canonical key share validation on load."""
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "test.yaml").write_text(
        yaml.safe_dump({"source": {"rate_limit": {key: value}}}), encoding="utf-8"
    )

    with pytest.raises(ValidationError):
        load_source_config_uncached("test", configs_root=tmp_path)


@pytest.mark.parametrize(
    "buckets, conflict",
    [
        ({"authenticated": {"burst": 25}}, False),
        ({"authenticated": {"burst": 25}, "with_api_key": {"burst": 25}}, False),
        ({"authenticated": {"burst": 25}, "with_api_key": {"burst": 30}}, True),
    ],
)
def test_rate_limit_alias_compatibility_on_load(
    tmp_path: Path, buckets: dict, conflict: bool
) -> None:
    """Valid aliases load and conflicting names remain rejected."""
    providers = tmp_path / "providers"
    providers.mkdir()
    (providers / "test.yaml").write_text(
        yaml.safe_dump({"source": {"rate_limit": buckets}}), encoding="utf-8"
    )

    if conflict:
        with pytest.raises(ValueError, match="Conflicting rate_limit"):
            load_source_config_uncached("test", configs_root=tmp_path)
    else:
        config = load_source_config_uncached("test", configs_root=tmp_path)
        assert config.rate_limit.with_api_key.burst == 25


class TestSyncTimeoutAliases:
    """Tests for _sync_timeout_aliases."""

    def test_timeout_to_timeout_sec(self) -> None:
        """Should replace timeout with timeout_sec."""
        result = _sync_timeout_aliases({"timeout": 30})
        assert "timeout" not in result
        assert result["timeout_sec"] == 30

    def test_timeout_sec_to_timeout(self) -> None:
        """Should copy timeout_sec to timeout."""
        result = _sync_timeout_aliases({"timeout_sec": 60})
        assert "timeout" not in result
        assert result["timeout_sec"] == 60

    def test_both_present_conflicting(self) -> None:
        """Should reject conflicting aliases."""
        with pytest.raises(ValueError, match="Conflicting timeout"):
            _sync_timeout_aliases({"timeout": 30, "timeout_sec": 60})

    def test_neither_present(self) -> None:
        """Should not add keys when neither is present."""
        result = _sync_timeout_aliases({"other": "val"})
        assert "timeout" not in result
        assert "timeout_sec" not in result


class TestNormalizeRateLimit:
    """Tests for _normalize_rate_limit."""

    def test_with_api_key_remains_canonical(self) -> None:
        """Should retain only canonical with_api_key."""
        source: JsonDict = {"rate_limit": {"with_api_key": {"rate": 10}}}
        _normalize_rate_limit(source)
        assert source["rate_limit"] == {"with_api_key": {"rate": 10}}

    def test_authenticated_to_with_api_key(self) -> None:
        """Should copy authenticated to with_api_key."""
        source: JsonDict = {"rate_limit": {"authenticated": {"rate": 5}}}
        _normalize_rate_limit(source)
        assert source["rate_limit"]["with_api_key"] == {"rate": 5}
        assert "authenticated" not in source["rate_limit"]

    def test_no_rate_limit_key(self) -> None:
        """Should be a no-op when rate_limit is absent."""
        source: JsonDict = {"other": "val"}
        _normalize_rate_limit(source)
        assert "rate_limit" not in source

    def test_rate_limit_not_dict(self) -> None:
        """Should be a no-op when rate_limit is not a dict."""
        source: JsonDict = {"rate_limit": "invalid"}
        _normalize_rate_limit(source)
        assert source["rate_limit"] == "invalid"


class TestGetDictOrEmpty:
    """Tests for _get_dict_or_empty."""

    def test_returns_dict(self) -> None:
        """Should return the dict when present."""
        assert _get_dict_or_empty({"key": {"a": 1}}, "key") == {"a": 1}

    def test_returns_empty_when_not_dict(self) -> None:
        """Should return empty dict when value is not a dict."""
        assert _get_dict_or_empty({"key": "string"}, "key") == {}

    def test_returns_empty_when_missing(self) -> None:
        """Should return empty dict when key is absent."""
        assert _get_dict_or_empty({}, "key") == {}


class TestCopyKeys:
    """Tests for _copy_keys."""

    def test_copies_existing_keys(self) -> None:
        """Should copy keys from src to dst via setdefault."""
        src = {"a": 1, "b": 2}
        dst: JsonDict = {}
        _copy_keys(src, dst, ("a", "b"))
        assert dst == {"a": 1, "b": 2}

    def test_does_not_overwrite_existing(self) -> None:
        """Should not overwrite existing keys in dst."""
        src = {"a": 1}
        dst = {"a": 99}
        _copy_keys(src, dst, ("a",))
        assert dst["a"] == 99

    def test_skips_missing_keys(self) -> None:
        """Should skip keys not in src."""
        src = {"a": 1}
        dst: JsonDict = {}
        _copy_keys(src, dst, ("a", "b"))
        assert dst == {"a": 1}


class TestRejectRetiredSourcePaginationAliases:
    """Tests for explicit retired pagination alias rejection."""

    def test_rejects_retired_provider_pagination_aliases(self) -> None:
        """Provider-level retired pagination aliases should fail fast."""
        source: JsonDict = {}
        provider_config = {
            "batch_size": 25,
            "page_size": 250,
            "cursor_pagination": True,
        }

        with pytest.raises(
            ValueError, match="Retired source provider pagination aliases"
        ) as exc_info:
            _reject_retired_source_pagination_aliases(source, provider_config)

        assert "batch_size" in str(exc_info.value)
        assert "page_size" in str(exc_info.value)
        assert "cursor_pagination" in str(exc_info.value)

    def test_rejects_retired_source_root_pagination_aliases(self) -> None:
        """Source-root retired pagination aliases should fail fast."""
        source: JsonDict = {"batch_size": 25}
        provider_config: JsonDict = {}

        with pytest.raises(
            ValueError, match="Retired source root pagination aliases"
        ) as exc_info:
            _reject_retired_source_pagination_aliases(source, provider_config)

        assert "batch_size" in str(exc_info.value)


class TestNormalizeSourceConfig:
    """Tests for normalize_source_config."""

    def test_no_source_section(self) -> None:
        """Should handle configs without source section."""
        raw = {"provider": "test"}
        result = normalize_source_config(raw)
        assert "provider" in result

    def test_source_not_dict(self) -> None:
        """Should handle non-dict source."""
        raw = {"source": "invalid"}
        result = normalize_source_config(raw)
        assert result["source"] == "invalid"

    def test_normalizes_complete_source(self) -> None:
        """Should normalize a canonical source config."""
        raw = {
            "source": {
                "provider_config": {
                    "base_url": "https://api.example.com",
                    "client": {"timeout": 30},
                    "pagination": {"id_batch_size": 100},
                },
                "rate_limit": {"authenticated": {"rate": 10}},
            }
        }
        result = normalize_source_config(raw)
        source = result["source"]
        assert "rate_limit" in source
        assert source["rate_limit"].get("with_api_key") == {"rate": 10}

    def test_rejects_retired_source_transport_alias_sections(self) -> None:
        """Retired source.api/source.client/source.batch aliases should fail fast."""
        raw = {
            "source": {
                "api": {"base_url": "https://example.com", "api_version": "v1"},
                "client": {"timeout": 30},
                "batch": {"batch_size": 100},
                "provider_config": {"provider": "chembl"},
            }
        }

        with pytest.raises(ValueError, match="Retired source transport aliases"):
            normalize_source_config(raw)

    def test_source_config__pagination_aliases__ba35d03b(self) -> None:
        """Retired provider pagination aliases should fail fast."""
        raw = {
            "source": {
                "provider_config": {
                    "provider": "chembl",
                    "batch_size": 25,
                    "page_size": 250,
                    "cursor_pagination": True,
                }
            }
        }

        with pytest.raises(
            ValueError, match="Retired source provider pagination aliases"
        ):
            normalize_source_config(raw)

    def test_rejects_retired_source_root_batch_size(self) -> None:
        """Retired source.batch_size should fail fast."""
        raw = {
            "source": {
                "batch_size": 25,
                "provider_config": {
                    "provider": "chembl",
                },
            }
        }

        with pytest.raises(
            ValueError,
            match="Retired source root pagination aliases",
        ) as exc_info:
            normalize_source_config(raw)

        assert "batch_size" in str(exc_info.value)

    def test_canonical_provider_pagination_is_accepted(self) -> None:
        """Canonical pagination-only source config should stay valid."""
        raw = {
            "source": {
                "provider_config": {
                    "provider": "chembl",
                    "pagination": {
                        "id_batch_size": 25,
                        "page_size": 250,
                        "strategy": "offset",
                    },
                }
            }
        }

        result = normalize_source_config(raw)
        pagination = result["source"]["provider_config"]["pagination"]
        assert pagination["id_batch_size"] == 25
        assert pagination["page_size"] == 250
