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
    # Call the rehearsal module directly: the CLI router runs it in-process,
    # so the module owns the exit path and can leave without the native Delta
    # shutdown abort that the Linux runner reports after the tables are read.
    & $PythonExecutable -m scripts.ops.target_v37_fresh_root @args
    if ($LASTEXITCODE -ne 0) { throw "Dry rehearsal $($args[0]) failed ($LASTEXITCODE)" }
}

Invoke-CutoverCli matrix --output $matrix
Get-Content -LiteralPath $matrix

& $PythonExecutable "$PSScriptRoot/_dry_create_v37_data.py" $dryRoot
if ($LASTEXITCODE -ne 0) { throw "Dry data generation failed ($LASTEXITCODE)" }

$sourceCfg = Join-Path $repoRoot "configs"
$legacyCfg = Join-Path $dryRoot "legacy/configs"
$candidateCfg = Join-Path $dryRoot "candidate/configs"
Copy-Item -LiteralPath $sourceCfg -Destination $candidateCfg -Recurse
Copy-Item -LiteralPath $candidateCfg -Destination $legacyCfg -Recurse
$legacyData = Join-Path $dryRoot "legacy/data"
$candidateData = Join-Path $dryRoot "candidate/data"

$release = "v37-dry-1"
$baseline = Join-Path $occ "candidate-baseline.json"
Invoke-CutoverCli baseline --candidate --release-id $release --config-root $candidateCfg --data-root $candidateData --output $baseline
Invoke-CutoverCli begin-cutover --occurrence-root $occ --release-id $release --legacy-config-root $legacyCfg --legacy-data-root $legacyData --candidate-config-root $candidateCfg --candidate-data-root $candidateData --candidate-baseline $baseline --output "$occ/begin.json"
Invoke-CutoverCli stop-writers --occurrence-root $occ --output "$occ/stop.json"
Invoke-CutoverCli switch-config --occurrence-root $occ --output "$occ/cfg.json"
Invoke-CutoverCli switch-tables --occurrence-root $occ --output "$occ/tables.json"
Invoke-CutoverCli rollback --occurrence-root $occ --output "$occ/rollback.json"
Get-Content -LiteralPath "$occ/rollback.json", "$occ/active-deployment.json"
Write-Host "=== DONE occ=$occ ==="
