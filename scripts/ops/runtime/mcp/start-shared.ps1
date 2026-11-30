#Requires -Version 5.1
<#
.SYNOPSIS
  Start BioETL shared MCP plane (stdio wrappers behind mcp-proxy Streamable HTTP).

.DESCRIPTION
  For each entry in shared-servers.json, if the port is free, start:
    npx -y mcp-proxy@PIN --port N --server stream -- <wrapper>
  Logs under logs/mcp-shared/; status in logs/mcp-shared/status.json.
  Does not touch bioetl / bioetl-neo4j compose stacks.

  The default and -Daily select daily catalog entries. Use -All to include
  optional servers or -Servers to select specific entries. Grok daily should
  use url http://127.0.0.1:8820/mcp rather
  than a second stdio github process.

  W1.2 hardening:
  - Sequential start (one server at a time)
  - Pre-warm mcp-proxy package once
  - Shared NPM_CONFIG_CACHE under logs/mcp-shared/npm-cache
  - One retry on early process exit

.EXAMPLE
  .\scripts\ops\runtime\mcp\start-shared.ps1
  .\scripts\ops\runtime\mcp\start-shared.ps1 -Daily
  .\scripts\ops\runtime\mcp\start-shared.ps1 -Servers adr-analysis,deja

  Authenticated pilot on an approved single-user host (clients send X-API-Key):
    .\scripts\ops\runtime\mcp\start-shared.ps1 -Servers filesystem -AuthenticatedPilot -PilotProxyCache $privateCache
