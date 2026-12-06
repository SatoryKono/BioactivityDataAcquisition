#!/usr/bin/env pwsh
param([switch]$AttachRegistered, [string]$CheckV2Acl)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-DejaPhysicalGitItem([string]$Path) {
    if ($Path -notmatch '\A[A-Za-z]:[\\/]' -or $Path.Substring(2).Contains(':')) {
        throw 'Registered Deja requires a local absolute Git path.'
    }
    $ancestors = [Collections.Generic.Stack[string]]::new()
    for ($part = [IO.Path]::GetFullPath($Path); $part; $part = [IO.Path]::GetDirectoryName($part)) {
        $ancestors.Push($part)
    }
    while ($ancestors.Count -gt 0) {
        $item = Get-Item -LiteralPath ($ancestors.Pop()) -Force -ErrorAction Stop
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Registered Deja Git path traverses a reparse point.'
        }
    }
    return $item
}

function Read-DejaGitPath([string]$Path, [string]$Base, [string]$Prefix = '') {
    $marker = Get-DejaPhysicalGitItem $Path
    if ($marker.PSIsContainer -or $marker.Length -gt 8192) {
        throw 'Invalid registered Deja Git marker.'
    }
    $text = (Get-Content -LiteralPath $marker.FullName -Raw -Encoding UTF8).Trim()
    if (-not $text.StartsWith($Prefix, [StringComparison]::Ordinal) -or $text.Length -le $Prefix.Length) {
        throw 'Invalid registered Deja Git marker.'
    }
    $target = $text.Substring($Prefix.Length)
    if ($target -notmatch '\A[^\r\n\x00]+\z') { throw 'Invalid registered Deja Git path.' }
    if ($target -notmatch '\A[A-Za-z]:[\\/]') {
        if ([IO.Path]::IsPathRooted($target)) { throw 'Invalid registered Deja Git path.' }
        $target = Join-Path $Base $target
    }
    return [IO.Path]::GetFullPath($target)
}

function Assert-DejaGitCommonDirectory([string]$Workspace, [string]$Expected) {
    $common = Get-DejaPhysicalGitItem $Expected
    if (-not $common.PSIsContainer) { throw 'Registered Deja Git common directory is invalid.' }
    $marker = Get-DejaPhysicalGitItem (Join-Path $Workspace '.git')
    if ($marker.PSIsContainer) {
        if ($marker.FullName -ne $common.FullName) {
            throw 'Registered Deja belongs to another Git repository.'
        }
        return
    }

    $gitDir = Read-DejaGitPath $marker.FullName $Workspace 'gitdir: '
    if ([IO.Path]::GetDirectoryName($gitDir) -ne (Join-Path $common.FullName 'worktrees')) {
        throw 'Registered Deja belongs to another Git repository.'
    }
    if ((Read-DejaGitPath (Join-Path $gitDir 'gitdir') $gitDir) -ne $marker.FullName -or
        (Read-DejaGitPath (Join-Path $gitDir 'commondir') $gitDir) -ne $common.FullName) {
        throw 'Registered Deja linked worktree Git metadata differs.'
    }
}

function Assert-DejaV2Acl {
    param(
        [IO.FileSystemInfo]$Item, [string[]]$TrustedSids,
        [Security.AccessControl.FileSystemRights]$ForbiddenRights, [switch]$RequireProtectedAcl
    )
    Assert-McpPilotPathAcl -Item $Item -TrustedSids $TrustedSids -ForbiddenRights $ForbiddenRights -RequireProtectedAcl:$RequireProtectedAcl
    $acl = Get-Acl -LiteralPath $Item.FullName -ErrorAction Stop
    $descriptor = [Security.AccessControl.RawSecurityDescriptor]::new($acl.GetSecurityDescriptorBinaryForm(), 0)
    if ($null -eq $descriptor.DiscretionaryAcl -or
        -not ($descriptor.ControlFlags -band [Security.AccessControl.ControlFlags]::DiscretionaryAclPresent)) {
        throw 'Deja v2 requires a discretionary ACL.'
    }
    foreach ($ace in $descriptor.DiscretionaryAcl) {
        $privateTree = $ForbiddenRights -eq [Security.AccessControl.FileSystemRights]::FullControl
        if (-not $privateTree -and (([int]$ace.AceFlags -band [int][Security.AccessControl.AceFlags]::InheritOnly) -ne 0)) {
            continue # Common ancestors can grant inherited access to unrelated children.
        }
        if ($ace -isnot [Security.AccessControl.CommonAce] -or $ace.IsCallback -or
            $ace.AceType -notin @('AccessAllowed', 'AccessDenied')) {
            throw 'Deja v2 requires an auditable discretionary ACL.'
        }
        if ($ace.AceType -ne 'AccessAllowed' -or $ace.SecurityIdentifier.Value -in $TrustedSids) { continue }
        # .NET FileSystemRights does not enumerate the generic access mask bits.
        $genericWriteOrAll = 0x50000000
        if (($ace.AccessMask -band $genericWriteOrAll) -or
            ($privateTree -and $ace.AccessMask -ne 0)) {
            throw 'Deja v2 grants access to another principal.'
        }
    }
}

