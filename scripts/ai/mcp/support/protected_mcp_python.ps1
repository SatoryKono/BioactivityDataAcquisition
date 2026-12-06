#Requires -Version 5.1

function Assert-ProtectedMcpAcl {
    param(
        [IO.FileSystemInfo]$Item, [string[]]$TrustedSids,
        [Security.AccessControl.FileSystemRights]$ForbiddenRights, [switch]$RequireProtectedAcl
    )
    Assert-McpPilotPathAcl -Item $Item -TrustedSids $TrustedSids -ForbiddenRights $ForbiddenRights -RequireProtectedAcl:$RequireProtectedAcl
    $acl = Get-Acl -LiteralPath $Item.FullName -ErrorAction Stop
    $descriptor = [Security.AccessControl.RawSecurityDescriptor]::new($acl.GetSecurityDescriptorBinaryForm(), 0)
    if ($null -eq $descriptor.DiscretionaryAcl -or
        -not ($descriptor.ControlFlags -band [Security.AccessControl.ControlFlags]::DiscretionaryAclPresent)) {
        throw 'Protected MCP files require a discretionary ACL.'
    }
    foreach ($ace in $descriptor.DiscretionaryAcl) {
        if (([int]$ace.AceFlags -band [int][Security.AccessControl.AceFlags]::InheritOnly) -ne 0) { continue }
        if ($ace -isnot [Security.AccessControl.CommonAce] -or $ace.IsCallback -or
            $ace.AceType -notin @('AccessAllowed','AccessDenied')) { throw 'Unsupported protected MCP access rule.' }
        if ($ace.AceType -eq 'AccessAllowed' -and $ace.SecurityIdentifier.Value -notin $TrustedSids -and
            ($ace.AccessMask -band 0x50000000)) { throw 'Untrusted principal can modify a protected MCP file.' }
    }
}

function Assert-ProtectedMcpParentChain([IO.DirectoryInfo]$Parent, [string[]]$TrustedSids) {
    $systemOwners = $TrustedSids + 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
    $replace = [Security.AccessControl.FileSystemRights]'DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    for ($dir = $Parent; $null -ne $dir; $dir = $dir.Parent) {
        $rights = $replace
        if ($null -ne $dir.Parent) { $rights = $rights -bor [Security.AccessControl.FileSystemRights]::Delete }
        Assert-ProtectedMcpAcl -Item $dir -TrustedSids $systemOwners -ForbiddenRights $rights
    }
}

function Get-ProtectedMcpPython {
    # The digest binds every filename and byte in the PSF 3.13.7 embeddable
    # distribution, including the stdlib zip, DLLs and isolated path settings.
    $root = Get-Item -LiteralPath 'C:\ProgramData\pc-agent\bioetl-mcp-python-3137' -Force -ErrorAction Stop
    $runtime = Get-Item -LiteralPath (Join-Path $root.FullName 'runtime') -Force -ErrorAction Stop
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -ErrorAction Stop
    . (Join-Path $PSScriptRoot '../../../ops/runtime/mcp/shared-auth-probe.ps1')
    $trusted = @(Get-McpPilotTrustedSids)
    $mutate = [Security.AccessControl.FileSystemRights]'Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    Assert-ProtectedMcpParentChain -Parent $root.Parent -TrustedSids $trusted
    Assert-ProtectedMcpAcl -Item $root -TrustedSids $trusted -ForbiddenRights $mutate -RequireProtectedAcl
    Assert-ProtectedMcpAcl -Item $runtime -TrustedSids $trusted -ForbiddenRights $mutate

    $files = @(Get-ChildItem -LiteralPath $runtime.FullName -Force -ErrorAction Stop)
    if ($files.Count -ne 34) { throw 'Unexpected protected CPython file set.' }
    $entries = [Collections.Generic.List[string]]::new()
    foreach ($file in $files) {
        if ($file -isnot [IO.FileInfo]) { throw 'Unexpected protected CPython directory.' }
        Assert-ProtectedMcpAcl -Item $file -TrustedSids $trusted -ForbiddenRights $mutate
        $digest = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
        $entries.Add($file.Name + '=' + $digest)
    }
    $entries.Sort([StringComparer]::Ordinal)
    $bytes = [Text.Encoding]::UTF8.GetBytes(($entries -join [char]10) + [char]10)
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $actual = [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
    } finally { $hash.Dispose() }
    if ($actual -cne '38a162de1047fb652e5d4a964d23094224907c5cc787b051a5937bd65f457593') {
        throw 'Protected CPython differs from the qualified PSF distribution.'
    }
    return Get-McpIngressPythonPath -InterpreterPath (Join-Path $runtime.FullName 'python.exe')
}