#>
[CmdletBinding()]
param(
    [string[]]$Servers = @(),
    [switch]$Daily,
    [switch]$All,
    # Show the selected servers without probing ports or changing state.
    [switch]$DryRun,
    # Opt in to one exceptional launch with a temporary key in proxy argv.
    [switch]$AuthenticatedPilot,
    # Pass the protected route key through the proxy process environment.
    [switch]$EnvironmentAuthenticated,
    # Existing pc-agent HTTP owner registration for this exact workspace.
    [ValidatePattern('\A[a-f0-9]{64}\z')]
    [string]$ManagedOwnerProfile,
    # Optional signed base interpreter from an owner-controlled installation.
    [string]$ManagedPythonPath,
    # Explicit, measured Windows Fetch environment for the protected Fetch route.
    [string]$QualifiedFetchRuntime,
    # Host cold-start (npx + wrapper) often exceeds 12s; /ping is the success signal.
    [int]$SettleSeconds = 25,
    [int]$MaxAttempts = 2,
    [switch]$SkipPrewarm,
    # Bind host for mcp-proxy (default loopback only).
    [ValidateSet('127.0.0.1', 'localhost')]
    [string]$BindHost = '127.0.0.1',
    # Dedicated private cache with the pinned package installed without a key.
    [string]$PilotProxyCache
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path

$catalogPath = Join-Path $PSScriptRoot 'shared-servers.json'
if (-not (Test-Path $catalogPath)) {
    Write-Error "Missing catalog: $catalogPath"
    exit 1
}
$catalog = Get-Content $catalogPath -Raw | ConvertFrom-Json
$ordered = @($catalog.servers.PSObject.Properties.Name | Sort-Object {
    $entry = $catalog.servers.$_
    if ($entry.PSObject.Properties.Name -contains 'priority') { [int]$entry.priority } else { 100 }
}, { $_ })
$want = @($Servers | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($All -and ($Daily -or $want.Count -gt 0)) {
    throw '-All cannot be combined with -Daily or -Servers.'
}
$unknown = @($want | Where-Object { $ordered -notcontains $_ })
if ($unknown.Count -gt 0) {
    throw "Unknown shared MCP servers: $($unknown -join ', ')"
}
$apiKey = [string]$env:BIOETL_MCP_SHARED_API_KEY
$protectedLaunch = $AuthenticatedPilot -or $EnvironmentAuthenticated
$managedOwner = $PSBoundParameters.ContainsKey('ManagedOwnerProfile')
if ($DryRun -and -not [string]::IsNullOrEmpty($apiKey)) {
    throw '-DryRun is unavailable with a shared MCP API key present.'
}
if ($AuthenticatedPilot -and $EnvironmentAuthenticated) {
    throw '-AuthenticatedPilot and -EnvironmentAuthenticated are mutually exclusive.'
}
if ($managedOwner -and (-not $EnvironmentAuthenticated -or $PSBoundParameters.ContainsKey('PilotProxyCache'))) {
    throw '-ManagedOwnerProfile requires -EnvironmentAuthenticated and no proxy cache.'
}
if ($PSBoundParameters.ContainsKey('ManagedPythonPath') -and -not $managedOwner) {
    throw '-ManagedPythonPath requires -ManagedOwnerProfile.'
}
if ($PSBoundParameters.ContainsKey('QualifiedFetchRuntime') -and
    (-not $EnvironmentAuthenticated -or $want.Count -ne 1 -or $want[0] -ne 'fetch' -or
        $QualifiedFetchRuntime -notmatch '\A[A-Za-z]:[\\/]')) {
    throw '-QualifiedFetchRuntime requires one environment-authenticated Fetch route and an absolute local path.'
}
if ($protectedLaunch) {
    if ($DryRun -or $WhatIfPreference -or $Daily -or $All -or $want.Count -ne 1 -or $BindHost -ne '127.0.0.1') {
        throw 'Authenticated launch requires one explicit -Servers entry on 127.0.0.1.'
    }
    if ($managedOwner -and $want[0] -notin @('github', 'adr-analysis', 'code-analyzer')) {
        throw '-ManagedOwnerProfile requires a registered HTTP owner route.'
    }
    if ($EnvironmentAuthenticated -and -not $managedOwner -and $want[0] -notin @('filesystem', 'fetch', 'deja')) {
        throw '-EnvironmentAuthenticated requires a registered read-only stdio route or an explicit HTTP owner profile.'
    }
    # The approval covers one of the recovery program's read-only routes.
    $pilotRoutes = @('filesystem', 'fetch', 'github', 'context7', 'ast-grep', 'deja', 'adr-analysis', 'code-analyzer')
    if ($want[0] -notin $pilotRoutes -or $catalog.servers.($want[0]).launch_mode -in @('windows_docker_streaming', 'windows_npx_streaming')) {
        throw 'The selected server is outside the authenticated read-only proxy pilot.'
    }
    # Keep the temporary key safe as a cmd argument and an HTTP header value.
    if ($apiKey -cnotmatch '\A[A-Za-z0-9_-]+\z') {
        throw 'The authenticated pilot requires a nonempty temporary base64url key.'
    }
    if (-not $managedOwner -and [string]::IsNullOrWhiteSpace($PilotProxyCache)) {
        throw 'Authenticated launch requires an explicit -PilotProxyCache.'
    }
    . (Join-Path $PSScriptRoot 'shared-auth-probe.ps1')
} elseif ($PSBoundParameters.ContainsKey('PilotProxyCache')) {
    throw '-PilotProxyCache requires an authenticated launch mode.'
} elseif (-not [string]::IsNullOrWhiteSpace($apiKey)) {
    throw 'A shared MCP API key requires an explicit authenticated launch mode.'
}
$selected = if ($want.Count -gt 0) {
    $ordered | Where-Object { $want -contains $_ }
} elseif ($All) {
    $ordered
} else {
    $ordered | Where-Object {
        $entry = $catalog.servers.$_
        -not ($entry.PSObject.Properties.Name -contains 'daily') -or [bool]$entry.daily
    }
}
if ($DryRun) {
    $selected | ForEach-Object { Write-Output $_ }
    exit 0
}
Set-Location $Root
$nativeStreamingPorts = @(
    $catalog.servers.PSObject.Properties |
        Where-Object { [string]$_.Value.launch_mode -in @('windows_docker_streaming', 'windows_npx_streaming') } |
        ForEach-Object { [int]$_.Value.port }
)
$proxyPkg = [string]$catalog.proxy_package
if ([string]::IsNullOrWhiteSpace($proxyPkg)) { $proxyPkg = 'mcp-proxy@6.5.4' }

$logDir = Join-Path $Root 'logs\mcp-shared'
$npmCache = Join-Path $logDir 'npm-cache'
if ($managedOwner) {
    $launchExecutable = Get-McpIngressPythonPath -ProjectRoot $Root -InterpreterPath $ManagedPythonPath
} elseif ($protectedLaunch) {
    # npm diagnostics can record child argv. Qualify the installed package and
    # its Node executable before starting a process that receives the key.
    $pilotProxy = Get-McpPilotProxyPath -CacheDirectory $PilotProxyCache -Package $proxyPkg
    $launchExecutable = Get-McpPilotNodePath
    $npmCache = (Get-Item -LiteralPath $PilotProxyCache).FullName
}
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$pidDir = Join-Path $logDir 'pids'
New-Item -ItemType Directory -Force -Path $pidDir | Out-Null
if (-not $protectedLaunch) { New-Item -ItemType Directory -Force -Path $npmCache | Out-Null }
$launcherMutex = New-Object System.Threading.Mutex($false, 'Local\BioETL-MCP-Shared-Launcher')
if (-not $launcherMutex.WaitOne([TimeSpan]::FromMinutes(15))) {
    Write-Error 'Timed out waiting for the shared MCP launcher singleton lock.'
    exit 1
}

function Test-PortOpen {
    param([int]$Port, [int]$WaitMs = 300)
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne($WaitMs)
        if ($ok -and $client.Connected) {
            try {
                $client.EndConnect($iar)
            } catch {
                Write-Verbose "TCP EndConnect failed on port ${Port}: $($_.Exception.Message)"
            }
            $client.Close()
            return $true
        }
        try {
            $client.Close()
        } catch {
            Write-Verbose "TCP client close failed on port ${Port}: $($_.Exception.Message)"
        }
        return $false
    } catch {
        Write-Verbose "TCP probe failed on port ${Port}: $($_.Exception.Message)"
        return $false
    }
}

function Test-McpPing {
    param([int]$Port, [int]$TimeoutSec = 2)
    # Preferred ready gate: mcp-proxy /ping (not TCP-only).
    try {
        $uri = "http://127.0.0.1:$Port/ping"
        $req = [System.Net.HttpWebRequest]::Create($uri)
        $req.Method = 'GET'
        $req.Proxy = $null
        $req.AllowAutoRedirect = $false
        # A loopback port alone does not identify an authenticated proxy.
        $req.Timeout = [Math]::Max(500, $TimeoutSec * 1000)
        $req.ReadWriteTimeout = $req.Timeout
        $resp = $req.GetResponse()
        try {
            $code = [int]$resp.StatusCode
            return ($code -ge 200 -and $code -lt 300)
        } finally {
            $resp.Close()
        }
    } catch {
        return $false
    }
}

function Test-McpReady {
    param([int]$Port)
    if ($nativeStreamingPorts -contains $Port) {
        return (Test-PortOpen -Port $Port)
    }
    return (Test-McpPing -Port $Port)
}

function Stop-McpProcessTree {
    param($Proc)
    if ($null -eq $Proc) { return }
    try {
        if ($Proc.HasExited) { return }
    } catch {
        Write-Verbose "Process HasExited probe failed: $($_.Exception.Message)"
        return
    }
    try {
        & taskkill.exe /PID $Proc.Id /T /F 2>$null | Out-Null
    } catch {
        Write-Verbose "taskkill failed for pid $($Proc.Id): $($_.Exception.Message)"
        try {
            Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue
        } catch {
            Write-Verbose "Stop-Process failed for pid $($Proc.Id): $($_.Exception.Message)"
        }
    }
}

function Wait-PortFreeOrReady {
    param([int]$Port, [int]$TimeoutSec = 12)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-McpReady -Port $Port) { return 'ready' }
        if (-not (Test-PortOpen -Port $Port)) { return 'free' }
        Start-Sleep -Milliseconds 250
    }
    if (Test-McpReady -Port $Port) { return 'ready' }
    if (-not (Test-PortOpen -Port $Port)) { return 'free' }
    return 'busy'
}

