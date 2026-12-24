# Cross-platform Cursor hook launcher for Windows PowerShell. Fail-closed.
# Search order: .venv-win, .venv, py -3, python3, python. Stdin is passed through.

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Gate = Join-Path $Root ".cursor\hooks\gate.py"

function Deny-Hook {
    [Console]::Out.WriteLine('{"permission":"deny"}')
    exit 2
}

function Invoke-Gate([string] $Python) {
    & $Python $Gate
    exit $LASTEXITCODE
}

$Candidates = @(
    (Join-Path $Root ".venv-win\Scripts\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe"),
    (Join-Path $Root ".venv\bin\python")
)
foreach ($Candidate in $Candidates) {
    if (Test-Path -LiteralPath $Candidate -PathType Leaf) {
        Invoke-Gate $Candidate
    }
}

$Py = Get-Command py -ErrorAction SilentlyContinue
if ($null -ne $Py) {
    & py -3 $Gate
    exit $LASTEXITCODE
}
foreach ($Name in @("python3", "python")) {
    $Command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($null -ne $Command) {
        Invoke-Gate $Command.Source
    }
}

Deny-Hook
