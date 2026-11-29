#Requires -Version 5.1

function Get-McpPilotTrustedSids {
    @(
        [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        'S-1-5-18'     # SYSTEM
        'S-1-5-32-544' # Administrators
    )
}

function Assert-McpPilotPathAcl {
    param(
        [IO.FileSystemInfo]$Item,
        [string[]]$TrustedSids,
        [Security.AccessControl.FileSystemRights]$ForbiddenRights,
        [switch]$RequireProtectedAcl
    )

    if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Linked paths cannot be used for an authenticated pilot.'
    }
    $acl = Get-Acl -LiteralPath $Item.FullName -ErrorAction Stop
    $sidType = [Security.Principal.SecurityIdentifier]
    if ($acl.GetOwner($sidType).Value -notin $TrustedSids -or ($RequireProtectedAcl -and -not $acl.AreAccessRulesProtected)) {
        throw 'The authenticated pilot path requires a trusted owner and a private cache root.'
    }
    foreach ($rule in $acl.GetAccessRules($true, $true, $sidType)) {
        if ($rule.AccessControlType -eq 'Allow' -and
            $rule.IdentityReference.Value -notin $TrustedSids -and
            -not ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) -and
            ($rule.FileSystemRights -band $ForbiddenRights)) {
            throw 'The authenticated pilot path grants access to an untrusted principal.'
        }
    }
}

function Assert-McpPilotParentChain([IO.DirectoryInfo]$Parent, [string[]]$TrustedSids) {
    # A parent can replace an otherwise private child through DELETE_CHILD.
    # TrustedInstaller owns protected system ancestors on Windows.
    $systemSids = $TrustedSids + 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
    $replaceRights = [Security.AccessControl.FileSystemRights]'DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    for ($directory = $Parent; $null -ne $directory; $directory = $directory.Parent) {
        # A volume root has no parent from which it could be removed.
        $rights = $replaceRights
        if ($null -ne $directory.Parent) {
            $rights = $rights -bor [Security.AccessControl.FileSystemRights]::Delete
        }
        Assert-McpPilotPathAcl -Item $directory -TrustedSids $systemSids -ForbiddenRights $rights
    }
}

function Assert-McpPilotCacheTree([IO.DirectoryInfo]$Root, [string[]]$TrustedSids) {
    $writeRights = [Security.AccessControl.FileSystemRights]'Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    $pending = [Collections.Generic.Stack[IO.FileSystemInfo]]::new()
    $pending.Push($Root)
    while ($pending.Count) {
        $item = $pending.Pop()
        Assert-McpPilotPathAcl -Item $item -TrustedSids $TrustedSids -ForbiddenRights $writeRights
        if ($item -is [IO.DirectoryInfo]) {
            foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force -ErrorAction Stop) {
                $pending.Push($child)
            }
        }
    }
}

function Get-McpPilotNodePath {
    $command = Get-Command node.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    $node = Get-Item -LiteralPath $command.Source -Force -ErrorAction Stop
    $trusted = Get-McpPilotTrustedSids
    $writeRights = [Security.AccessControl.FileSystemRights]'Write, Delete, ChangePermissions, TakeOwnership'
    Assert-McpPilotParentChain -Parent $node.Directory -TrustedSids $trusted
    Assert-McpPilotPathAcl -Item $node -TrustedSids $trusted -ForbiddenRights $writeRights
    if ($node.VersionInfo.OriginalFilename -ne 'node.exe' -or $node.VersionInfo.ProductName -ne 'Node.js' -or
        (Get-AuthenticodeSignature -LiteralPath $node.FullName -ErrorAction Stop).Status -ne 'Valid') {
        throw 'The authenticated pilot requires a signed Node.js executable.'
    }
    return $node.FullName
}

function Get-McpCachedProxyCandidate([IO.DirectoryInfo]$Folder, [string]$Version) {
    $packageRoot = Join-Path $Folder.FullName 'node_modules\mcp-proxy'
    $manifest = Join-Path $packageRoot 'package.json'
    if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { return }
    try {
        $packageInfo = Get-Content -LiteralPath $manifest -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw 'Could not verify a cached mcp-proxy manifest.'
    }
    if ($packageInfo.name -cne 'mcp-proxy' -or $packageInfo.version -cne $Version) { return }
    if ($packageInfo.bin.'mcp-proxy' -cne 'dist/bin/mcp-proxy.mjs') {
        throw 'Unexpected executable entry in the cached mcp-proxy manifest.'
    }
    $executable = Get-Item -LiteralPath (Join-Path $packageRoot 'dist\bin\mcp-proxy.mjs') -ErrorAction Stop
    if ($executable -isnot [IO.FileInfo]) { throw 'Unexpected cached mcp-proxy executable type.' }
    return $executable.FullName
}