if (-not $protectedLaunch) {
    if (-not (Get-Command npx -ErrorAction SilentlyContinue)) {
        Write-Error 'npx not found on PATH (required for mcp-proxy).'
        exit 1
    }
    # npx is usually a .cmd shim; launch via cmd.exe with output redirects.
    $launchExecutable = $env:ComSpec
    if ([string]::IsNullOrWhiteSpace($launchExecutable)) { $launchExecutable = 'cmd.exe' }
}

# Prefer dedicated cache so concurrent agents do not corrupt user-global _npx.
$env:NPM_CONFIG_CACHE = $npmCache
$env:BIOETL_MCP_SHARED = '1'

$statusPath = Join-Path $logDir 'status.json'
$status = [ordered]@{
    started_at = (Get-Date).ToString('o')
    proxy_package = $proxyPkg
    npm_cache = $npmCache
    servers = @{}
}
# Merge prior status so partial restarts (e.g. -Servers neo4j-*) do not wipe Daily entries.
if (Test-Path $statusPath) {
    try {
        $prev = Get-Content $statusPath -Raw -Encoding utf8 | ConvertFrom-Json
        if ($prev -and $prev.servers) {
            foreach ($prop in $prev.servers.PSObject.Properties) {
                $status.servers[$prop.Name] = @{
                    port  = $prop.Value.port
                    state = [string]$prop.Value.state
                    pid   = $prop.Value.pid
                    url   = [string]$prop.Value.url
                }
            }
        }
    } catch {
        Write-Warning "Could not merge prior status.json: $($_.Exception.Message)"
    }
}

