# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""POSIX pytest-timeout method must not kill xdist workers."""

from __future__ import annotations

import signal
from types import SimpleNamespace

import pytest

from tests import conftest

pytestmark = pytest.mark.architecture


def test_posix_timeout_method_uses_signal_without_cli_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conftest.sys, "platform", "linux")
    config = SimpleNamespace(
        option=SimpleNamespace(timeout_method=None),
        _env_timeout_method="thread",
    )

    conftest._configure_posix_timeout_method(config)

    if hasattr(signal, "SIGALRM"):
        assert config.option.timeout_method == "signal"
        assert config._env_timeout_method == "signal"
    else:
        assert config.option.timeout_method is None
        assert config._env_timeout_method == "thread"


def test_posix_timeout_method_keeps_explicit_cli_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conftest.sys, "platform", "linux")
    config = SimpleNamespace(
        option=SimpleNamespace(timeout_method="thread"),
        _env_timeout_method="thread",
    )

    conftest._configure_posix_timeout_method(config)

    assert config.option.timeout_method == "thread"
    assert config._env_timeout_method == "thread"


def test_windows_timeout_method_keeps_thread_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conftest.sys, "platform", "win32")
    config = SimpleNamespace(
        option=SimpleNamespace(timeout_method=None),
        _env_timeout_method="thread",
    )

    conftest._configure_posix_timeout_method(config)

    assert config.option.timeout_method is None
    assert config._env_timeout_method == "thread"
