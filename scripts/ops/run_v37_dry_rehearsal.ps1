# Dry rehearsal for Target V37 fresh-root #14025.
param(
    [string]$PythonExecutable = "python",
    [string]$ReportsRoot = "reports/local"
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path "$PSScriptRoot/../..").Path
Set-Location -LiteralPath $repoRoot
$env:PYTHONPATH = "$repoRoot/src$([IO.Path]::PathSeparator)$env:PYTHONPATH"
$occ = Join-Path $ReportsRoot "v37-cutover-dry-$(Get-Date -Format yyyyMMdd-HHmmss)-$([Guid]::NewGuid())"
$matrix = Join-Path $occ "matrix.json"
$dryRoot = Join-Path $occ "dry-data"

function Invoke-CutoverCli {
    & $PythonExecutable -m scripts.ops target-v37-fresh-root @args
    if ($LASTEXITCODE -ne 0) { throw "Dry rehearsal $($args[0]) failed ($LASTEXITCODE)" }
}

Invoke-CutoverCli matrix --output $matrix
Get-Content -LiteralPath $matrix

& $PythonExecutable "$PSScriptRoot/_dry_create_v37_data.py" $dryRoot
if ($LASTEXITCODE -ne 0) { throw "Dry data generation failed ($LASTEXITCODE)" }

$legacyCfg = Join-Path $repoRoot "configs"
$candidateCfg = Join-Path $dryRoot "candidate/configs"
Copy-Item -LiteralPath $legacyCfg -Destination $candidateCfg -Recurse
$legacyData = Join-Path $dryRoot "legacy/data"
$candidateData = Join-Path $dryRoot "candidate/data"

Invoke-CutoverCli begin-cutover --occurrence-root $occ --release-id v37-dry-1 --legacy-config-root $legacyCfg --legacy-data-root $legacyData --candidate-config-root $candidateCfg --candidate-data-root $candidateData --output "$occ/begin.json"
Invoke-CutoverCli stop-writers --occurrence-root $occ --output "$occ/stop.json"
Invoke-CutoverCli switch-config --occurrence-root $occ --output "$occ/cfg.json"
Invoke-CutoverCli switch-tables --occurrence-root $occ --output "$occ/tables.json"
Invoke-CutoverCli rollback --occurrence-root $occ --output "$occ/rollback.json"
Get-Content -LiteralPath "$occ/rollback.json", "$occ/active-deployment.json"
Write-Host "=== DONE occ=$occ ==="
