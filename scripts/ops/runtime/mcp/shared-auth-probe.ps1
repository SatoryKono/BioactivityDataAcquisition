#Requires -Version 5.1

function Assert-McpUnlinkedCacheFile([System.IO.FileInfo]$File) {
    $linked = $File.Attributes -band [IO.FileAttributes]::ReparsePoint
    for ($directory = $File.Directory; $null -ne $directory; $directory = $directory.Parent) {
        if ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint) { $linked = $true; break }
    }
    if ($linked) { throw 'Linked cache paths cannot be used for an authenticated pilot.' }
}

function Get-McpPilotProxyPath {
    param([string]$CacheDirectory, [string]$Package)

    if ($Package -cnotmatch '\Amcp-proxy@([0-9]+\.[0-9]+\.[0-9]+)\z') {
        throw 'The authenticated pilot requires an exact mcp-proxy version in the catalog.'
    }
    $version = $Matches[1]
    $cacheRoot = Get-Item -LiteralPath (Join-Path $CacheDirectory '_npx') -ErrorAction Stop
    $paths = @(foreach ($folder in (Get-ChildItem -LiteralPath $cacheRoot.FullName -Directory)) {
        $packageRoot = Join-Path $folder.FullName 'node_modules\mcp-proxy'
        $manifest = Join-Path $packageRoot 'package.json'
        if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { continue }
        Assert-McpUnlinkedCacheFile (Get-Item -LiteralPath $manifest -ErrorAction Stop)
        try {
            $packageInfo = Get-Content -LiteralPath $manifest -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        } catch {
            throw 'Could not verify a cached mcp-proxy manifest.'
        }
        if ($packageInfo.name -cne 'mcp-proxy' -or $packageInfo.version -cne $version) { continue }
        if ($packageInfo.bin.'mcp-proxy' -cne 'dist/bin/mcp-proxy.mjs') {
            throw 'Unexpected executable entry in the cached mcp-proxy manifest.'
        }
        $executable = Get-Item -LiteralPath (Join-Path $packageRoot 'dist\bin\mcp-proxy.mjs') -ErrorAction Stop
        Assert-McpUnlinkedCacheFile $executable
        $executable.FullName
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
        $buffer = [byte[]]::new(256)
        $count = 0
        while ($count -lt $buffer.Length) {
            $remaining = $TimeoutMs - [int]$timer.ElapsedMilliseconds
            if ($remaining -le 0) { return 'not_ready' }
            $stream.ReadTimeout = $remaining
            $read = $stream.Read($buffer, $count, $buffer.Length - $count)
            if ($read -eq 0) { return 'not_ready' }
            $count += $read
            $newline = [Array]::IndexOf($buffer, [byte]10, 0, $count)
            if ($newline -lt 0) { continue }
            $line = [System.Text.Encoding]::ASCII.GetString($buffer, 0, $newline)
            if ($line -notmatch '^HTTP/1\.[01] ([1-5][0-9]{2})(?:[ \r]|$)') { return 'not_ready' }
            $status = [int]$Matches[1]
            if ($status -ge 200 -and $status -lt 300) { return 'started' }
            if ($status -in @(401, 403)) { return 'auth_rejected' }
            if ($status -ge 300 -and $status -lt 400) { return 'redirect_rejected' }
            return 'not_ready'
        }
    } catch {
        return 'not_ready'
    } finally {
        $client.Dispose()
    }
    return 'not_ready'
}
