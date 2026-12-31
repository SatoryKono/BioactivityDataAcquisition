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
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""ARCH-CR2-03/04: health lifecycle order + maintenance command non-mutation."""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock

import click
import pytest

from bioetl.interfaces.cli.commands.domains.maintenance import command_group as maint
from bioetl.interfaces.cli.commands.domains.health import (
    server_integration_lifecycle as lifecycle,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_run_health_server_resolves_quarantine_before_build(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    order: list[str] = []
    deps = MagicMock(name="deps")
    quarantine = MagicMock(name="quarantine")
    server = MagicMock()
    server.start = AsyncMock()
    server.stop = AsyncMock()

    def get_deps(**kwargs):  # type: ignore[no-untyped-def]
        order.append("get_deps")
        return deps

    def get_quarantine(**kwargs):  # type: ignore[no-untyped-def]
        order.append("get_quarantine")
        return quarantine

    def build_server(**kwargs):  # type: ignore[no-untyped-def]
        order.append("build_server")
        assert kwargs.get("quarantine_service") is quarantine
        assert kwargs.get("deps") is deps
        return server

    async def close_resources(**kwargs):  # type: ignore[no-untyped-def]
        order.append("close")

    monkeypatch.setattr(lifecycle._deps, "get_health_server_dependencies", get_deps)
    monkeypatch.setattr(
        lifecycle._deps,
        "_get_optional_health_server_quarantine_service",
        get_quarantine,
    )
    monkeypatch.setattr(lifecycle._deps, "build_health_server", build_server)
    monkeypatch.setattr(
        lifecycle._deps, "close_health_server_resources", close_resources
    )
    monkeypatch.setattr(sys, "pycache_prefix", None)
    monkeypatch.setattr(
        lifecycle._deps, "build_health_server_pycache_prefix", lambda: tmp_path
    )
    monkeypatch.setattr(
        lifecycle._observability, "_start_health_observability", lambda: None
    )

    # Interrupt the keep-alive loop immediately after start.
    async def _sleep(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(lifecycle.asyncio, "sleep", _sleep)

    with pytest.raises(KeyboardInterrupt):
        await lifecycle._run_health_server("127.0.0.1", 9, start_metrics=False)

    assert sys.pycache_prefix == str(tmp_path)
    assert order.index("get_quarantine") < order.index("build_server")
    assert order.index("get_deps") < order.index("build_server")


@pytest.mark.asyncio
async def test_run_health_server_start_failure_closes_without_stopping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deps = MagicMock(name="deps")
    quarantine = MagicMock(name="quarantine")
    server = MagicMock()
    server.start = AsyncMock(side_effect=OSError("bind failed"))
    server.stop = AsyncMock()
    close_resources = AsyncMock()
    monkeypatch.setattr(lifecycle._deps, "get_health_server_dependencies", lambda: deps)
    monkeypatch.setattr(
        lifecycle._deps,
        "_get_optional_health_server_quarantine_service",
        lambda: quarantine,
    )
    monkeypatch.setattr(lifecycle._deps, "build_health_server", lambda **_: server)
    monkeypatch.setattr(
        lifecycle._deps,
        "close_health_server_resources",
        close_resources,
    )

    with pytest.raises(OSError, match="bind failed"):
        await lifecycle._run_health_server("127.0.0.1", 9)

    server.stop.assert_not_awaited()
    close_resources.assert_awaited_once_with(
        deps=deps,
        quarantine_service=quarantine,
    )


def test_long_lived_health_command_restores_pycache_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_prefix = sys.pycache_prefix

    def _run_and_mutate_prefix(_coro: object) -> None:
        sys.pycache_prefix = "/tmp/bioetl-mutated-prefix"

    monkeypatch.setattr(lifecycle.asyncio, "run", _run_and_mutate_prefix)

    lifecycle.run_long_lived_health_server_command("127.0.0.1", 9)

    assert sys.pycache_prefix == original_prefix


def test_load_maintenance_command_does_not_mutate_shared_name() -> None:
    @click.command("original")
    def sample() -> None:
        """noop"""

    maint._EAGER_MAINTENANCE_COMMANDS["sample-alias"] = (sample, "help")
    try:
        first = maint._load_maintenance_command("sample-alias")
        second = maint._load_maintenance_command("sample-alias")
        assert first is not None and second is not None
        assert first.name == "sample-alias"
        assert second.name == "sample-alias"
        # Registry singleton keeps original name.
        assert sample.name == "original"
    finally:
        maint._EAGER_MAINTENANCE_COMMANDS.pop("sample-alias", None)
