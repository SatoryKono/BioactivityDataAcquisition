"""Exercise the real Windows Fetch selector against an isolated synthetic release."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = [
    pytest.mark.unit,
    pytest.mark.repo_backed,
    pytest.mark.skipif(sys.platform != "win32", reason="native Windows selector"),
]
WRAPPER = Path(__file__).resolve().parents[6] / "scripts/ai/mcp/mcp_fetch_wrapper.ps1"
SOURCES = (
    "fetch-owner.py",
    "filesystem-owner.py",
    "filesystem-provider.py",
    "filesystem-win32.py",
    "supervisor.py",
)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(path: Path, data: dict[str, object]) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def _release(folder: Path, case: str) -> str:
    owner, stage = folder / "owner", folder / "stage"
    owner.mkdir()
    stage.mkdir()
    for name in SOURCES:
        (owner / name).write_text(
            "# Synthetic file, never executed.\n", encoding="ascii"
        )
    python_release = folder / "python-release.json"
    _write(python_release, {"package": "synthetic"})
    manifest = stage / "pinned-public-fetch-runtime.json"
    if case.startswith("legacy-stage"):
        line = (
            f'STAGE = Path("{stage.as_posix()}")'
            if case == "legacy-stage-absolute"
            else 'STAGE = (HERE.parent / "stage")'
        )
        if case == "legacy-stage-unknown":
            line = "STAGE = dynamically_selected_folder()"
        (owner / "fetch-owner.py").write_text(line + "\n", encoding="utf-8")
        verifier = stage / "pin-public-fetch-runtime.py"
        verifier.write_text(
            "raise AssertionError('Verifier must never be executed by selector')",
            encoding="utf-8",
        )
        _write(manifest, {"files": {verifier.name: _digest(verifier)}})
        if case == "legacy-stage-verifier-drift":
            verifier.write_text("changed", encoding="ascii")
    else:
        _write(manifest, {"fixture": True})
    pinned = _digest(manifest)
    release = folder / "release.json"
    _write(
        release,
        {
            "schema": 2,
            "version": "2026.12.04.1",
            "policy": "public-fetch-v1",
            "python_release_sha256": _digest(python_release),
            "source_sha256": {name: _digest(owner / name) for name in SOURCES},
            "runtime_manifest_sha256": pinned,
        },
    )
    marker = folder / "activation.json"
    if case != "absent":
        _write(
            marker,
            {
                "schema": 2,
                "state": "unknown" if case == "bad-marker" else "active",
                "release_sha256": _digest(release),
                "python_release_sha256": _digest(python_release),
            },
        )
    if case == "duplicate-state":
        text = marker.read_text(encoding="utf-8")
        marker.write_text(
            text.replace('"active"', '"off", "state": "active"'), encoding="utf-8"
        )
    if case == "array-state":
        record = json.loads(marker.read_text(encoding="utf-8"))
        record["state"] = ["active"]
        _write(marker, record)
    target = {
        "release-drift": release,
        "python-seal-drift": python_release,
        "dependency-drift": owner / "filesystem-provider.py",
        "stage-drift": manifest,
    }.get(case)
    if target is not None:
        target.write_text("changed", encoding="ascii")
    return pinned


BOOTSTRAP = r"""
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($env:FETCH_TEST_WRAPPER,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'PowerShell syntax error' }
foreach ($fn in $ast.FindAll({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] },$false)) {
    . ([scriptblock]::Create($fn.Extent.Text))
}
$script:FetchV2ManifestSha256=$env:FETCH_TEST_STAGE_DIGEST
$script:legacy=0; $script:verification=0
$script:fixtureFolder=$env:FETCH_TEST_ROOT
$v2='C:\ProgramData\pc-agent\bioetl-public-fetch-v2'
$pySeal='C:\ProgramData\pc-agent\bioetl-mcp-python-3137\release.json'
function FixturePath([string]$Path) {
    if ($Path -in @('C:\ProgramData','C:\ProgramData\pc-agent',$v2)) { return $script:fixtureFolder }
    if ($Path -ieq $pySeal) { return Join-Path $script:fixtureFolder 'python-release.json' }
    if ($Path.StartsWith($v2+'\', [StringComparison]::OrdinalIgnoreCase)) { return Join-Path $script:fixtureFolder $Path.Substring($v2.Length+1) }
    if ($Path.StartsWith($script:fixtureFolder+'\', [StringComparison]::OrdinalIgnoreCase)) { return $Path }
    throw 'Selector left the synthetic harness'
}
Set-Item Function:\OptionalFixtureOriginal (Get-Item Function:\Get-FetchOptionalItem).ScriptBlock
Set-Item Function:\FileFixtureOriginal (Get-Item Function:\Get-FetchFile).ScriptBlock
function Get-FetchOptionalItem([string]$Path) { return OptionalFixtureOriginal (FixturePath $Path) }
function Get-FetchFile([string]$Path,[string[]]$Trusted) { return FileFixtureOriginal (FixturePath $Path) $Trusted }
function Get-McpPilotTrustedSids { return 'synthetic' }
function Assert-ProtectedMcpParentChain($Parent,$TrustedSids) {
    if ($env:FETCH_TEST_CASE -ceq 'denied-ancestor') { throw 'Denied synthetic ancestor' }
}
function Assert-FetchItem($Item,$Trusted,[switch]$Protected) {
    if ($env:FETCH_TEST_CASE -ceq 'legacy-stage-untrusted-child' -and $Item.Name -ceq 'pin-public-fetch-runtime.py') {
        throw 'Untrusted synthetic stage file'
    }
}
function Get-ProtectedMcpPython {
    $script:verification++
    if ($env:FETCH_TEST_CASE -ceq 'bad-runtime') { throw 'Unqualified Python' }
    return 'approved-python'
}
function Get-VerifiedLegacyFetch {
    $script:legacy++
    return [PSCustomObject]@{python='qualified-legacy';owner='fixture'}
}
try {
    if ($env:FETCH_TEST_CASE.StartsWith('legacy-stage')) {
        $owner=Get-Item -LiteralPath (Join-Path $script:fixtureFolder 'owner\fetch-owner.py')
        Assert-FetchLegacyStage $owner ([PSCustomObject]@{runtime_manifest=$env:FETCH_TEST_STAGE_DIGEST}) @('synthetic')
        [Console]::WriteLine('sealed,0,0')
        exit 0
    }
    $launcher=Get-RegisteredFetchLauncher
    if ($launcher.python -eq 'approved-python' -and $launcher.owner -ne (Join-Path $script:fixtureFolder 'owner\fetch-owner.py')) { throw 'Wrong owner' }
    $outcome=$launcher.python
} catch { $outcome='refused' }
[Console]::WriteLine(('{0},{1},{2}' -f $outcome,$script:legacy,$script:verification))
"""


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("active", "approved-python,0,1"),
        ("absent", "qualified-legacy,1,0"),
        ("bad-marker", "refused,0,0"),
        ("duplicate-state", "refused,0,0"),
        ("array-state", "refused,0,0"),
        ("release-drift", "refused,0,0"),
        ("python-seal-drift", "refused,0,0"),
        ("dependency-drift", "refused,0,0"),
        ("stage-drift", "refused,0,0"),
        ("denied-ancestor", "refused,0,0"),
        ("bad-runtime", "refused,0,1"),
        ("legacy-stage-sibling", "sealed,0,0"),
        ("legacy-stage-absolute", "sealed,0,0"),
        ("legacy-stage-unknown", "refused,0,0"),
        ("legacy-stage-verifier-drift", "refused,0,0"),
        ("legacy-stage-untrusted-child", "refused,0,0"),
    ],
)
def test_protected_fetch_selection(tmp_path: Path, case: str, expected: str) -> None:
    pinned = _release(tmp_path, case)
    powershell = (
        Path(os.environ["SYSTEMROOT"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    env = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")}
    env.update(
        FETCH_TEST_WRAPPER=str(WRAPPER),
        FETCH_TEST_ROOT=str(tmp_path),
        FETCH_TEST_STAGE_DIGEST=pinned,
        FETCH_TEST_CASE=case,
    )
    encoded = base64.b64encode(BOOTSTRAP.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")
    assert proc.stdout.decode().strip() == expected


def test_fetch_acl_handles_windows_powershell_enum_flags(tmp_path: Path) -> None:
    helper = WRAPPER.parent / "support/protected_mcp_python.ps1"
    powershell = (
        Path(os.environ["SYSTEMROOT"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    script = r"""
$ErrorActionPreference = 'Stop'
. $env:FETCH_ACL_HELPER
function Assert-McpPilotPathAcl {}
function Get-Acl {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:SYG:SYD:(A;OICIIO;GR;;;WD)(A;;FA;;;SY)')
    return $acl
}
$item = Get-Item -LiteralPath $env:FETCH_ACL_ROOT
Assert-ProtectedMcpAcl $item @('S-1-5-18') Write
"""
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
        env={
            **os.environ,
            "FETCH_ACL_HELPER": str(helper),
            "FETCH_ACL_ROOT": str(tmp_path),
        },
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
