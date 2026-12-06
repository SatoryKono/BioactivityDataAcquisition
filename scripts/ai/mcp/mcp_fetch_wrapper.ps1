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

$script:FetchV2ManifestSha256 = '065730e93da9ff8ac620d9dde09fc701ade6d41053f0ec5a7c1d4de7fa8ce15e'

function Get-FetchOptionalItem([string]$Path) {
    try { return Get-Item -LiteralPath $Path -Force -ErrorAction Stop }
    catch [System.Management.Automation.ItemNotFoundException] { return $null }
}

function Assert-FetchItem([IO.FileSystemInfo]$Item, [string[]]$Trusted, [switch]$Protected) {
    if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint -or
        ($Item -is [IO.FileInfo] -and $Item.LinkType -eq 'HardLink')) {
        throw 'Linked Fetch registration files are forbidden.'
    }
    $mutate = [Security.AccessControl.FileSystemRights]'Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    Assert-ProtectedMcpAcl -Item $Item -TrustedSids $Trusted -ForbiddenRights $mutate -RequireProtectedAcl:$Protected
}

function Get-FetchFile([string]$Path, [string[]]$Trusted) {
    if ($Path -notmatch '\A[A-Za-z]:[\\/][^:]+\z') { throw 'Expected a local Fetch file.' }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($Path))
    if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') { throw 'Expected fixed NTFS storage.' }
    $file = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if ($file -isnot [IO.FileInfo]) { throw 'Expected a registered Fetch file.' }
    Assert-ProtectedMcpParentChain -Parent $file.Directory -TrustedSids $Trusted
    Assert-FetchItem $file $Trusted
    return $file
}

function Read-FetchRecord([IO.FileInfo]$File, [int]$Limit) {
    if ($File.Length -gt $Limit -or $File.Length -lt 2) { throw 'Invalid Fetch registration size.' }
    $text = Get-Content -LiteralPath $File.FullName -Raw -Encoding UTF8 -ErrorAction Stop
    if ($File.Name -ceq 'activation.json') {
        # Windows PowerShell 5.1 silently collapses duplicate JSON keys.
        if (-not ('System.Runtime.Serialization.Json.JsonReaderWriterFactory' -as [type])) {
            Add-Type -AssemblyName 'System.Runtime.Serialization, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089' -ErrorAction Stop
        }
        $reader = [System.Runtime.Serialization.Json.JsonReaderWriterFactory]::CreateJsonReader(
            [Text.Encoding]::UTF8.GetBytes($text), [Xml.XmlDictionaryReaderQuotas]::Max)
        try {
            $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
            while ($reader.Read()) {
                if ($reader.NodeType -eq 'Element' -and $reader.Depth -eq 1 -and -not $seen.Add($reader.LocalName)) {
                    throw 'Duplicate Fetch activation field.'
                }
            }
        } finally { $reader.Dispose() }
    }
    return $text | ConvertFrom-Json -ErrorAction Stop
}

function Assert-FetchFields($Record, [string[]]$Names) {
    if ($null -eq $Record -or $Record -isnot [PSCustomObject]) { throw 'Expected a Fetch registration object.' }
    $actual = @($Record.PSObject.Properties.Name)
    if ($actual.Count -ne $Names.Count -or @(Compare-Object $actual $Names -CaseSensitive).Count -ne 0) {
        throw 'Unexpected Fetch registration fields.'
    }
}

