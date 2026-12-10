# Dry rehearsal for Target V37 fresh-root #14025 — run outside sandbox (your own PS with .venv-win active)
$ErrorActionPreference="Stop"
Set-Location "D:\github\BioactivityDataAcquisition"
$env:PYTHONPATH="D:\github\BioactivityDataAcquisition;$env:PYTHONPATH"
$occ="reports/local/v37-cutover-dry-$(Get-Date -Format yyyyMMdd-HHmmss)-$([Guid]::NewGuid().ToString().Substring(0,8))"
Write-Host "=== matrix ==="
python -m scripts.ops target-v37-fresh-root matrix --output matrix.json
if ($LASTEXITCODE -ne 0) { throw "matrix failed" }
Get-Content matrix.json
if (-not (Test-Path matrix.json)) { throw "matrix.json not created" }

Write-Host "=== creating dry data via python ==="
python "$PSScriptRoot/_dry_create_v37_data.py"
if ($LASTEXITCODE -ne 0) { throw "python dry data failed" }

$legacyCfg="configs"
$legacyData="reports/local/v37-dry-data/legacy/data"
$candidateCfg="configs"
$candidateData="reports/local/v37-dry-data/candidate/data"
# Ensure candidate configs exists (reuse configs)
if (-not (Test-Path $candidateCfg)) { Copy-Item -Recurse $legacyCfg $candidateCfg }

Write-Host "=== begin-cutover ==="
python -m scripts.ops target-v37-fresh-root begin-cutover --occurrence-root $occ --release-id v37-dry-1 --legacy-config-root $legacyCfg --legacy-data-root $legacyData --candidate-config-root $candidateCfg --candidate-data-root $candidateData --output "$occ/begin.json"
if ($LASTEXITCODE -ne 0) { throw "begin-cutover failed" }
Get-Content "$occ/begin.json"
Write-Host "=== stop-writers ==="
python -m scripts.ops target-v37-fresh-root stop-writers --occurrence-root $occ --output "$occ/stop.json"
if ($LASTEXITCODE -ne 0) { throw "stop-writers failed" }
Get-Content "$occ/stop.json"
Write-Host "=== switch-config ==="
python -m scripts.ops target-v37-fresh-root switch-config --occurrence-root $occ --output "$occ/cfg.json"
if ($LASTEXITCODE -ne 0) { throw "switch-config failed" }
Get-Content "$occ/cfg.json"; Get-Content "$occ/active-deployment.json"
Write-Host "=== switch-tables ==="
python -m scripts.ops target-v37-fresh-root switch-tables --occurrence-root $occ --output "$occ/tables.json"
if ($LASTEXITCODE -ne 0) { throw "switch-tables failed" }
Get-Content "$occ/tables.json"; Get-Content "$occ/active-deployment.json"
Write-Host "=== rollback ==="
python -m scripts.ops target-v37-fresh-root rollback --occurrence-root $occ --output "$occ/rollback.json"
if ($LASTEXITCODE -ne 0) { throw "rollback failed" }
Get-Content "$occ/rollback.json"; Get-Content "$occ/active-deployment.json"
Write-Host "=== DONE occ=$occ ==="
