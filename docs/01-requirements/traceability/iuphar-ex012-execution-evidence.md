# EX-012: bounded contract execution evidence

This is a partial engineering execution map for issue #13525, not an admission
receipt or a claim that the T01–T80 matrix has passed. The owner-authored CSV
baseline records grouped scenario descriptions; the mappings below cover only
the explicitly stated EX-012 criteria, not an invented oracle for every T-ID.

## Local execution on main 2e8cef884e672a223698c3ea30f7ebc7be90e28e

The following command completed with exit code 0: 155 tests passed, with three
Delta pyarrow-engine deprecation warnings.

```text
.venv/bin/python -m pytest -q tests/contract/test_gold_schema_snapshot_registry.py tests/contract/test_iuphar_extended_contracts.py tests/integration/config/test_contract_registry_active_surface_coverage.py tests/integration/composite/test_target_versioned_gold_bootstrap.py tests/architecture/test_gold_strict_validation_policy.py
```

| Criterion | Executed test nodes | Evidence and limits |
| --- | --- | --- |
| T76 versioned registry | `test_versioned_gold_schema_registry_contains_retained_versions`, `test_iuphar_extended_snapshot_matches_versioned_models`, `test_extended_snapshot_rejects_missing_fixture_entry`, `test_extended_snapshot_rejects_removed_registry_entry`, `test_versioned_gold_schema_matches_published_contract` in `tests/contract/test_gold_schema_snapshot_registry.py` | Checks lookup, models, published version/hash and negative removal. Historical snapshot checks run in the same module; this is not evidence for every T-ID. |
| T63/T77 field shapes | `test_classification_field_sets`, `test_nullable_string_fields_and_strict_extras`, `test_atomic_pairs`, `test_composite_rejects_standalone_detail_fields` in `tests/contract/test_iuphar_extended_contracts.py` | Checks 24 standalone and 13 Composite fields, strict extras, nullable string types and rejection of half pairs. |
| T39/T78 partial and semantic checks | `test_partial_annotation_requires_a_matched_target`, `test_reference_projection_accepts_reference_and_rejects_invented_pair` in `tests/contract/test_iuphar_extended_contracts.py` | Partial without target is rejected. The reference projection uses explicitly synthetic data; it does **not** establish acceptance against a source-backed reviewed fixture. |
| T55/T58 legacy and strict checks | `test_gold_schema_entity_matches_snapshot` in `tests/contract/test_gold_schema_snapshot_registry.py` and `tests/architecture/test_gold_strict_validation_policy.py` | Retained entity snapshots and strict validation policy are exercised by the command. This does not itself establish historical biological qualification. |
| Prepared 1.2 write | `test_target_version_survives_replay_and_selects_gold_write` in `tests/integration/composite/test_target_versioned_gold_bootstrap.py` | Configured bootstrap and Delta write preserve synthetic scalar values and string codes. The classifier is disabled; this is not full production replay or admission. |

## CI execution paths and gaps

`.github/workflows/tests.yml` defines `contract-confidence` to run
`tests/contract/` with the `no_api or not network` marker expression. Both
EX-012 contract modules carry `no_api`. This describes the configured lane, not
an assertion that it ran on this commit. `.github/workflows/pr-required.yml`
executes affected tests selected from the base/head diff; selection depends on
changed paths and is not an unconditional execution receipt. The registry,
schema and reference source routes include the corresponding contract checks.
The bootstrap integration test is not part of the `tests/contract/` lane.

The full individual T-ID/oracle-to-node mapping, exact CI run receipts and Gold
1.2 production qualification remain unverified. The reviewed-inputs ledger
contains 158 unresolved observations. Policy and traceability baseline approval
do not adjudicate those relationships.

### Bounded source-backed F086 self-review

On PR head `2aecf8be3d64c9208c6f00757c2127760273072d`, the following
command exited 0: 173 tests passed.

```text
.venv/bin/python -m pytest -q tests/contract/test_iuphar_extended_contracts.py tests/contract/test_gold_schema_snapshot_registry.py tests/integration/config/test_contract_registry_active_surface_coverage.py tests/unit/scripts/engineering/ci/test_pr_lane_results_iuphar_rf008.py
```

