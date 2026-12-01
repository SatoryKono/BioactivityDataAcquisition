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
"""Tests for _patch_grok_mcp_tokens.py token patching logic."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts.ai.mcp._patch_grok_mcp_tokens import (
    _trusted_config_targets,
    bump_timeouts,
    main,
    wire_ref,
)
from scripts.engineering.common.repo_paths import REPO_ROOT

pytestmark = pytest.mark.unit


def test_shared_grok_projection_disables_retired_observability_routes(
    tmp_path: Path,
) -> None:
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell is required to run the Grok projector")
    config = tmp_path / "config.toml"
    config.write_text(
        '[mcp_servers."grafana"] # legacy route\n'
        "enabled = true # keep this comment\n"
        'command = "docker"\n'
        "  [mcp_servers.'prometheus']\n"
        'url = "http://127.0.0.1:8822/mcp"\n'
        "[mcp_servers.custom]\n"
        'command = "custom-mcp"\n',
        encoding="utf-8",
    )
    subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(REPO_ROOT / "scripts/ops/runtime/mcp/apply-shared-to-grok.ps1"),
            "-GrokConfig",
            str(config),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    rendered = config.read_text(encoding="utf-8")
    servers = tomllib.loads(rendered)["mcp_servers"]
    assert servers["grafana"]["enabled"] is False
    assert servers["prometheus"]["enabled"] is False
    assert servers["custom"] == {"command": "custom-mcp"}
    assert "enabled = false # keep this comment" in rendered


def test_main_never_prints_configuration_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Status output must not expose MCP configuration or literal secrets."""
    config_dir = tmp_path / ".grok"
    config_dir.mkdir()
    config_path = config_dir / "config.toml"
    secret_marker = "literal-secret-marker-must-not-be-logged"
    config_path.write_text(
        "\n".join(
            (
                "[mcp_servers.ref]",
                "enabled = true",
                'url = "https://api.ref.tools/mcp"',
                "startup_timeout_sec = 60",
                f'literal_token = "{secret_marker}"',
                "",
            )
        ),
        encoding="utf-8",
    )
    original = config_path.read_text(encoding="utf-8")

    main([], repo_root=tmp_path, home=tmp_path / "missing-home")

    output = capsys.readouterr().out
    assert "would-update" in output
    assert "updated" not in output
    assert config_path.read_text(encoding="utf-8") == original
    assert secret_marker not in output
    assert "[mcp_servers.ref]" not in output

    main(["--apply"], repo_root=tmp_path, home=tmp_path / "missing-home")

    apply_output = capsys.readouterr().out
    assert "updated" in apply_output
    assert "config.toml" in apply_output
    assert secret_marker not in apply_output
    assert config_path.read_text(encoding="utf-8") != original


def test_main_does_not_touch_home_config_without_include_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    home_dir = tmp_path / "home"
    home_config = home_dir / ".grok" / "config.toml"
    home_config.parent.mkdir(parents=True)
    home_config.write_text("startup_timeout_sec = 60\n", encoding="utf-8")
    main(["--apply"], repo_root=repo_dir, home=home_dir)

    output = capsys.readouterr().out
    assert "missing" in output
    assert home_config.read_text(encoding="utf-8") == "startup_timeout_sec = 60\n"


