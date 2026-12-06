# Replaying the Gold family v3 RF-008 qualification

The accepted profile is `configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json`, SHA-256 `3b973ee18f02cbd59e22a943aebc1b8098c2d7061b39af0e6b2a106e88a374fe`. Its original receipt has SHA-256 `800c7640b57c466ef29370e63b248a1a1ba58131aa46d06a8fe8349ffc5b9e65`. The original RF-008 run on commit `65d60a425e8e6131474f84bf89f8ccf5b8f0ecb6` validated 99 frozen cases through the ChEMBL pipeline. Each of the 23 qualified rules has a witness, and six held cases retain an empty effective class.

The v2 receipt schema records the acquisition machine's local file URIs. `replay.json` maps every original reference to the same artifact bytes in `rf008-replay.zip` by kind and SHA-256. This includes the nested row evidence, frozen labels and their sources, Stage0 inputs, native pipeline report and the six original classifier outputs. The registry and snapshot dependencies come from the shipped release directory. `qualification-profile.json` in the archive contains the shadow profile submitted to RF-008. The accepted profile adds the resulting receipt pin.

Run the following PowerShell commands from the repository root with the project environment installed. They create a new local replay directory. The inputs are read from the shipped configuration and archive.

```powershell
$repo = (Get-Location).Path
$py = Join-Path $repo '.venv-win/Scripts/python.exe'
$package = Join-Path $repo 'data/iuphar_target_class/gold-qualification/rf008'
$release = Join-Path $repo 'configs/reference/iuphar/2026.3.1'
$index = Get-Content (Join-Path $package 'replay.json') -Raw | ConvertFrom-Json
$receiptPath = Join-Path $release 'acceptance-gold-family-v3.json'
$receipt = Get-Content $receiptPath -Raw | ConvertFrom-Json
$archive = Join-Path $package $index.archive.path
if ((Get-FileHash $receiptPath).Hash -ne $index.acceptance_sha256 -or
    (Get-FileHash (Join-Path $release 'profile-gold-family-v3.json')).Hash -ne $index.accepted_profile_sha256 -or
    (Get-FileHash $archive).Hash -ne $index.archive.sha256) { throw 'Release digest mismatch' }

$work = Join-Path $repo ('reports/local/rf008-replay-' + [guid]::NewGuid().ToString())
Expand-Archive -LiteralPath $archive -DestinationPath $work
Copy-Item -LiteralPath $release -Destination (Join-Path $work 'release') -Recurse
Copy-Item -LiteralPath (Join-Path $work 'qualification-profile.json') -Destination (Join-Path $work 'release')
$expected = $receipt.artifact_references | ForEach-Object { $_.kind + '/' + $_.sha256 } | Sort-Object
$actual = $index.references | ForEach-Object { $_.kind + '/' + $_.sha256 } | Sort-Object
if (Compare-Object $expected $actual) { throw 'Receipt reference mismatch' }
foreach ($ref in $index.references) {
    if ((Get-FileHash (Join-Path $work $ref.path)).Hash -ne $ref.sha256) { throw $ref.path }
}

$oldPythonPath = $env:PYTHONPATH
Push-Location $work
try {
    $env:PYTHONPATH = $repo + [IO.Path]::PathSeparator + (Join-Path $repo 'src')
    & $py -B -m scripts.engineering.qa iuphar-target-acceptance `
        --profile release/qualification-profile.json --profile-sha256 $index.qualification_profile_sha256 `
        --stage0-manifest stage0/manifest.json --expected-labels reference/expected-labels.json `
        --expected-labels-sha256 $receipt.expected_labels_sha256 `
        --pipeline-proof proof/manifest.json --pipeline-report native-report/pipeline-run-report.json `
        --run-id $index.run_id --run-started-at $index.run_started_at --output-dir rerun
    if ($LASTEXITCODE -ne 0) { throw 'RF-008 did not pass' }
    foreach ($file in $receipt.output_sha256.PSObject.Properties) {
        if ((Get-FileHash (Join-Path 'rerun' $file.Name)).Hash -ne $file.Value) { throw $file.Name }
    }
} finally {
    $env:PYTHONPATH = $oldPythonPath
    Pop-Location
}
```

The replay writes its own receipt and pipeline-verification reports under `rerun/`. The output hashes, reference coverage and five admission checks reproduce the original bounded run. Acquisition URIs and elapsed time describe the replay occurrence. The shipped receipt remains the release identity.
