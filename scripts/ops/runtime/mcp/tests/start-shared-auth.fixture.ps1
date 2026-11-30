#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$mcpDir = Split-Path -Parent $PSScriptRoot
$launcher = Join-Path $mcpDir 'start-shared.ps1'
. (Join-Path $mcpDir 'shared-auth-probe.ps1')

Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

public sealed class BioETLAuthFixture : IDisposable {
    private readonly TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
    private readonly Task worker;
    private int requests;
    private int authenticated;
    private int initialized;
    private volatile bool stopping;

    public int Port { get { return ((IPEndPoint)listener.LocalEndpoint).Port; } }
    public int Requests { get { return Volatile.Read(ref requests); } }
    public int AuthenticatedRequests { get { return Volatile.Read(ref authenticated); } }
    public int InitializeRequests { get { return Volatile.Read(ref initialized); } }

    public BioETLAuthFixture(int rejection, int redirectPort) {
        listener.Start();
        worker = Task.Run(() => Serve(rejection, redirectPort));
    }

    private void Serve(int rejection, int redirectPort) {
        while (!stopping) {
            TcpClient client;
            try { client = listener.AcceptTcpClient(); }
            catch (SocketException) { if (stopping) return; throw; }
            catch (ObjectDisposedException) { return; }
            using (client)
            using (NetworkStream stream = client.GetStream())
            using (StreamReader reader = new StreamReader(stream)) {
                stream.ReadTimeout = 5000;
                string request = reader.ReadLine();
                if (request == null) continue;
                int contentLength = 0;
                bool correct = false;
                for (string line; !String.IsNullOrEmpty(line = reader.ReadLine());) {
                    if (line.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase)) {
                        Int32.TryParse(line.Substring(15).Trim(), out contentLength);
                    }
                    if (!line.StartsWith("X-API-Key:", StringComparison.OrdinalIgnoreCase)) continue;
                    Interlocked.Increment(ref authenticated);
                    correct = line.Substring(10).Trim() == "fixture_allow";
                }
                if (request == "POST /mcp HTTP/1.1" && contentLength > 0 && contentLength <= 512) {
                    char[] body = new char[contentLength];
                    if (reader.ReadBlock(body, 0, body.Length) == body.Length &&
                        new string(body).Contains("\"method\":\"initialize\"")) {
                        Interlocked.Increment(ref initialized);
                    }
                }
                Interlocked.Increment(ref requests);
                int status = redirectPort > 0 ? 302 : correct || rejection == 0 ? 204 : rejection;
                string location = redirectPort > 0
                    ? "Location: http://127.0.0.1:" + redirectPort + "/ping\r\n" : "";
                byte[] response = Encoding.ASCII.GetBytes(
                    "HTTP/1.1 " + status + " Fixture\r\n" + location
                    + "Content-Length: 0\r\nConnection: close\r\n\r\n");
                stream.Write(response, 0, response.Length);
            }
        }
    }

    public void Dispose() {
        stopping = true;
        listener.Stop();
        if (!worker.Wait(4000)) throw new TimeoutException("Fixture listener did not exit.");
    }
}
'@

function Assert-Equal($Actual, $Expected, [string]$Case) {
    if ($Actual -ne $Expected) { throw "$Case expected $Expected, got $Actual" }
}