`test_source_backed_self_reviewed_membership_projection` checks target `1` and
family `0001` against both source-record hashes and their reciprocal membership,
then checks the projection and four substituted family/type fields. The fixture
records the owner-authorized self-review decision p.312. Its scope is one
relationship and `taxon=None`, not all ledger observations, independent biological
adjudication, species qualification or production admission. The accompanying
synthetic cross-target negative control is not source-backed acceptance. This
local execution is not a CI receipt for these nodes.

### Self-review of CALM / target 2351 conflicts

On 2026-12-03, the 18 `calm_2351` ledger observations were reviewed for
one narrow claim: whether their CALM symbol is a human gene identity for
IUPHAR **target** 2351. The self-review decision under owner authorization
p.312 is **reject that identity claim**, not reject the CALM genes or assert
that no interaction exists. The reviewed source records, counted as one-based
data records, are:

| Symbol | Source record numbers | Decision |
| --- | --- | --- |
| CALM1 | 18, 22, 3783, 3787, 10093, 10097 | Reject human target-2351 gene identity. |
| CALM2 | 19, 23, 3784, 3788, 10094, 10098 | Reject human target-2351 gene identity. |
| CALM3 | 20, 24, 3785, 3789, 10095, 10099 | Reject human target-2351 gene identity. |