function Assert-DejaV2AclReceipt($Directories, $Receipt) {
    if (@($Receipt.PSObject.Properties).Count -ne 3) { throw 'Unexpected Deja v2 ACL receipt.' }
    $sections = [Security.AccessControl.AccessControlSections]'Owner,Access'
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        foreach ($name in $Directories.Keys) {
            $acl = Get-Acl -LiteralPath $Directories[$name].FullName -ErrorAction Stop
            $sddl = $acl.GetSecurityDescriptorSddlForm($sections)
            $digest = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($sddl))).Replace('-','').ToLowerInvariant()
            if ($digest -cne $Receipt.$name) { throw 'Deja v2 installation ACL changed.' }
        }
    } finally { $hash.Dispose() }
}

function Get-DejaV2Python([string]$Requested) {
    $local = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
    $pinned = Join-Path $local 'Programs\Python\Python313\python.exe'
    if ($Requested -and [IO.Path]::GetFullPath($Requested) -ine $pinned) { throw 'Unexpected Deja v2 base Python.' }
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
    . (Join-Path $PSScriptRoot '../../ops/runtime/mcp/shared-auth-probe.ps1')
    $null = Get-McpIngressPythonPath -InterpreterPath $pinned
    $binary = Get-DejaPhysicalGitItem $pinned
    $mutate = [Security.AccessControl.FileSystemRights]'Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    Assert-DejaV2Acl -Item $binary.Directory -TrustedSids @(Get-McpPilotTrustedSids) -ForbiddenRights $mutate
    return $binary
}

function Assert-DejaV2Registration([string]$Selector) {
    if ($Selector -cnotmatch '\Abioetl-v2-[a-z0-9][a-z0-9-]{0,37}\z') { throw 'Invalid Deja v2 selector.' }
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
    . (Join-Path $PSScriptRoot '../../ops/runtime/mcp/shared-auth-probe.ps1')
    $root = Get-DejaPhysicalGitItem 'C:\ProgramData\pc-agent\bioetl-deja-v2'
    $trusted = @(Get-McpPilotTrustedSids)
    $systemOwners = $trusted + 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
    $replace = [Security.AccessControl.FileSystemRights]'DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    for ($parent = $root.Parent; $null -ne $parent; $parent = $parent.Parent) {
        $rights = $replace
        if ($null -ne $parent.Parent) { $rights = $rights -bor [Security.AccessControl.FileSystemRights]::Delete }
        Assert-DejaV2Acl -Item $parent -TrustedSids $systemOwners -ForbiddenRights $rights
    }
    $directories = [ordered]@{
        root = $root
        owner = Get-DejaPhysicalGitItem (Join-Path $root.FullName 'owner')
        profiles = Get-DejaPhysicalGitItem (Join-Path $root.FullName 'profiles')
    }
    $state = Get-DejaPhysicalGitItem (Join-Path $directories.profiles.FullName $Selector)
    foreach ($directory in @($directories.Values) + @($state)) {
        if (-not $directory.PSIsContainer) { throw 'Invalid Deja v2 directory.' }
        Assert-DejaV2Acl -Item $directory -TrustedSids $trusted -ForbiddenRights FullControl -RequireProtectedAcl
    }
    $releaseFile = Get-DejaPhysicalGitItem (Join-Path $root.FullName 'release.json')
    $files = @($releaseFile)
    foreach ($name in @('deja-owner.py','fetch-owner.py','filesystem-owner.py','filesystem-provider.py','filesystem-win32.py','supervisor.py')) {
        $files += Get-DejaPhysicalGitItem (Join-Path $directories.owner.FullName $name)
    }
    foreach ($name in @('profile.json','auth.dpapi','state.json')) {
        $files += Get-DejaPhysicalGitItem (Join-Path $state.FullName $name)
    }
    foreach ($file in $files) {
        if ($file.PSIsContainer) { throw 'Invalid Deja v2 registration file.' }
        Assert-DejaV2Acl -Item $file -TrustedSids $trusted -ForbiddenRights FullControl
    }
    if ($releaseFile.Length -gt 65536) { throw 'Deja v2 release exceeds the size limit.' }
    $release = Get-Content -LiteralPath $releaseFile.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-DejaV2AclReceipt $directories $release.acl
}