function Assert-PilotLaunchArgsFixture([System.Management.Automation.Language.ScriptBlockAst]$LauncherAst) {
    $selection = $LauncherAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.IfStatementAst] -and
            $node.Clauses[0].Item1.Extent.Text -eq '$AuthenticatedPilot' -and
            $node.Clauses[0].Item2.Extent.Text -match '\$launchArgs\s*='
    }, $true)
    $configure = [scriptblock]::Create($selection.Extent.Text)
    $pilotProxy = 'fixture-proxy.mjs'
    $apiKey = 'fixture_allow'
    $proxyFlags = '--host 127.0.0.1 --port 12345'
    $wrapper = 'fixture-wrapper.ps1'
    $entry = @{ launch_mode = 'fixture' }
    $npmCache = 'fixture-cache'
    $proxyPkg = 'mcp-proxy@6.5.4'
    $port = 12345
    $connectionTimeoutMs = 180000
    $requestTimeoutMs = 300000

    $AuthenticatedPilot = $true
    $EnvironmentAuthenticated = $false
    $managedOwner = $false
    . $configure
    Assert-Equal ($launchArgs -match '\s--tunnel=false\s') $true 'authenticated pilot disables the tunnel explicitly'
    $AuthenticatedPilot = $false
    . $configure
    Assert-Equal ($launchArgs -match '\s--tunnel') $false 'no-key launch leaves tunnel settings unchanged'
    $EnvironmentAuthenticated = $true
    . $configure
    Assert-Equal ($launchArgs -match 'shared_env_proxy\.mjs') $true 'environment launch selects isolated proxy'
    Assert-Equal ($launchArgs -match '--apiKey|fixture_allow') $false 'environment launch never includes a key in argv'
    $name = 'deja'
    . $configure
    Assert-Equal ($launchArgs -match '\strue$') $true 'protected Deja selects registered attachment'
    $managedOwner = $true
    $name = 'github'
    $Root = 'C:\fixture workspace'
    $ManagedOwnerProfile = 'a' * 64
    . $configure
    Assert-Equal ($launchArgs -match '^-I -S -B -c ') $true 'managed ingress uses isolated base Python'
    Assert-Equal ($launchArgs -match '--apiKey|fixture_allow') $false 'managed ingress never includes a key in argv'
}

function Assert-PrivateCacheFixture([string]$ScratchRoot) {
    $cache = [IO.Directory]::CreateDirectory((Join-Path $ScratchRoot 'private-cache'))
    $trusted = Get-McpPilotTrustedSids
    $acl = Get-Acl -LiteralPath $cache.FullName
    $acl.SetAccessRuleProtection($true, $false)
    $identity = [Security.Principal.SecurityIdentifier]::new($trusted[0])
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($identity, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
    $acl.SetAccessRule($rule)
    Set-Acl -LiteralPath $cache.FullName -AclObject $acl
    $module = Join-Path $cache.FullName 'fixture.mjs'
    [IO.File]::WriteAllText($module, '// fixture')
    Assert-McpPilotPathAcl -Item $cache -TrustedSids $trusted -ForbiddenRights FullControl -RequireProtectedAcl
    Assert-McpPilotCacheTree -Root $cache -TrustedSids $trusted

    $moduleAcl = Get-Acl -LiteralPath $module
    $users = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')
    $moduleAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($users, 'WriteData,Delete', 'Allow'))
    Set-Acl -LiteralPath $module -AclObject $moduleAcl
    $rejected = $false
    try {
        Assert-McpPilotCacheTree -Root $cache -TrustedSids $trusted
    } catch {
        $rejected = $_.Exception.Message -like '*untrusted principal*'
    }
    Assert-Equal $rejected $true 'package file writable by other users was rejected'
}

function Invoke-LauncherFixture([string[]]$Arguments) {
    # Windows PowerShell writes native stderr as error records even with 2>&1.
    $ErrorActionPreference = 'Continue'
    $output = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher @Arguments 2>&1
    return @{ Code = $LASTEXITCODE; Output = ($output -join ' ') }
}