function Get-McpPilotProxyPath {
    param([string]$CacheDirectory, [string]$Package)

    if ($Package -cnotmatch '\Amcp-proxy@([0-9]+\.[0-9]+\.[0-9]+)\z') {
        throw 'The authenticated pilot requires an exact mcp-proxy version in the catalog.'
    }
    $version = $Matches[1]
    if ($CacheDirectory -notmatch '\A[A-Za-z]:[\\/]') {
        throw 'The authenticated pilot cache must be an absolute local directory.'
    }
    $cache = Get-Item -LiteralPath $CacheDirectory -Force -ErrorAction Stop
    if ($cache -isnot [IO.DirectoryInfo] -or $null -eq $cache.Parent) {
        throw 'The authenticated pilot requires a dedicated private cache directory.'
    }
    $drive = [IO.DriveInfo]::new($cache.Root.FullName)
    if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {
        throw 'The authenticated pilot cache must be on a local NTFS volume.'
    }
    $trusted = Get-McpPilotTrustedSids
    Assert-McpPilotParentChain -Parent $cache.Parent -TrustedSids $trusted
    Assert-McpPilotPathAcl -Item $cache -TrustedSids $trusted -ForbiddenRights FullControl -RequireProtectedAcl
    $cacheRoot = Get-Item -LiteralPath (Join-Path $cache.FullName '_npx') -Force -ErrorAction Stop
    if ($cacheRoot -isnot [IO.DirectoryInfo]) { throw 'The authenticated pilot cache has no package directory.' }
    Assert-McpPilotCacheTree -Root $cacheRoot -TrustedSids $trusted
    $paths = @(foreach ($folder in (Get-ChildItem -LiteralPath $cacheRoot.FullName -Directory -Force -ErrorAction Stop)) {
        Get-McpCachedProxyCandidate -Folder $folder -Version $version
    })
    if ($paths.Count -ne 1) {
        throw 'Prepare one unambiguous cached copy of the pinned mcp-proxy before loading the temporary key.'
    }
    return $paths[0]
}

function Test-McpConnectionOwner {
    param(
        [int]$ServerPort,
        [int]$ClientPort,
        [System.Diagnostics.Process]$Launcher
    )

    # The accepted socket identifies the recipient of this request. A lookup
    # of the listening port followed by a fresh connection would allow a race.
    try {
        if ($Launcher.HasExited) { return $false }
        $connections = @(Get-NetTCPConnection -State Established `
            -LocalAddress '127.0.0.1' -RemoteAddress '127.0.0.1' `
            -LocalPort $ServerPort -RemotePort $ClientPort -ErrorAction Stop)
        return ($connections.Count -eq 1 -and $connections[0].OwningProcess -eq $Launcher.Id -and -not $Launcher.HasExited)
    } catch {
        return $false
    }
}

function Read-McpReadinessStatusLine([IO.Stream]$Stream, [Diagnostics.Stopwatch]$Timer, [int]$TimeoutMs) {
    $buffer = [byte[]]::new(256)
    $count = 0
    while ($count -lt $buffer.Length) {
        $remaining = $TimeoutMs - [int]$Timer.ElapsedMilliseconds
        if ($remaining -le 0) { return }
        $Stream.ReadTimeout = $remaining
        $read = $Stream.Read($buffer, $count, $buffer.Length - $count)
        if ($read -eq 0) { return }
        $count += $read
        $newline = [Array]::IndexOf($buffer, [byte]10, 0, $count)
        if ($newline -ge 0) { return [System.Text.Encoding]::ASCII.GetString($buffer, 0, $newline) }
    }
}

function Get-McpReadinessStatus([string]$StatusLine) {
    if ($StatusLine -notmatch '^HTTP/1\.[01] ([1-5][0-9]{2})(?:[ \r]|$)') { return 'not_ready' }
    $status = [int]$Matches[1]
    if ($status -ge 200 -and $status -lt 300) { return 'started' }
    if ($status -in @(401, 403)) { return 'auth_rejected' }
    if ($status -ge 300 -and $status -lt 400) { return 'redirect_rejected' }
    return 'not_ready'
}

function Get-McpAuthenticatedReadiness {
    param(
        [int]$Port,
        [System.Diagnostics.Process]$Launcher,
        [string]$ApiKey,
        [int]$TimeoutMs = 5000
    )

    if ($ApiKey -cnotmatch '\A[A-Za-z0-9_-]+\z') { return 'invalid_key_format' }
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $client = [System.Net.Sockets.TcpClient]::new([System.Net.Sockets.AddressFamily]::InterNetwork)
    try {
        $connection = $client.ConnectAsync([System.Net.IPAddress]::Loopback, $Port)
        if (-not $connection.Wait($TimeoutMs)) { return 'not_ready' }
        $sourcePort = $client.Client.LocalEndPoint.Port
        if (-not (Test-McpConnectionOwner -ServerPort $Port -ClientPort $sourcePort -Launcher $Launcher)) {
            return 'listener_unverified'
        }

        $remaining = $TimeoutMs - [int]$timer.ElapsedMilliseconds
        if ($remaining -le 0) { return 'not_ready' }
        $stream = $client.GetStream()
        $stream.WriteTimeout = $remaining
        # /ping is unauthenticated in the pinned proxy. Initialize the actual
        # MCP endpoint on this socket and read only the bounded status line.
        $body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"bioetl-pilot-readiness","version":"1"}}}'
        $headers = @(
            'POST /mcp HTTP/1.1'
            "Host: 127.0.0.1:$Port"
            "X-API-Key: $ApiKey"
            'Accept: application/json, text/event-stream'
            'Content-Type: application/json'
            "Content-Length: $($body.Length)"
            'Connection: close'
        )
        $request = ($headers -join "`r`n") + "`r`n`r`n" + $body
        $bytes = [System.Text.Encoding]::ASCII.GetBytes($request)
        $stream.Write($bytes, 0, $bytes.Length)
        $statusLine = Read-McpReadinessStatusLine -Stream $stream -Timer $timer -TimeoutMs $TimeoutMs
        return Get-McpReadinessStatus -StatusLine $statusLine
    } catch {
        return 'not_ready'
    } finally {
        $client.Dispose()
    }
}