function New-McpAttemptLogPaths {
    param(
        [string]$LogDir,
        [string]$Name,
        [int]$Attempt
    )
    # Always use unique stamp files so a still-open redirect handle from a prior
    # attempt/process cannot block Set-Content or Start-Process -RedirectStandard*.
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $suffix = if ($Attempt -le 1) { $stamp } else { "$stamp.a$Attempt" }
    return @{
        Out = (Join-Path $LogDir "$Name.out.$suffix.log")
        Err = (Join-Path $LogDir "$Name.err.$suffix.log")
    }
}

if (-not $SkipPrewarm -and -not $protectedLaunch) {
    Write-Host "Pre-warming $proxyPkg (cache=$npmCache) ..."
    $warmLog = Join-Path $logDir 'prewarm.err.log'
    $warmOut = Join-Path $logDir 'prewarm.out.log'
    $warmArgs = "/d /c npx -y $proxyPkg --help"
    try {
        $wp = Start-Process -FilePath $launchExecutable `
            -ArgumentList $warmArgs `
            -WorkingDirectory $Root `
            -WindowStyle Hidden `
            -RedirectStandardOutput $warmOut `
            -RedirectStandardError $warmLog `
            -PassThru `
            -Wait
        if ($wp.ExitCode -ne 0) {
            Write-Warning "Pre-warm exit=$($wp.ExitCode); continuing (see $warmLog)"
        } else {
            Write-Host "  pre-warm ok"
        }
    } catch {
        Write-Warning "Pre-warm failed: $($_.Exception.Message); continuing"
    }
}

$failed = 0
foreach ($name in $selected) {
    $entry = $catalog.servers.$name
    $port = [int]$entry.port
    $wrapperBase = [string]$entry.wrapper
    $wrapper = Join-Path $Root "scripts\ai\mcp\${wrapperBase}.ps1"
    if (-not (Test-Path $wrapper)) {
        Write-Warning "Wrapper missing for $name : $wrapper"
        $failed++
        continue
    }

    $mcpUrl = "http://127.0.0.1:$port$($entry.path)"
    if (-not $protectedLaunch -and (Test-McpReady -Port $port)) {
        Write-Host "OK already ready 127.0.0.1:$port ($name) /ping"
        $status.servers[$name] = @{
            port = $port
            state = 'already_up'
            url = $mcpUrl
        }
        continue
    }

    if (Test-PortOpen -Port $port) {
        if ($protectedLaunch) {
            Write-Warning "  ${name}: pilot port $port is occupied"
            $status.servers[$name] = @{ port = $port; state = 'port_busy'; url = $mcpUrl }
            $failed++
            continue
        }
        Write-Warning "  port $port open but /ping not ready ($name); waiting before start..."
        $pre = Wait-PortFreeOrReady -Port $port -TimeoutSec ([Math]::Max(8, [int]($SettleSeconds / 2)))
        if ($pre -eq 'ready' -or (Test-McpReady -Port $port)) {
            Write-Host "OK became ready 127.0.0.1:$port ($name)"
            $status.servers[$name] = @{
                port = $port
                state = 'already_up'
                url = $mcpUrl
            }
            continue
        }
        if ($pre -ne 'free') {
            Write-Warning "  ${name}: port $port occupied without healthy /ping; skip"
            $status.servers[$name] = @{
                port = $port
                state = 'port_busy'
                url = $mcpUrl
            }
            $failed++
            continue
        }
    }

    $outLog = Join-Path $logDir "$name.out.log"
    $errLog = Join-Path $logDir "$name.err.log"
    $pidFile = Join-Path $pidDir "$name.pid"
    # cmd /c so .cmd npx works; RedirectStandard* (not shell >) so logs actually fill.
    # Always bind loopback; optional API key; longer connect timeout for docker wrappers.
    $connectionTimeoutMs = if ($catalog.PSObject.Properties.Name -contains 'connection_timeout_ms') {
        [int]$catalog.connection_timeout_ms
    } else { 180000 }
    $requestTimeoutMs = if ($catalog.PSObject.Properties.Name -contains 'request_timeout_ms') {
        [int]$catalog.request_timeout_ms
    } else { 300000 }
    $proxyFlags = "--host $BindHost --port $port --server stream --connectionTimeout $connectionTimeoutMs --requestTimeout $requestTimeoutMs"
    if ($AuthenticatedPilot) {
        $launchArgs = "`"$pilotProxy`" --apiKey=$apiKey --tunnel=false $proxyFlags -- powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$wrapper`""
    } elseif ($managedOwner) {
        $ownerIngress = @{
            ProjectRoot = $Root
            Route = $name
            ProfileId = $ManagedOwnerProfile
            Port = $port
        }
        $launchArgs = New-McpOwnerIngressArguments @ownerIngress
    } elseif ($EnvironmentAuthenticated) {
        $environmentProxy = @{
            ProxyEntryPath = $pilotProxy
            WrapperPath = $wrapper
            Port = $port
            ConnectionTimeoutMs = $connectionTimeoutMs
            RequestTimeoutMs = $requestTimeoutMs
            AttachDeja = ($name -eq 'deja')
            FetchRuntime = $QualifiedFetchRuntime
        }
        $launchArgs = New-McpEnvironmentProxyArguments @environmentProxy
    } elseif ([string]$entry.launch_mode -eq 'windows_docker_streaming') {
        $launchArgs = "/d /c docker mcp gateway run --servers $name --transport streaming --host $BindHost --port $port --allow-unauthenticated"
    } elseif ([string]$entry.launch_mode -eq 'windows_npx_streaming') {
        $launchArgs = "/d /c powershell.exe -NoLogo -NonInteractive -NoProfile -ExecutionPolicy Bypass -File `"$wrapper`" -Transport streamable -BindHost $BindHost -Port $port -Endpoint /mcp"
    } else {
        $launchArgs = "/d /c set `"NPM_CONFIG_CACHE=$npmCache`"&& npx -y $proxyPkg $proxyFlags -- powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$wrapper`""
    }

    $state = 'exited'
    $lastPid = $null
    $attempts = if ($protectedLaunch) { 1 } else { [Math]::Max(1, $MaxAttempts) }
    # Docker/gateway wrappers need longer settle for image/gateway start.
    $serverSettle = if ($entry.PSObject.Properties.Name -contains 'readiness_timeout_sec') {
        [Math]::Max($SettleSeconds, [int]$entry.readiness_timeout_sec)
    } else { $SettleSeconds }
    for ($attempt = 1; $attempt -le $attempts; $attempt++) {
        # Never double-bind: healthy listener wins.
        if (-not $protectedLaunch -and (Test-McpReady -Port $port)) {
            $state = 'started'
            Write-Host "  $name ready on existing listener (attempt $attempt)"
            break
        }
        if (Test-PortOpen -Port $port) {
            if ($protectedLaunch) {
                $state = 'port_busy'
                break
            }
            Write-Warning "  $name port $port busy before attempt $attempt; waiting..."
            $gate = Wait-PortFreeOrReady -Port $port -TimeoutSec 8
            if ($gate -eq 'ready' -or (Test-McpReady -Port $port)) {
                $state = 'started'
                break
            }
            if ($gate -ne 'free') {
                $state = 'port_busy'
                Write-Warning "  $name cannot bind; port still busy"
                break
            }
        }

        $start = @{
            FilePath = $launchExecutable
            ArgumentList = $launchArgs
            WorkingDirectory = $Root
            WindowStyle = 'Hidden'
            PassThru = $true
        }
        if ($protectedLaunch) {
            # The proxy can emit diagnostic values. Keep its console hidden
            # and do not persist its raw stdout or stderr during the pilot.
            $start.Verbose = $false
            $start.Debug = $false
        } else {
            $logPaths = New-McpAttemptLogPaths -LogDir $logDir -Name $name -Attempt $attempt
            $attemptOut = $logPaths.Out
            $attemptErr = $logPaths.Err
            $start.RedirectStandardOutput = $attemptOut
            $start.RedirectStandardError = $attemptErr
            # Touch empty files without truncating any live redirect handle.
            try {
                if (-not (Test-Path $attemptOut)) { New-Item -Path $attemptOut -ItemType File -Force | Out-Null }
                if (-not (Test-Path $attemptErr)) { New-Item -Path $attemptErr -ItemType File -Force | Out-Null }
            } catch {
                Write-Warning "  $name log prepare failed: $($_.Exception.Message); using paths anyway"
            }
        }

        $readinessGate = if ($protectedLaunch) { 'authenticated initialize' } else { '/ping' }
        Write-Host "Starting shared MCP $name on 127.0.0.1:$port (attempt $attempt/$attempts, settle=${serverSettle}s, gate=$readinessGate) ..."
        $savedSharedFlag = $env:BIOETL_MCP_SHARED
        $savedMemoryMode = $env:BIOETL_AI_MEMORY_MODE
        $env:BIOETL_MCP_SHARED = '1'
        if ($name -eq 'memory') {
            $env:BIOETL_AI_MEMORY_MODE = 'read-write'
        }
        $nodeEnvironment = @{}
        try {
            if ($protectedLaunch) {
                if ($AuthenticatedPilot) { Remove-Item Env:BIOETL_MCP_SHARED_API_KEY }
                # Omit Node startup overrides and inherited tunnel settings
                # from the keyed child process environment.
                foreach ($variable in 'NODE_OPTIONS', 'NODE_PATH', 'MCP_PROXY_TUNNEL', 'MCP_PROXY_API_KEY') {
                    $nodeEnvironment[$variable] = [Environment]::GetEnvironmentVariable($variable, 'Process')
                    [Environment]::SetEnvironmentVariable($variable, $null, 'Process')
                }
            }
            $proc = Start-Process @start
        } catch {
            if ($protectedLaunch) {
                Write-Warning "  $name authenticated launch failed"
            } else {
                Write-Warning "  $name Start-Process failed: $($_.Exception.Message)"
            }
            $state = 'start_error'
            if ($attempt -lt $attempts) {
                Start-Sleep -Seconds 2
                continue
            }
            break
        } finally {
            if ($protectedLaunch) {
                $env:BIOETL_MCP_SHARED_API_KEY = $apiKey
                foreach ($variable in $nodeEnvironment.Keys) {
                    [Environment]::SetEnvironmentVariable($variable, $nodeEnvironment[$variable], 'Process')
                }
            }
            if ($null -eq $savedSharedFlag) {
                Remove-Item Env:BIOETL_MCP_SHARED -ErrorAction SilentlyContinue
            } else {
                $env:BIOETL_MCP_SHARED = $savedSharedFlag
            }
            if ($name -eq 'memory') {
                if ($null -eq $savedMemoryMode) {
                    Remove-Item Env:BIOETL_AI_MEMORY_MODE -ErrorAction SilentlyContinue
                } else {
                    $env:BIOETL_AI_MEMORY_MODE = $savedMemoryMode
                }
            }
        }

        $lastPid = $proc.Id
        $proc.Id | Set-Content -Path $pidFile -Encoding ascii

        $deadline = (Get-Date).AddSeconds([Math]::Max(5, $serverSettle))
        $state = 'starting'
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 500
            if ($protectedLaunch) {
                if ($proc.HasExited) { $state = 'exited'; break }
                $result = Get-McpAuthenticatedReadiness -Port $port -Launcher $proc -ApiKey $apiKey
                if ($result -ne 'not_ready') { $state = $result; break }
                continue
            }
            if (Test-McpReady -Port $port) {
                $state = 'started'
                break
            }
            if ($proc.HasExited) {
                if (Test-McpReady -Port $port) {
                    $state = 'started'
                } else {
                    $state = 'exited'
                }
                break
            }
        }
        if ($state -eq 'starting') {
            if (-not $protectedLaunch -and (Test-McpReady -Port $port)) {
                $state = 'started'
            } else {
                $state = 'timeout'
            }
        }
        if ($state -eq 'started' -and $protectedLaunch) { break }
        if ($state -eq 'started') {
            # Best-effort canonical names for operators (ignore lock races).
            try {
                Copy-Item $attemptOut $outLog -Force -ErrorAction SilentlyContinue
            } catch {
                Write-Verbose "stdout log promote failed for ${name}: $($_.Exception.Message)"
            }
            try {
                Copy-Item $attemptErr $errLog -Force -ErrorAction SilentlyContinue
            } catch {
                Write-Verbose "stderr log promote failed for ${name}: $($_.Exception.Message)"
            }
            break
        }
        # Failed attempt: kill process tree, wait free/ready, then retry (no double-bind).
        Write-Warning "  $name attempt $attempt failed (state=$state); stopping tree pid=$($proc.Id)"
        Stop-McpProcessTree -Proc $proc
        if ($protectedLaunch) { break }
        if (Test-McpReady -Port $port) {
            $state = 'started'
            break
        }
        $null = Wait-PortFreeOrReady -Port $port -TimeoutSec 10
        if ($attempt -lt $attempts) {
            Write-Warning "  $name retrying after cleanup"
            Start-Sleep -Seconds 2
        }
    }

    $status.servers[$name] = @{
        port = $port
        state = $state
        pid = $lastPid
        url = $mcpUrl
    }
    Write-Host "  pid=$lastPid state=$state"
    if ($state -ne 'started' -and $state -ne 'already_up') {
        if ($protectedLaunch) {
            Write-Warning "  $name authenticated pilot failed (state=$state)"
        } else {
            Write-Warning "  $name failed (state=$state); see $errLog"
        }
        $failed++
    }
}

$statusTempPath = "$statusPath.tmp"
($status | ConvertTo-Json -Depth 6) | Set-Content -Path $statusTempPath -Encoding utf8
Move-Item -Path $statusTempPath -Destination $statusPath -Force
Write-Host "Wrote $statusPath"
Write-Host 'Next: materialize --profile shared --transport-mode shared and restart AI clients.'
$launcherMutex.ReleaseMutex()
$launcherMutex.Dispose()
if ($failed -gt 0) {
    Write-Warning "start-shared: $failed server(s) failed to start"
    exit 1
}
exit 0