def test_main_ignores_untrusted_current_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_dir = tmp_path / "repo"
    repo_config = repo_dir / ".grok" / "config.toml"
    repo_config.parent.mkdir(parents=True)
    repo_config.write_text(
        "[mcp_servers.ast-grep]\nstartup_timeout_sec = 60\n",
        encoding="utf-8",
    )
    untrusted_dir = tmp_path / "untrusted"
    untrusted_config = untrusted_dir / ".grok" / "config.toml"
    untrusted_config.parent.mkdir(parents=True)
    untrusted_config.write_text(
        "[mcp_servers.ast-grep]\nstartup_timeout_sec = 60\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(untrusted_dir)

    main(["--apply"], repo_root=repo_dir, home=tmp_path / "home")

    assert repo_config.read_text(encoding="utf-8") == (
        "[mcp_servers.ast-grep]\nstartup_timeout_sec = 180\n"
    )
    assert untrusted_config.read_text(encoding="utf-8") == (
        "[mcp_servers.ast-grep]\nstartup_timeout_sec = 60\n"
    )


def test_main_include_home_updates_only_confined_home_target(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    home_dir = tmp_path / "home"
    home_config = home_dir / ".grok" / "config.toml"
    home_config.parent.mkdir(parents=True)
    home_config.write_text(
        "[mcp_servers.ast-grep]\nstartup_timeout_sec = 60\n",
        encoding="utf-8",
    )

    main(
        ["--apply", "--include-home"],
        repo_root=repo_dir,
        home=home_dir,
    )

    assert home_config.read_text(encoding="utf-8") == (
        "[mcp_servers.ast-grep]\nstartup_timeout_sec = 180\n"
    )


def test_trusted_config_targets_reject_symlink_escape(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (repo_dir / ".grok").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")

    with pytest.raises(ValueError, match="refusing path outside"):
        _trusted_config_targets(
            include_home=False,
            repo_root=repo_dir,
            home=tmp_path / "home",
        )


class TestBumpTimeouts:
    """Test timeout replacement logic."""

    def test_timeout_replacement_single_server(self) -> None:
        """Test that a single server timeout is replaced correctly."""
        text = """
[mcp_servers.ast-grep]
enabled = true
startup_timeout_sec = 60
"""
        result = bump_timeouts(text)
        assert "startup_timeout_sec = 180" in result
        assert "startup_timeout_sec = 60" not in result

    def test_timeout_replacement_multiple_servers(self) -> None:
        """Test that multiple server timeouts are replaced correctly."""
        text = """
[mcp_servers.ast-grep]
enabled = true
startup_timeout_sec = 60

[mcp_servers.memory]
enabled = true
startup_timeout_sec = 90
"""
        result = bump_timeouts(text)
        assert result.count("startup_timeout_sec = 180") == 2

    def test_timeout_replacement_preserves_other_servers(self) -> None:
        """Test that servers not in TIMEOUTS dict are unchanged."""
        text = """
[mcp_servers.ast-grep]
enabled = true
startup_timeout_sec = 60

[mcp_servers.unknown_server]
enabled = true
startup_timeout_sec = 120
"""
        result = bump_timeouts(text)
        assert "startup_timeout_sec = 180" in result  # ast-grep updated
        assert "startup_timeout_sec = 120" in result  # unknown unchanged

    def test_timeout_replacement_no_match(self) -> None:
        """Test that text without matching patterns is unchanged."""
        text = "no timeout here"
        result = bump_timeouts(text)
        assert result == text


class TestWireRef:
    """Test ref header wiring logic."""

    def test_wire_ref_double_quoted_url(self) -> None:
        """Test header wiring with double-quoted URL."""
        text = """
[mcp_servers.ref]
enabled = true
url = "https://api.ref.tools/mcp"
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert 'headers = { "x-ref-api-key" = "${REF_TOOL_API_KEY}" }' in result
        assert 'url = "https://api.ref.tools/mcp"' in result

    def test_wire_ref_single_quoted_url(self) -> None:
        """Test header wiring with single-quoted URL."""
        text = """
[mcp_servers.ref]
enabled = true
url = 'https://api.ref.tools/mcp'
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert 'headers = { \\"x-ref-api-key\\" = \\"${REF_TOOL_API_KEY}\\" }' in result
        assert "url = 'https://api.ref.tools/mcp'" in result

    def test_wire_ref_already_has_header(self) -> None:
        """Test that config with existing header is unchanged."""
        text = """
[mcp_servers.ref]
enabled = true
url = "https://api.ref.tools/mcp"
headers = { "x-ref-api-key" = "${REF_TOOL_API_KEY}" }
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text  # Should be unchanged

    def test_wire_ref_no_ref_section(self) -> None:
        """Test that config without ref section is unchanged."""
        text = """
[mcp_servers.ast-grep]
enabled = true
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text

    def test_wire_ref_ref_disabled(self) -> None:
        """Test that disabled ref section is unchanged."""
        text = """
[mcp_servers.ref]
enabled = false
url = "https://api.ref.tools/mcp"
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text  # Should be unchanged

    def test_wire_ref_wrong_url(self) -> None:
        """Test that config with wrong URL is unchanged."""
        text = """
[mcp_servers.ref]
enabled = true
url = "https://other.service.com"
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text  # Should be unchanged


class TestIdempotency:
    """Test that patching is idempotent."""

    def test_bump_timeouts_idempotent(self) -> None:
        """Test that running bump_timeouts twice produces same result."""
        text = """
[mcp_servers.ast-grep]
enabled = true
startup_timeout_sec = 60
"""
        first = bump_timeouts(text)
        second = bump_timeouts(first)
        assert first == second

    def test_wire_ref_idempotent(self) -> None:
        """Test that running wire_ref twice produces same result."""
        text = """
[mcp_servers.ref]
enabled = true
url = "https://api.ref.tools/mcp"
startup_timeout_sec = 60
"""
        first = wire_ref(text)
        second = wire_ref(first)
        assert first == second


class TestNonMatchingLayouts:
    """Test configs with non-matching ref section layouts."""

    def test_ref_section_missing_enabled(self) -> None:
        """Test that ref section without enabled field is unchanged."""
        text = """
[mcp_servers.ref]
url = "https://api.ref.tools/mcp"
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text

    def test_ref_section_missing_url(self) -> None:
        """Test that ref section without url field is unchanged."""
        text = """
[mcp_servers.ref]
enabled = true
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text

    def test_ref_section_missing_startup_timeout(self) -> None:
        """Test that ref section without startup_timeout_sec is unchanged."""
        text = """
[mcp_servers.ref]
enabled = true
url = "https://api.ref.tools/mcp"
"""
        result = wire_ref(text)
        assert result == text

    def test_ref_section_extra_fields(self) -> None:
        """Test that ref section with extra fields is unchanged (pattern mismatch)."""
        text = """
[mcp_servers.ref]
enabled = true
url = "https://api.ref.tools/mcp"
extra_field = "value"
startup_timeout_sec = 60
"""
        result = wire_ref(text)
        assert result == text  # Pattern doesn't match with extra fields