All 18 records identify target `2351`, `target_name=cathepsin l` and
`gene_name=CTSL`. The pinned raw 2026.3.1 acquisition CSV has exactly one
target `2351` row, naming cathepsin L, human gene CTSL / HGNC:2537 and
Swiss-Prot P07711. Its SHA-256 is
`9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb`.
The independent NCBI Gene records identify human CTSL as [Gene 1514](https://www.ncbi.nlm.nih.gov/gene/1514),
CALM1 as [Gene 801](https://www.ncbi.nlm.nih.gov/gene/801), CALM2 as
[Gene 805](https://www.ncbi.nlm.nih.gov/gene/805), and CALM3 as
[Gene 808](https://www.ncbi.nlm.nih.gov/gene/808). Gene 1514 links target
object 2351. These are distinct gene identities, providing a negative control
against treating the three CALM symbols as CTSL. NCBI pages were checked on
2026-12-03; they are live references, not pinned release files.

GtoPdb also has a separate ligand identifier 2351 for calmodulin in a search
index, suggesting a possible namespace collision, but direct access required
login during this review. The collision is therefore a hypothesis, not a proven
cause. The above review does not change the draft ledger or establish the
remaining 140 observations, full T-ID coverage or production admission.

### Family 0104 source-consistency review

The `target_family_type_mismatch` selection has 127 ledger records: 126
target records and family record 101. The target records cover 13 distinct
target IDs. Comparing each target ID and normalized target name against the
pinned raw 2026.3.1 acquisition CSV found all 126 target records represented
under raw family `104`, named Lanosterol biosynthesis pathway. The raw
family number and the supplemental `0104` are compared as numeric labels;
this comparison does not establish a general zero-padding rule.

The raw source calls all these targets `enzyme`, whereas the supplemental
target records contain 81 `Enzyme.Transferase` and 45
`Enzyme.Oxidoreductase` assertions; family record 101 says
`Enzyme.Isomerase`. Raw coarse type does not decide which subtype is
correct. In particular, target `639` has both Transferase and
Oxidoreductase supplemental records. This is a bounded consistency review,
not independent biological adjudication: no subtype, ledger rejection or
production admission follows from matching the raw family label.

#### Human protein negative controls

On 2026-12-03, two reviewed UniProtKB entries were checked independently of
the supplemental CSV. These decisions are limited to the named human protein
accessions; they do not adjudicate the other species or the entire family.

| Ledger data records | Reviewed source | Self-review under p.312 |
| --- | --- | --- |
| 2456, 10146, 20411 | [P04035](https://rest.uniprot.org/uniprotkb/P04035.txt): human HMGCR, EC 1.1.1.34 | The Oxidoreductase assertion agrees with the cited human protein. |
| 2459, 10149, 20414 | P04035: human HMGCR, EC 1.1.1.34 | Reject the Transferase assertion for this human protein; the same records also carry KNG1, not HMGCR. |
| 5479, 13284, 23648 | [P48449](https://rest.uniprot.org/uniprotkb/P48449.txt): human LSS, EC 5.4.99.7 | Reject the Transferase assertion for this human protein; EC class 5 is an isomerase. |

The human accessions above provide a counterexample to copying a single
family-level enzyme type onto every member. UniProtKB entries are live
references, not pinned release artifacts; these decisions do not mutate the
draft ledger, constitute a production acceptance receipt, or resolve records
with other accessions.

The following additional human protein records were checked against UniProtKB
on 2026-12-03. The table compares only the broad EC class with the supplemental
type; `agrees` is not an independent acceptance of family membership, gene
identity, or the complete record. `Differs` rejects that broad type for the
named human protein only. Links are UniProtKB entry text endpoints of the form
`https://rest.uniprot.org/uniprotkb/{accession}.txt`.

| Human accession | Ledger data records | UniProtKB EC | Supplemental type | Result |
| --- | --- | --- | --- | --- |
| P24752 | 1121, 13016, 18291 | 2.3.1.9 | Transferase | Agrees |
| Q9BWD1 | 2932, 10629, 21280 | 2.3.1.9 | Transferase | Agrees |
| Q01581 | 2445, 16317, 20544 | 2.3.3.10 | Oxidoreductase | Differs: EC class 2 |
| P54868 | 3706, 11822, 21258 | 2.3.3.10 | Oxidoreductase | Differs: EC class 2 |
| Q03426 | 2299, 14458, 23370 | 2.7.1.36 | Transferase | Agrees |
| Q15126 | 5666, 11849, 21684 | 2.7.4.2 | Transferase | Agrees |
| P53602 | 6150, 9035, 19690 | 4.1.1.33 | Oxidoreductase | Differs: EC class 4 |
| O95749 | 5110, 10047, 20620 | 2.5.1.- | Transferase | Agrees at EC class level only |
| P14324 | 5520, 15686, 23122 | 2.5.1.10 | Transferase | Agrees |
| P37268 | 1225, 10038, 21881 | 2.5.1.21 | Transferase | Agrees |
| Q14534 | 1896, 10343, 18734 | 1.14.14.17 | Oxidoreductase | Agrees |

#### Species-specific EC comparison for all 126 mismatch target rows

On 2026-12-03 the comparison was extended to the rat and mouse accessions,
and the previously reported human results were rechecked. The exact UniProtKB
REST response is retained as
`configs/reference/iuphar/extended-v1/ex012-uniprot-2026-04.tsv`, SHA-256
`9c6e8a19e31761488caee8e73e008b2dfdbea7975c1c9b52b8c099a66520c9a0`.
It was retrieved from `https://rest.uniprot.org/uniprotkb/search` at
13:44:45 UTC with an OR query for the 39 distinct accessions, fields
`accession,reviewed,id,organism_id,gene_primary,ec`, format `tsv`, size 500.
The response reported UniProt release `2026_04` and 39 results. The comparison
uses this saved response, not a later potentially changed live annotation.

For each ledger entry, the supplemental source file and record hashes were
checked; the accession was located in the matching species-specific column of
the pinned GtoPdb raw target and family 104, and the raw species-specific gene
symbol was compared with UniProt. The table groups the one-based supplemental
record numbers by human, mouse and rat, in the same order as the accessions.
`Agrees`/`differs` means only that the first EC digit for the named protein
does/does not agree with the supplemental `Enzyme.Transferase` (2) or
`Enzyme.Oxidoreductase` (1) assertion. The full EC values and review status are
in the saved response; a dash or multiple EC values is not treated as a precise
enzyme-reaction acceptance.

| Target | Supplemental type | Human, mouse, rat accessions | Corresponding ledger record numbers | EC comparison |
| --- | --- | --- | --- | --- |
| 638 | Oxidoreductase | Q01581, Q8JZK9, P17425 | 2445, 16317, 20544; 2446, 16318, 20545; 2444, 16316, 20543 | Differs |
| 639 | Oxidoreductase | P04035, Q01237, P51639 | 2456, 10146, 20411; 2458, 10148, 20413; 2457, 10147, 20412 | Agrees |
| 639 | Transferase | P04035, Q01237, P51639 | 2459, 10149, 20414; 2461, 10151, 20416; 2460, 10150, 20415 | Differs |
| 640 | Transferase | Q03426, Q9R008, P17256 | 2299, 14458, 23370; 2300, 14459, 23371; 2298, 14457, 23369 | Agrees |
| 641 | Transferase | Q15126, Q9D1G2, Q5RK24* | 5666, 11849, 21684; 5668, 11851, 21686; 5667, 11850, 21685 | Agrees |
| 642 | Oxidoreductase | P53602, Q99JF5, Q62967 | 6150, 9035, 19690; 6152, 9037, 19692; 6151, 9036, 19691 | Differs |
| 643 | Transferase | O95749, Q9WTN0, Q6F596 | 5110, 10047, 20620; 5112, 10049, 20622; 5111, 10048, 20621 | Agrees |
| 644 | Transferase | P14324, Q920E5, P05369 | 5520, 15686, 23122; 5521, 15687, 23123; 5519, 15685, 23121 | Agrees |
| 645 | Transferase | P37268, P53798, Q02769 | 1225, 10038, 21881; 1226, 10039, 21882; 1227, 10040, 21883 | Agrees |
| 2432 | Oxidoreductase | P54868, P54869, P22791 | 3706, 11822, 21258; 3707, 11823, 21259; 3705, 11821, 21257 | Differs |
| 2433 | Oxidoreductase | Q14534, P52019, P52020 | 1896, 10343, 18734; 1894, 10341, 18732; 1895, 10342, 18733 | Agrees |
| 2434 | Transferase | P48449, Q8BLN5, P48450 | 5479, 13284, 23648; 5481, 13286, 23650; 5480, 13285, 23649 | Differs |
| 2435 | Transferase | P24752, Q8QZT1, P17764 | 1121, 13016, 18291; 1122, 13017, 18292; 1120, 13015, 18290 | Agrees |
| 2436 | Transferase | Q9BWD1, Q8CAY6, Q5XI22 | 2932, 10629, 21280; 2931, 10628, 21279; 2930, 10627, 21278 | Agrees |

This gives 78 agreeing and 45 differing records backed by reviewed UniProtKB
entries, plus three agreeing records for Q5RK24, which is **unreviewed** in
UniProt. As a separate check, NCBI Gene 310645 identifies rat Pmvk, links
Q5RK24 to provisional RefSeq NP_001008353.1 and lists EC 2.7.4.2; its
functional evidence includes inferred annotations. This corroborates the
bounded class comparison, not experimental validation of every assertion.
See `https://www.ncbi.nlm.nih.gov/gene/310645` (checked 2026-12-03).

For target 639 the nine Transferase rows also carry `HGNC_NAME=KNG1` while
their `gene_name` and raw target say HMGCR. The apparent type and identity
conflicts are separate decisions. The supplemental rows repeat human HGNC
fields alongside rat/mouse accessions; agreement of the raw species-specific
symbol with UniProt does not establish that those mixed supplemental fields
form an admissible species-scoped identity. Nor does agreement of a broad EC
class independently prove the membership, reaction, or correctness of an
entire row. The 126 rows include repeated records and are not 126 independent
adjudications for statistical support. No ledger decisions, policy status,
production admission, or T-ID PASS follows from this comparison.

The following offline check reproduces the row/source join and EC counts from
the pinned inputs; it does not independently establish the truth of their
annotations:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python - <<'PY'
import csv, hashlib, json
from collections import Counter
from pathlib import Path
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import parse_supplemental_csv

base = Path('configs/reference/iuphar')
ext = base / 'extended-v1'
raw = base / '2026.3.1/sources/acquisition/raw/targets_and_families.csv'
uniprot = ext / 'ex012-uniprot-2026-04.tsv'
assert hashlib.sha256(raw.read_bytes()).hexdigest() == '9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb'
assert hashlib.sha256(uniprot.read_bytes()).hexdigest() == '9c6e8a19e31761488caee8e73e008b2dfdbea7975c1c9b52b8c099a66520c9a0'
with raw.open(encoding='utf-8-sig', newline='') as handle:
    next(handle)
    raw_rows = list(csv.DictReader(handle))
with uniprot.open(encoding='utf-8', newline='') as handle:
    proteins = {row['Entry']: row for row in csv.DictReader(handle, delimiter='\t')}
name = '_IUPHAR_target.csv'
source = parse_supplemental_csv((base / '2026.3.1/sources/reviewed' / name).read_bytes(), name)
ledger = json.loads((ext / 'reviewed-inputs.json').read_bytes())['ledger']
evidence = {(row['source'], row['source_row']): row for row in json.loads((ext / 'ledger-source-evidence.json').read_bytes())['entries']}
selected = [row for row in ledger if row['source'] == name and 'target_family_type_mismatch' in row['rules']]
counts, groups = Counter(), set()
for item in selected:
    row = source.records[item['source_row'] - 1]
    saved = evidence[(name, item['source_row'])]
    assert row.sha256 == item['record_sha256'] == saved['record_sha256']
    assert source.sha256 == item['source_sha256'] == saved['source_sha256']
    assert dict(row.fields) == saved['source_fields']
    fields, protein = row.fields, proteins[row.fields['swissprot']]
    species = {'9606': 'Human', '10090': 'Mouse', '10116': 'Rat'}[protein['Organism (ID)']]
    symbol = {'Human': 'HGNC symbol', 'Mouse': 'MGI symbol', 'Rat': 'RGD symbol'}[species]
    matches = [r for r in raw_rows if r['Target id'] == fields['target_id'] and r['Family id'] == '104' and fields['swissprot'] in r[species + ' SwissProt'].split('|')]
    assert matches and protein['Gene Names (primary)'] in {r[symbol] for r in matches}
    classes = {value.strip().split('.')[0] for value in protein['EC number'].split(';') if value.strip()}
    expected = {'Enzyme.Transferase': '2', 'Enzyme.Oxidoreductase': '1'}[fields['type']]
    assert len(classes) == 1
    result = 'agrees' if classes == {expected} else 'differs'
    counts[(protein['Reviewed'], result)] += 1
    groups.add((fields['target_id'], fields['type'], species))
assert len(selected) == 126 and len(proteins) == 39 and len(groups) == 42
assert counts == {('reviewed', 'agrees'): 78, ('reviewed', 'differs'): 45, ('unreviewed', 'agrees'): 3}
print('126 records; 42 target/type/species groups; 39 accessions:', dict(counts))
PY
```

At branch head `cc6b70b732acfd73ebcde394bb8787e8c04e4d11`, rerunning the
five-module command in the local execution section above completed with exit
code 0: 159 tests passed, including three Delta-engine deprecation warnings.
Those engineering tests are not a qualification receipt for the 127 records.

### Bounded CI execution receipt

PR #13703 head `2d34b30c7075cf1240d6bb91cee85c5886554d22` has a successful
PR Gate run `46989767195`. Its Class lane job `143854199666` logged an actual
pytest invocation of `tests/integration/composite/test_target_versioned_gold_bootstrap.py`
with `-m not serial`: five cases completed at 100%, including the `1.2.0`
parameter; its affected-pytest result was success. The three Delta engine
deprecation warnings include that parameter. This receipt applies to that head
and selected test module only: the input is synthetic, the classifier is
disabled, and it is not a source-backed admission or production replay.

The later documentation PR #13709 head
`8293cf35524089a5b0728240bf0e0f713c442583` has a successful PR Gate run
`47054065945`, but its Class lane and Architecture tests were skipped. Its
green aggregate is therefore not a receipt for executing the EX-012 contract
or bootstrap tests. Neither run supplies the full T-ID/oracle execution matrix.

### Production admission boundary

On main `312c14bb2da71d81bf8df8bd44775d1e376a9d48`, the candidate profile's
`acceptance` is null and `curator_reviewed` is false. Independently of the
policy decision in issue #13518 and the owner-authorized self-review, the
runtime `optional_exact_scope_overlay` rejects any non-null extended reference
when `require_acceptance=True` with `ValueError: exact-scope overlay has no
production acceptance contract`. The explicit negative controls
`test_production_admission_fail_closed_for_draft_extended_v1` and
`test_load_profile_rejects_exact_scope_overlay_for_production_enrich` passed
locally. This is the current fail-closed implementation, not a successful
production qualification; inactive Gold exports can still be tested without
activating this overlay.
