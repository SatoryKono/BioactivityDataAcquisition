# Offline IUPHAR classification profile for ChEMBL 37 targets

This research profile uses the V37 table contract (3.7.0) and GtoPdb
2026.3.1. Its acceptance field is null. It does not change the operational
profile, the input data or the set of eligible targets.

## Rebuild from the repository root

Use the BioETL Python environment. The directory `reports/local/v37-replay`
must be new. The snapshot builder checks the source bytes and refuses to
replace an existing directory. The following commands use PowerShell.

```powershell
$src = 'configs/reference/iuphar/2026.3.1/sources'
$inputDir = 'configs/reference/iuphar/v37-offline'
$dest = 'reports/local/v37-replay'
python -m scripts.engineering.qa.iuphar_snapshot_build `
  --acquisition "$src/acquisition/acquisition.json" `
  --acquisition-sha256 bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02 `
  --coverage "$src/coverage/coverage.json" `
  --coverage-sha256 b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e `
  --matching-policy-version hgnc-uniprot-reviewed-target-class-v3 `
  --supplemental-csv-dir "$src/reviewed" `
  --reviewed-inputs "$inputDir/reviewed-inputs.json" `
  --reviewed-inputs-sha256 5bfb31189afaaa500927c179951f103fb2ac5492594135e0ec986376b661a756 `
  --gold-family-approvals "$inputDir/gold-family-approvals-v3.1.json" `
  --gold-family-approvals-sha256 516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce `
  --output-dir $dest
if ($LASTEXITCODE -ne 0) { throw 'Snapshot build failed' }
Copy-Item -LiteralPath "$inputDir/profile-offline.template.json" -Destination "$dest/profile-offline.json"
Copy-Item -LiteralPath "$inputDir/evidence.json" -Destination $dest
```

Load `profile-offline.json` with `load_profile`, the expected SHA-256
`2d8c773179eba5db2d44f7c88056a4c599bfa7ea92ca2e0ebbef550434b94e58`
and `require_acceptance=False` for offline classification. The builder's
generic `profile.json` uses a different rules version. The snapshot digest
must be `b623dc8aa2d9bbc0e5b6e769e8fe2be896ecc2d4f74d8c9fa6ced4a4c2bbf09f`.
Run `pytest tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py`
to check the build, the evidence references and the operational rejection.

## Scope and interpretation

The starting point is the RF-006 release profile with digest
`a60c4b7da1baf42828ff7a50a4ad478cb53f3e09537eca02c085f77fcaf0cfab`.
Six inherited supplemental records identify the original RF-008 approval
document by its byte digest in place of machine-local file URLs. This change
does not grant approval to the extension.

Each new decision points to one record in `evidence.json` by digest and
evidence ID. These are AI reviews of specific ChEMBL components and
UniProtKB 2026_04 entries. `review` and `agreement` describe the initial
screen. For disputed cases, see `adjudication` or `prior_review` and the
final `verdict` and `approved_class`. The registry's `manual_review` origin
denotes individual decisions. There is no claim of human sign-off.

- 628 local decisions use the existing target, taxon and accession key.
- 16 human proteasome decisions also require matching component evidence
  and its fingerprint. Six ATPase motor chains map to Enzyme. The ten lid
  and outer-ring chains have positive structural or regulatory evidence.
- The local decisions preserve provider fields. Review again on changes to
  identity, functional evidence, taxonomy or the upstream reference profile.

The isolated Silver (10,714 rows) and Gold (9,142 current targets) replay
used the fixed target set of the ChEMBL 37 backfill on 2026-12-16. No Delta
tables are distributed here. Rebuilding the profile alone does not reproduce
that input cohort.

| Effective class | Before | After | Added |
| --- | ---: | ---: | ---: |
| Enzyme | 4,096 | 4,173 | 77 |
| Ion Channel | 437 | 437 | 0 |
| Other Protein Target | 2,058 | 2,618 | 560 |
| Receptor | 1,409 | 1,413 | 4 |
| Transporter | 414 | 417 | 3 |
| Missing | 728 | 84 | −644 |

The 9,058 populated values include 61 new assignments with a retained
`requires_review` flag. Of those, 51 have an EC/name discrepancy and ten
have ambiguous provider matches. The other 583 new decisions are resolved.
The observed 99.0812% is field coverage. Accuracy on unseen targets was
not measured.