$ports = @()
$foreignProcess = $null
$scratch = Join-Path ([IO.Path]::GetTempPath()) ('bioetl-auth-fixture-' + [guid]::NewGuid())
try {
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($launcher, [ref]$null, [ref]$null)
    Assert-PilotLaunchArgsFixture -LauncherAst $ast
    Assert-PrivateCacheFixture -ScratchRoot $scratch
    $owned = Get-Process -Id $PID
    $auth = [BioETLAuthFixture]::new(401, 0)
    $ports += $auth
    Assert-Equal (Get-McpAuthenticatedReadiness -Port $auth.Port -Launcher $owned -ApiKey fixture_allow) 'started' 'correct key'
    Assert-Equal (Get-McpAuthenticatedReadiness -Port $auth.Port -Launcher $owned -ApiKey fixture_deny) 'auth_rejected' 'incorrect key'
    Assert-Equal $auth.AuthenticatedRequests 2 'auth headers on verified sockets'
    Assert-Equal $auth.InitializeRequests 2 'authenticated requests used the MCP endpoint'

    $foreignProcess = Start-Process powershell.exe -ArgumentList '-NoProfile', '-Command', 'Start-Sleep -Seconds 30' -WindowStyle Hidden -PassThru
    Assert-Equal (Get-McpAuthenticatedReadiness -Port $auth.Port -Launcher $foreignProcess -ApiKey fixture_allow) 'listener_unverified' 'different process'
    Assert-Equal $auth.AuthenticatedRequests 2 'foreign socket received no header'

    $redirectTarget = [BioETLAuthFixture]::new(0, 0)
    $ports += $redirectTarget
    $redirectSource = [BioETLAuthFixture]::new(0, $redirectTarget.Port)
    $ports += $redirectSource
    Assert-Equal (Get-McpAuthenticatedReadiness -Port $redirectSource.Port -Launcher $owned -ApiKey fixture_allow) 'redirect_rejected' 'redirect blocked'
    Assert-Equal $redirectTarget.Requests 0 'redirect destination was never contacted'

    # Extract the production no-key probe without launching a catalog server.
    $ping = $ast.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-McpPing'
    }, $false)
    . ([scriptblock]::Create($ping.Extent.Text))
    Assert-Equal (Test-McpPing -Port $redirectTarget.Port) $true 'no-key readiness'
    Assert-Equal $redirectTarget.AuthenticatedRequests 0 'no header for no-key readiness'

    $env:BIOETL_MCP_SHARED_API_KEY = 'fixture_allow'
    $result = Invoke-LauncherFixture @('-DryRun', '-Servers', 'filesystem')
    Assert-Equal $result.Code 1 'dry run with configured key rejected'
    Assert-Equal ($result.Output -match 'fixture_allow') $false 'dry run disclosed no key'
    $result = Invoke-LauncherFixture @('-Servers', 'filesystem')
    Assert-Equal $result.Code 1 'implicit launch with configured key rejected'
    Assert-Equal ($result.Output -match 'fixture_allow') $false 'implicit launch disclosed no key'
    $result = Invoke-LauncherFixture @('-AuthenticatedPilot', '-Servers', 'filesystem,fetch')
    Assert-Equal $result.Code 1 'pilot rejected two routes'
    $result = Invoke-LauncherFixture @('-EnvironmentAuthenticated', '-Servers', 'filesystem,fetch')
    Assert-Equal $result.Code 1 'environment launch rejected two routes'
    $result = Invoke-LauncherFixture @('-EnvironmentAuthenticated', '-Servers', 'github')
    Assert-Equal $result.Code 1 'environment stdio launch rejected unregistered wrapper'
    $result = Invoke-LauncherFixture @('-EnvironmentAuthenticated', '-Servers', 'fetch', '-QualifiedFetchRuntime', 'relative-runtime')
    Assert-Equal $result.Code 1 'qualified Fetch requires an absolute runtime'
    Assert-Equal ($result.Output -match 'requires one environment-authenticated Fetch route') $true 'relative runtime rejected before launch'
    $result = Invoke-LauncherFixture @('-EnvironmentAuthenticated', '-Servers', 'filesystem', '-QualifiedFetchRuntime', $scratch)
    Assert-Equal $result.Code 1 'qualified Fetch runtime rejected for filesystem'
    Assert-Equal ($result.Output -match 'requires one environment-authenticated Fetch route') $true 'runtime rejected before launch for a different route'
    $result = Invoke-LauncherFixture @('-EnvironmentAuthenticated', '-AuthenticatedPilot', '-Servers', 'filesystem')
    Assert-Equal $result.Code 1 'simultaneous authenticated modes rejected'
    $result = Invoke-LauncherFixture @('-EnvironmentAuthenticated', '-ManagedOwnerProfile', ('a' * 64), '-Servers', 'filesystem')
    Assert-Equal $result.Code 1 'managed HTTP profile rejected for filesystem'
    $result = Invoke-LauncherFixture @('-AuthenticatedPilot', '-Servers', 'memory')
    Assert-Equal $result.Code 1 'pilot rejected a route outside its approved scope'
    $result = Invoke-LauncherFixture @('-AuthenticatedPilot', '-Servers', 'filesystem')
    Assert-Equal $result.Code 1 'pilot requires explicit cache'
    Assert-Equal ($result.Output -match 'requires an explicit -PilotProxyCache') $true 'missing cache rejected before launch'
    $result = Invoke-LauncherFixture @('-AuthenticatedPilot', '-Servers', 'filesystem', '-PilotProxyCache', 'relative-cache')
    Assert-Equal $result.Code 1 'relative cache rejected'
    Assert-Equal ($result.Output -match 'absolute local directory') $true 'relative cache rejected before launch'
    Remove-Item Env:BIOETL_MCP_SHARED_API_KEY
    $result = Invoke-LauncherFixture @('-DryRun', '-Servers', 'fetch', '-QualifiedFetchRuntime', $scratch)
    Assert-Equal $result.Code 1 'no-key command rejects qualified Fetch runtime'
    $result = Invoke-LauncherFixture @('-DryRun', '-Servers', 'filesystem', '-PilotProxyCache', $scratch)
    Assert-Equal $result.Code 1 'no-key command rejects pilot-only cache'
    $result = Invoke-LauncherFixture @('-DryRun', '-Servers', 'filesystem')
    Assert-Equal $result.Code 0 'no-key dry run succeeds'
    Assert-Equal $result.Output 'filesystem' 'no-key dry run selects the explicit route'

    # Run the real health -> watchdog chain against isolated fixture data. A
    # stub launcher makes automatic recovery observable without starting MCP.
    $runtime = Join-Path $scratch 'scripts/ops/runtime/mcp'
    $null = [IO.Directory]::CreateDirectory($runtime)
    Copy-Item -LiteralPath (Join-Path $mcpDir 'health-shared.ps1'),(Join-Path $mcpDir 'watchdog-shared.ps1') -Destination $runtime
    @{
        servers = @{
            protected = @{ port = $auth.Port; path = '/mcp'; daily = $true }
            absent = @{ port = 0; path = '/mcp'; daily = $true }
        }
    } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $runtime 'shared-servers.json')
    @'