function Assert-FetchDigest([IO.FileInfo]$File, $Expected) {
    if ($Expected -isnot [string] -or $Expected -cnotmatch '\A[a-f0-9]{64}\z' -or
        (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() -cne $Expected) {
        throw 'Registered Fetch content changed.'
    }
}

function Assert-FetchOwnerSources([IO.DirectoryInfo]$Folder, $Pins, [string[]]$Trusted) {
    $names = @('fetch-owner.py','filesystem-owner.py','filesystem-provider.py','filesystem-win32.py','supervisor.py')
    Assert-FetchFields $Pins $names
    foreach ($name in $names) {
        $source = Get-FetchFile (Join-Path $Folder.FullName $name) $Trusted
        Assert-FetchDigest $source $Pins.$name
    }
}

function Get-ActiveFetchV2 {
    $fixed = 'C:\ProgramData\pc-agent\bioetl-public-fetch-v2'
    $trusted = @(Get-McpPilotTrustedSids)
    foreach ($ancestor in @('C:\ProgramData','C:\ProgramData\pc-agent')) {
        $node = Get-FetchOptionalItem $ancestor
        if ($null -eq $node) { return $null }
        if ($node -isnot [IO.DirectoryInfo]) { throw 'Invalid Fetch registry ancestor.' }
        Assert-ProtectedMcpParentChain -Parent $node -TrustedSids $trusted
    }
    $root = Get-FetchOptionalItem $fixed
    if ($null -eq $root) { return $null }
    if ($root -isnot [IO.DirectoryInfo]) { throw 'Invalid Fetch v2 registry.' }
    Assert-ProtectedMcpParentChain -Parent $root.Parent -TrustedSids $trusted
    Assert-FetchItem $root $trusted -Protected
    $marker = Get-FetchOptionalItem (Join-Path $fixed 'activation.json')
    if ($null -eq $marker) { return $null }
    if ($marker -isnot [IO.FileInfo]) { throw 'Fetch activation is not a regular file.' }
    Assert-FetchItem $marker $trusted
    $selection = Read-FetchRecord $marker 4096
    Assert-FetchFields $selection @('schema','state','release_sha256','python_release_sha256')
    if (($selection.schema -isnot [int] -and $selection.schema -isnot [long]) -or
        $selection.schema -ne 2 -or $selection.state -isnot [string] -or $selection.state -cne 'active') { throw 'Unknown Fetch activation.' }
    $releaseFile = Get-FetchFile (Join-Path $fixed 'release.json') $trusted
    Assert-FetchDigest $releaseFile $selection.release_sha256
    $release = Read-FetchRecord $releaseFile 65536
    if (($release.schema -isnot [int] -and $release.schema -isnot [long]) -or
        $release.schema -ne 2 -or $release.version -isnot [string] -or $release.version -cne '2026.12.04.1' -or
        $release.policy -isnot [string] -or $release.policy -cne 'public-fetch-v1' -or
        $release.python_release_sha256 -isnot [string] -or $release.python_release_sha256 -cne $selection.python_release_sha256 -or
        $release.runtime_manifest_sha256 -isnot [string] -or $release.runtime_manifest_sha256 -cne $script:FetchV2ManifestSha256) {
        throw 'Unsupported Fetch release.'
    }
    $pythonRelease = Get-FetchFile 'C:\ProgramData\pc-agent\bioetl-mcp-python-3137\release.json' $trusted
    Assert-FetchDigest $pythonRelease $selection.python_release_sha256
    $owner = Get-FetchFile (Join-Path $fixed 'owner\fetch-owner.py') $trusted
    Assert-FetchItem $owner.Directory $trusted
    Assert-FetchOwnerSources $owner.Directory $release.source_sha256 $trusted
    $stage = Get-FetchFile (Join-Path $fixed 'stage\pinned-public-fetch-runtime.json') $trusted
    Assert-FetchItem $stage.Directory $trusted
    Assert-FetchDigest $stage $release.runtime_manifest_sha256
    return [PSCustomObject]@{owner=$owner.FullName; python=(Get-ProtectedMcpPython)}
}

function Assert-FetchLegacyTree([IO.DirectoryInfo]$Folder, [string[]]$Trusted) {
    $pending = [Collections.Generic.Stack[IO.FileSystemInfo]]::new()
    $pending.Push($Folder)
    while ($pending.Count) {
        $item = $pending.Pop()
        Assert-FetchItem $item $trusted
        if ($item -is [IO.DirectoryInfo]) {
            foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force -ErrorAction Stop) {
                $pending.Push($child)
            }
        }
    }
}

function Assert-FetchLegacyStage([IO.FileInfo]$Owner, $registration, [string[]]$Trusted) {
    # Registered generations use either a fixed literal stage or an owner sibling.
    # Parse only these forms after the registration's owner-source digest passed.
    if ($Owner.Length -gt 262144) { throw 'Unexpected legacy Fetch source size.' }
    $line = @(Get-Content -LiteralPath $Owner.FullName -Encoding UTF8 | Where-Object { $_ -cmatch '^STAGE\s*=' })
    if ($line.Count -ne 1) { throw 'Unknown legacy Fetch stage.' }
    if ($line[0] -ceq 'STAGE = (HERE.parent / "stage")') {
        $folder = Join-Path $Owner.Directory.Parent.FullName 'stage'
    } elseif ($line[0] -cmatch '^STAGE = Path\("([A-Za-z]:/[^"\\:]+)"\)$') {
        $folder = $Matches[1]
    } else { throw 'Unknown legacy Fetch stage.' }
    $manifest = Get-FetchFile (Join-Path $folder 'pinned-public-fetch-runtime.json') $Trusted
    Assert-FetchDigest $manifest $registration.runtime_manifest
    $record = Read-FetchRecord $manifest 2097152
    $verifier = Get-FetchFile (Join-Path $folder 'pin-public-fetch-runtime.py') $Trusted
    Assert-FetchDigest $verifier $record.files.'pin-public-fetch-runtime.py'
    # The qualified verifier measures all importable stage bytes when the owner starts.
    Assert-FetchLegacyTree $manifest.Directory $Trusted
}