if ($PSBoundParameters.ContainsKey('CheckV2Acl')) {
    if ($AttachRegistered) { throw 'Conflicting Deja operations.' }
    $null = Get-DejaV2Python
    Assert-DejaV2Registration $CheckV2Acl
    exit 0
}


$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "../../..")).Path
if ($AttachRegistered) {
    . (Join-Path $PSScriptRoot "support/run_owned_stdio.ps1")
    $profileRoot = [Environment]::GetFolderPath([Environment+SpecialFolder]::UserProfile)
    $manifestPath = Join-Path $profileRoot '.config\pc-agent\codex-routes.json'
    $manifestFile = Get-Item -LiteralPath $manifestPath -ErrorAction Stop
    if ($manifestFile.PSIsContainer -or $manifestFile.Length -gt 65536 -or
        ($manifestFile.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Registered Deja requires a regular native route manifest.'
    }
    $manifest = Get-Content -LiteralPath $manifestFile.FullName -Raw | ConvertFrom-Json
    if ($manifest.schema -ne 1) { throw 'Unknown registered Deja route schema.' }
    Assert-DejaGitCommonDirectory -Workspace $repoRoot -Expected $manifest.git_common
    $registration = $manifest.entries.deja
    $nativeArgs = @($registration.args)
    if ($nativeArgs.Count -ne 6 -or ($nativeArgs[0..2] -join ' ') -cne '-I -S -B' -or
        $nativeArgs[3] -notmatch '^[A-Za-z]:[\\/].*[\\/]deja-owner\.py$' -or
        $nativeArgs[4] -cne 'client' -or $nativeArgs[5] -cnotmatch '\A[a-z0-9_-]+\z' -or
        $registration.command -notmatch '^[A-Za-z]:[\\/].*[\\/]python\.exe$') {
        throw 'Registered Deja route does not match the project or attach policy.'
    }
    $v2Root = 'C:\ProgramData\pc-agent\bioetl-deja-v2'
    $ownerPath = [IO.Path]::GetFullPath($nativeArgs[3])
    if ($nativeArgs[5] -clike 'bioetl-v2-*' -or $nativeArgs[5] -ceq 'bioetl-v2' -or
        $ownerPath.StartsWith($v2Root + '\', [StringComparison]::OrdinalIgnoreCase)) {
        if ($nativeArgs[5] -cnotmatch '\Abioetl-v2-[a-z0-9][a-z0-9-]{0,37}\z' -or
            $ownerPath -ine (Join-Path $v2Root 'owner\deja-owner.py')) {
            throw 'Deja v2 owner and selector must match.'
        }
        $null = Get-DejaV2Python $registration.command
    }

    $python = Get-Item -LiteralPath $registration.command -ErrorAction Stop
    if ($python.PSIsContainer -or ($python.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        (Get-AuthenticodeSignature -LiteralPath $python.FullName -ErrorAction Stop).Status -ne 'Valid') {
        throw 'Registered Deja requires a signed base Python.'
    }
    $bootstrap = @'
from pathlib import Path
import sys

workspace = Path(sys.argv[1])
sys.path.insert(0, str(workspace))
from scripts.ops.runtime.mcp.shared_deja_owner import run_registered_deja_stdio
raise SystemExit(run_registered_deja_stdio(workspace))
'@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($bootstrap))
    $eval = "exec(__import__('base64').b64decode('$encoded'))"
    $arguments = '-I -S -B -c "' + $eval + '" "' + $repoRoot + '"'
    exit (Invoke-OwnedMcpStdio -Python $python.FullName -Arguments $arguments)
}
. (Join-Path $PSScriptRoot "support/load_repo_env.ps1")
$env:BIOETL_SKIP_ENV_LOCAL = "1"
Import-BioetlRepoEnv -RepoRoot $repoRoot
Remove-Item Env:BIOETL_SKIP_ENV_LOCAL -ErrorAction SilentlyContinue
. (Join-Path $PSScriptRoot "support/token_validation.ps1")

if (-not $env:NPM_CONFIG_CACHE) {
    $env:NPM_CONFIG_CACHE = Join-Path $repoRoot ".cache/npm-cache"
}

# Auto-recall path configuration
$env:DEJA_AUTO_RECALL_PATH = Join-Path $repoRoot "AGENTS.md"

Exit-McpValidateOnly -ServerName "deja"

# Package: @vshulcz/deja-vu (bin: deja). MCP transport is the `mcp` subcommand
# (not `--stdio` — that flag is invalid for this CLI).
& npx -y "@vshulcz/deja-vu@0.17.0" mcp
exit $LASTEXITCODE