param([string]$Servers, [int]$SettleSeconds, [int]$MaxAttempts, [switch]$SkipPrewarm)
Set-Content -LiteralPath (Join-Path $PSScriptRoot 'start-invoked.txt') -Value $Servers
exit 0
'@ | Set-Content -LiteralPath (Join-Path $runtime 'start-shared.ps1')
    $watchdog = Join-Path $runtime 'watchdog-shared.ps1'
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $watchdog -Servers 'protected,absent' -HealthTimeoutSec 1
    Assert-Equal $LASTEXITCODE 1 'watchdog distinguished remaining failure'
    $report = Get-Content -Raw -LiteralPath (Join-Path $scratch 'logs/mcp-shared/watchdog.json') | ConvertFrom-Json
    Assert-Equal ([string]($report.auth_rejected -join ',')) 'protected' 'watchdog records auth rejection'
    Assert-Equal ([string]($report.restarted -join ',')) 'absent' 'watchdog only tried recovering the missing route'
    Assert-Equal (Get-Content -LiteralPath (Join-Path $runtime 'start-invoked.txt')) 'absent' 'protected listener was left running'
    Assert-Equal $auth.AuthenticatedRequests 2 'health and watchdog never forwarded a key'

    Write-Output 'Authenticated shared launcher fixture passed.'
} finally {
    if ($foreignProcess -and -not $foreignProcess.HasExited) { Stop-Process -InputObject $foreignProcess }
    foreach ($server in $ports) { $server.Dispose() }
    if (Test-Path -LiteralPath $scratch -PathType Container) {
        $resolved = (Get-Item -LiteralPath $scratch -Force).FullName
        if ($resolved -ne [IO.Path]::GetFullPath($scratch)) { throw 'Unexpected fixture cleanup path' }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