function Assert-FetchLegacySearchPaths([IO.DirectoryInfo]$Directory) {
    foreach ($settings in @(Get-ChildItem -LiteralPath $Directory.FullName -Filter '*._pth' -File -Force)) {
        if ($settings.Length -gt 4096) { throw 'Unexpected legacy Python path configuration.' }
        foreach ($line in Get-Content -LiteralPath $settings.FullName -ErrorAction Stop) {
            $entry = $line.Trim()
            if (-not $entry -or $entry.StartsWith('#') -or $entry -ceq '.') { continue }
            if ($entry -cnotmatch '\A[a-zA-Z0-9_-]+(?:\.zip)?\z') { throw 'External legacy Python import path.' }
        }
    }
}

function Get-VerifiedLegacyFetch {
    $local = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
    if (-not $local -or ($env:LOCALAPPDATA -and [IO.Path]::GetFullPath($env:LOCALAPPDATA) -ine $local)) {
        throw 'Unexpected Fetch profile location.'
    }
    $trusted = @(Get-McpPilotTrustedSids)
    $relative = 'pc-agent/mcp-shared/public-fetch-v1/project-launcher.json'
    $descriptor = Get-FetchFile (Join-Path $local $relative) $trusted
    Assert-FetchItem $descriptor.Directory $trusted -Protected
    $launcher = Resolve-OwnedMcpLauncherOrExit -LauncherRelativePath $relative -Policy 'public-fetch-v1' -OwnerPathPattern '^[A-Za-z]:[\\/].*[\\/]fetch-owner\.py$' -MissingOwnerMessage 'Fetch MCP requires the registered Windows owner.'
    $owner = Get-FetchFile $launcher.owner $trusted
    if ($owner.FullName.StartsWith('C:\ProgramData\pc-agent\bioetl-public-fetch-v2\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Fetch v2 requires its protected activation record.'
    }
    $registration = Read-FetchRecord (Get-FetchFile (Join-Path $descriptor.Directory.FullName 'profile.json') $trusted) 65536
    if ($registration.policy -cne 'public-fetch-v1' -or $registration.runtime_manifest -cnotmatch '\A[a-f0-9]{64}\z') {
        throw 'Invalid legacy Fetch registration.'
    }
    Assert-FetchOwnerSources $owner.Directory $registration.sources $trusted
    Assert-FetchLegacyStage $owner $registration $trusted
    $python = Get-McpIngressPythonPath -InterpreterPath $launcher.python
    $pythonFile = Get-FetchFile $python $trusted
    Assert-FetchLegacyTree $pythonFile.Directory $trusted
    foreach ($folder in @($pythonFile.Directory, $pythonFile.Directory.Parent)) {
        if ($folder -and (Get-FetchOptionalItem (Join-Path $folder.FullName 'pyvenv.cfg'))) {
            throw 'A registered legacy owner must use its qualified base Python.'
        }
    }
    Assert-FetchLegacySearchPaths $pythonFile.Directory
    return [PSCustomObject]@{owner=$owner.FullName; python=$pythonFile.FullName}
}

function Get-RegisteredFetchLauncher {
    $v2 = Get-ActiveFetchV2
    if ($null -ne $v2) { return $v2 }
    return Get-VerifiedLegacyFetch
}

try {
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -ErrorAction Stop
    . (Join-Path $PSScriptRoot '../../ops/runtime/mcp/shared-auth-probe.ps1')
    . (Join-Path $PSScriptRoot 'support/protected_mcp_python.ps1')
    $launcher = Get-RegisteredFetchLauncher
} catch {
    [Console]::Error.WriteLine('Fetch MCP requires the registered Windows owner and a verified runtime.')
    exit 1
}
$adapterArgs = '-I -S -B "' + $launcher.owner + '" client'
exit (Invoke-OwnedMcpStdio -Python $launcher.python -Arguments $adapterArgs)
