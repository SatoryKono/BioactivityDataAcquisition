# Cross-platform Cursor hook launcher for Windows PowerShell. Fail-closed.
# Search order: .venv-win, .venv, py -3, python3, python.
# Cursor Windows hooks deliver JSON on $input; other hosts use stdin.

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Gate = Join-Path $Root ".cursor\hooks\gate.py"

function Deny-Hook {
    [Console]::Out.WriteLine('{"permission":"deny"}')
    exit 2
}

function Get-HookPayload {
    param([object[]] $PipelineInput)
    if ($PipelineInput.Count -gt 0) {
        return ($PipelineInput -join "`n")
    }
    return [Console]::In.ReadToEnd()
}

function Invoke-Gate([string] $Python, [string[]] $Prefix, [string] $Payload) {
    if ([string]::IsNullOrWhiteSpace($Payload)) {
        & $Python @Prefix $Gate
    } else {
        $Payload | & $Python @Prefix $Gate
    }
    if ($null -eq $LASTEXITCODE) {
        Deny-Hook
    }
    exit $LASTEXITCODE
}

$Payload = Get-HookPayload -PipelineInput @($input)

$Candidates = @(
    (Join-Path $Root ".venv-win\Scripts\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe"),
    (Join-Path $Root ".venv\bin\python")
)
foreach ($Candidate in $Candidates) {
    if (Test-Path -LiteralPath $Candidate -PathType Leaf) {
        Invoke-Gate $Candidate @() $Payload
    }
}

$Py = Get-Command py -ErrorAction SilentlyContinue
if ($null -ne $Py) {
    Invoke-Gate "py" @("-3") $Payload
}
foreach ($Name in @("python3", "python")) {
    $Command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($null -ne $Command) {
        Invoke-Gate $Command.Source @() $Payload
    }
}

Deny-Hook
