#!/usr/bin/env pwsh
param([string]$QualifiedRuntime)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "support/token_validation.ps1")
Exit-McpValidateOnly -ServerName "fetch"
. (Join-Path $PSScriptRoot "support/run_owned_stdio.ps1")

function Get-QualifiedFetchPython([string]$RuntimePath) {
    if ($RuntimePath -notmatch '\A[A-Za-z]:[\\/]') {
        throw 'Qualified Fetch requires an absolute local runtime directory.'
    }
    $runtime = Get-Item -LiteralPath $RuntimePath -Force
    if ($runtime -isnot [IO.DirectoryInfo] -or $null -eq $runtime.Parent) {
        throw 'Qualified Fetch requires a dedicated runtime directory.'
    }
    $drive = [IO.DriveInfo]::new($runtime.Root.FullName)
    if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {
        throw 'Qualified Fetch requires a local NTFS runtime.'
    }
    $trusted = Get-McpPilotTrustedSids
    Assert-McpPilotParentChain -Parent $runtime.Parent -TrustedSids $trusted
    Assert-McpPilotPathAcl -Item $runtime -TrustedSids $trusted -ForbiddenRights FullControl -RequireProtectedAcl
    Assert-McpPilotCacheTree -Root $runtime -TrustedSids $trusted

    $config = Get-Item -LiteralPath (Join-Path $runtime.FullName 'pyvenv.cfg') -Force
    if ($config -isnot [IO.FileInfo] -or $config.Length -gt 4096) {
        throw 'Qualified Fetch requires a bounded venv configuration.'
    }
    $homeRows = @(Get-Content -LiteralPath $config.FullName | Where-Object { $_ -match '^\s*home\s*=' })
    if ($homeRows.Count -ne 1 -or $homeRows[0] -notmatch '^\s*home\s*=\s*([A-Za-z]:[\\/].+)\s*$') {
        throw 'Qualified Fetch requires one absolute CPython home.'
    }
    $basePython = Join-Path $Matches[1].Trim() 'python.exe'
    $null = Get-McpIngressPythonPath -InterpreterPath $basePython

    $python = Get-Item -LiteralPath (Join-Path $runtime.FullName 'Scripts\python.exe') -Force
    if ($python -isnot [IO.FileInfo] -or $python.VersionInfo.ProductName -ne 'Python' -or
        $python.VersionInfo.OriginalFilename -notin @('python.exe', 'py.exe') -or
        (Get-AuthenticodeSignature -LiteralPath $python.FullName).Status -ne 'Valid') {
        throw 'Qualified Fetch requires a signed CPython venv launcher.'
    }
    return $python.FullName
}

if ($PSBoundParameters.ContainsKey('QualifiedRuntime')) {
    . (Join-Path $PSScriptRoot '../../ops/runtime/mcp/shared-auth-probe.ps1')
    $python = Get-QualifiedFetchPython -RuntimePath $QualifiedRuntime
    $adapter = Join-Path $PSScriptRoot 'support/public_fetch_stdio.py'
    $adapterArgs = '-I -S -B "' + $adapter + '"'
    exit (Invoke-OwnedMcpStdio -Python $python -Arguments $adapterArgs)
}

$launcher = Resolve-OwnedMcpLauncherOrExit `
    -LauncherRelativePath "pc-agent/mcp-shared/public-fetch-v1/project-launcher.json" `
    -Policy "public-fetch-v1" `
    -OwnerPathPattern '^[A-Za-z]:[\\/].*[\\/]fetch-owner\.py$' `
    -MissingOwnerMessage "Fetch MCP requires the registered Windows owner."

$adapterArgs = '-I -S -B "' + $launcher.owner + '" client'
exit (Invoke-OwnedMcpStdio -Python $launcher.python -Arguments $adapterArgs)
