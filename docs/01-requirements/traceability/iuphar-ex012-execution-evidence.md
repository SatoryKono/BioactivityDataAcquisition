______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-09'

______________________________________________________________________
# EX-012: bounded contract execution evidence

This is a partial engineering execution map for issue #13525, not an admission
receipt or a claim that the T01–T80 matrix has passed. The owner-authorized,
agent-authored CSV baseline records grouped scenario descriptions; the mappings
below cover only the explicitly stated EX-012 criteria, not an invented oracle
for every T-ID.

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

The full individual T-ID/oracle-to-node mapping, CI receipts for an eventual PR
head and Gold 1.2 production qualification remain unverified. The reviewed-inputs
ledger contains 158 unresolved observations. Policy and traceability baseline
approval do not adjudicate those relationships.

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

The local test `test_self_reviewed_calm_identity_rejections_are_source_bound`
now checks the pinned raw target and each of the 18 draft record hashes before
constructing a **test-only** reference with the three human CALM identities
rejected for target 2351. Indexed and exhaustive searches both return
`incompatible` for CALM1/2/3, with six source-bound decisions each; CTSL
remains `unknown` because this bounded reference does not claim complete
coverage. The test does not independently re-fetch NCBI or modify the draft
ledger. Its source SHA-256 was
`5f6e4f59b7ce18153d52572cfbc3b85b41b504eea4c6b15b3d1c6345029f00cf`.
The raw CSV, supplemental CSV, draft ledger and parser now also select this
catalog test in the PR impact map. The following local command completed
with **131 passed**, including the catalog, selector and F086 contract tests;
this is not a CI receipt:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/unit/iuphar_target_class/test_reference_catalog_contract.py tests/unit/scripts/engineering/ci/test_pr_lane_results_iuphar_rf008.py tests/contract/test_iuphar_extended_contracts.py
```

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

#### Cross-species gene-anchor review

For each of the 42 target/type/accession cases in the table, the three listed
record numbers carry the same protein accession but different species-specific
Ensembl and Entrez gene anchors. Comparing both anchors to the matching raw
GtoPdb species columns yields exactly one coherent record per triplet: in the
human accession triplet it is the first record, in the mouse triplet the second,
and in the rat triplet the third. The other two records in each triplet do not
agree with that accession's species-specific gene anchors. Thus, of the 126
numbered rows, 42 have both checked anchors consistent and 84 have a mixed
species pairing. This is a decision on those two anchors only, not acceptance
or rejection of the whole record; other fields and source accuracy are not
established by this comparison. In particular, target 639's Transferase
records also have the separate KNG1/HMGCR conflict described above.

The earlier F086 test selected the first supplemental record in each triplet
as provenance. Under this check 28 of those 42 selections used mixed-species
anchors. The test now selects the uniquely coherent record for both membership
and any accepted type assertion, and verifies the selected provenance after
projection. A negative-control run substituted the earlier first-record rule:
`test_source_reviewed_enzyme_projection[638-Enzyme.Oxidoreductase-10090]`
failed because human `ENSG00000112972` / `3157` was selected where mouse
`ENSMUSG00000093930` / `208715` was expected. This control concerns the test
reference only; it neither changes the draft ledger nor qualifies production.
On the working tree based on main `ca5d293fa7d0e14fad2e95424cdb79aa2aae46c2`,
the updated contract test had SHA-256
`74f5cb105579b7a9b0ca7eeb479a7f14b8558bc1de5551479ae28b9ade37ce80`.
The 42 cases passed locally, and the combined contract, integration,
architecture, selector and graph selection below passed **293 tests**, with
three Delta pyarrow deprecation warnings. Neither result is a CI receipt.

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/contract/test_iuphar_extended_contracts.py::test_source_reviewed_enzyme_projection
```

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

### Review of the remaining selected family and type examples

The pinned release closure `src/iuphar_target_class/gtopdb_2026_3_1.py`
identifies its source as the 2026.3.1 public SQL dump and records archive
SHA-256 `225dd1d3928012d8d0f2f3e79445f6e32d9d284222a212e15a09e56c60da0874`
and SQL SHA-256
`5a50518bd2f8ce512ef270fe7ebd4937e7af8debb9db389ce1a8f15fad8c2b0d`.
The SQL dump is not included in this checkout, so its bytes were not rehashed
here. The closure has `family_only` capability; it is not a complete independent
biological reference. The table below records narrow self-review decisions
under p.312, not decisions on all fields in each draft observation.

| Source data record | Checked facts and bounded decision |
| --- | --- |
| family 101, ID `0104` | Pinned raw family `104` contains exactly the same 15 target IDs. Its official closure is `(104, 'enzyme', (690,))`, while the supplemental parent is `0690-2` and its family type is `Enzyme.Isomerase`. The pinned source does not support that parent as the official immediate edge, nor a uniform subtype for every target: the EC examples above differ. Do not admit either claim solely from this row. |
| family 128, ID `0139` | Closure `(139, 'grouping', (863,))`; the explicitly compared numeric parent corresponds to supplemental `0863`. The closure does not establish the supplemental `Enzyme.Transferase/3-02` as a target type. |
| family 229, ID `0241` | Closure `(241, 'grouping', (690,))`, not supplemental parent `0690-4`. The grouped family record does not independently establish `Enzyme.Hydrolase/3-02` for its targets. |
| family 518–523, IDs `0690-1` through `0690-6` | None is an exact ID in the numeric pinned target-family closure; the closure contains `(690, 'grouping', ())`. Do not publish these local-looking spellings as official family IDs on that evidence. This is not a claim about all possible upstream releases; the runtime identifies synthetic/local IDs by explicit prefixes, not by hyphens alone. |
| family 645, ID `0864-1` | Not an exact ID in that closure; `(864, 'grouping', ())` is present. No official alias or biological edge is accepted from the spelling alone. |
| family 529, ID `0698` | Closure `(698, 'grouping', (690,))`; supplemental parent `0690-2` is not the immediate closure parent. The name `Kinases` does not identify family `1054`. |
| family 806, ID `1054` | Closure `(1054, 'other_protein', (970,))`; raw family `1054` is named `Kinases (Plasmodium spp.)` and has exactly target IDs `2972`, `3013`, `3073`, `3105`, matching the supplemental set. The source type is not the supplemental `Ion Channel.Voltage-gated ion channel/2-04`; no such target-type assertion is admitted from this row. |
| target 1, ID `1238`, Q8TCD5 | Raw source identifies human NT5C in family `248`. UniProtKB reports reviewed human NT5C with EC `3.1.3.-`, consistent with the broad Hydrolase name. The empty supplemental subunit/species fields do not prove absence of a component or other species. |
| target 85, ID `3128`, Q9NR19 | Raw source identifies human ACSS2 in family `1036`. UniProtKB reports reviewed human ACSS2 with EC `6.2.1.-; 6.2.1.1; 6.2.1.17`: the supplemental `Enzyme.Transferase` broad type is not supported for this accession. No replacement type/index is inferred. |

For these two protein examples the UniProtKB REST response was retrieved on
2026-12-03 16:57 UTC using `accession,reviewed,id,organism_id,gene_primary,ec`;
the server reported release `2026_04` and two results. The saved response is
`configs/reference/iuphar/extended-v1/ex012-uniprot-additional-2026-04.tsv`,
SHA-256 `8ac62c9cdc83ca33d9d2c9183bedf63558c8770607b02c3a0ac1db5da608b74d`.
`test_other_enzyme_records_against_pinned_sources` checks the response, source
and record digests, the raw human accession and gene, and the EC-class result
for each row. It does not establish the entire record or the type index.
For target 3128 the supplemental family name is `Acyl-CoA synthetase`, while
the raw source says `Acyl-CoA synthetases`; the shared family ID does not by
itself establish that these names are interchangeable. A shared `3-02` index
is not treated as a unique enzyme-class mapping. The explicit `0139` / `139`
and similar comparisons above are scoped to these records, not a general
identifier-normalization rule. The local closure comparison can be reproduced:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python - <<'PY'
from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS
wanted = {104, 139, 241, 690, 698, 863, 864, 970, 1054}
for row in FAMILY_ROWS:
    if row[0] in wanted:
        print(row)
PY
```

The checked output was `(104, 'enzyme', (690,))`, `(139, 'grouping', (863,))`,
`(241, 'grouping', (690,))`, `(690, 'grouping', ())`,
`(698, 'grouping', (690,))`, `(863, 'grouping', (691,))`,
`(864, 'grouping', ())`, `(970, 'grouping', (982,))` and
`(1054, 'other_protein', (970,))`. This review does not change the draft
ledger or establish full source-record adjudication or production admission.

The contract suite now binds each of the twelve selected family records to its
ledger source and record hashes and the pinned closure. It checks the scoped
raw target sets for families 104 and 1054 and rejects unsupported exact IDs or
parents through the family graph. A separate F086 control accepts the bounded
self-reviewed family-0104 projection for target 639 and rejects substitution of
`0690-2`. These thirteen named cases are included in the exact-head execution
matrix as `additional-source-family`. They test these specific comparisons, not
the truth of every field, a general identifier conversion, or ledger admission.

### Expanded source-bound F086 fixture

The p.312 self-review also supplies an **offline test reference**, not a
production acceptance receipt, in
`tests/fixtures/golden/gold/iuphar_self_reviewed_lanosterol_v1.json`. Its
42 individually named target/type/taxon cases cover all 126 target records in
the mismatch selection, without counting their repeated source rows as
independent examples. Each case checks the source and record hashes, family
membership in the pinned raw and supplemental inputs, the taxon-specific
accession and gene symbol, and the pinned UniProt EC-class comparison above.
The family-104/0104 correspondence is explicitly scoped to this fixture.

For this test reference, 26 distinct target/type/taxon assertions with a
reviewed UniProt EC-class match are accepted; 15 with an EC-class conflict are
not accepted. The remaining rat Q5RK24 assertion is deliberately not admitted
to the fixture's type reference, because its UniProt entry is unreviewed,
even though the broader class comparison agrees. An accepted type/index is a
bounded reference assertion, not proof that the index is a unique EC mapping.
For the conflicting target-639 Transferase cases the reference instead
retains the separately checked Oxidoreductase pair. Each case checks the
expected semantic projection, record provenance, rejection of the unsupported
type pair or substitution of the family type, and rejection of another taxon.
Rejection from this deliberately bounded fixture does not prove the biological
negation of every excluded assertion.

On a working tree based on main `312c14bb2da71d81bf8df8bd44775d1e376a9d48`,
the contract test source had SHA-256
`94bc4e336eae30637ddd30c0a7216cfa6539db4adf80c85edb28da038964a227` and the
fixture had SHA-256
`92782c4fdf45d7ea289f31ae164c91352b532db81b6c4e678a0883ecc84b20d1`.
The following command exited 0 with **230 passed, 3 warnings**, including
all 42 source-bound cases, strict/legacy/registry checks and the CI selector
controls; the warnings were the existing Delta pyarrow-engine deprecations.

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/contract/test_iuphar_extended_contracts.py tests/contract/test_gold_schema_snapshot_registry.py tests/integration/config/test_contract_registry_active_surface_coverage.py tests/integration/composite/test_target_versioned_gold_bootstrap.py tests/architecture/test_gold_strict_validation_policy.py tests/unit/scripts/engineering/ci/test_pr_lane_results_iuphar_rf008.py
```

Separately, the family graph, hierarchy, catalog, CALM T52 negative control
and pipeline ambiguous-candidate tests passed locally: **63 passed**. These
engineering cases do not provide an individual oracle for every T36–T51 ID:
the owner baseline gives that range only a shared description. A node named
T52 verifies its constructed CALM1 case, not all three CALM symbols.

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/unit/iuphar_target_class/test_extended_reference_resolution.py tests/unit/iuphar_target_class/test_hierarchy.py tests/unit/iuphar_target_class/test_reference_catalog_contract.py tests/unit/iuphar_target_class/test_extended_text_matching.py::test_t52_calm_symbols_are_not_accepted_when_ledger_blocks tests/unit/iuphar_target_class/test_pipeline_extended_regressions.py::test_reference_projection_requires_covered_ambiguous_candidates
```

#### Reviewer-authored candidate T-ID partition

The following is a **new, reviewer-authored allocation** within the baseline's
shared T36–T52 description, not a reconstruction of individual original
oracles. It makes the individual tests and expected results reviewable without
claiming that the issue assigned these precise cases to these IDs. `R` denotes
`tests/unit/iuphar_target_class/test_extended_reference_resolution.py`;
`C` denotes `tests/contract/test_iuphar_extended_contracts.py`. The R fixtures
are synthetic; C's source-backed scope and limitations are described above.

| Candidate ID | Test node suffix | Input and expected oracle | Local result |
| --- | --- | --- | --- |
| T39 | `C::test_partial_annotation_requires_a_matched_target` | Both Gold schemas reject matched/partial without a target ID, then retain a supplied string ID. | 2 passed |
| T42 | `R::test_chain_consensus_and_validator` | Candidates with compatible parent/child memberships agree on the child and type; altered projections fail validation. | passed |
| T43 | `R::test_incomparable_and_graph_defects_fail_closed` | Incomparable memberships do not produce a family; missing parents and cycles report an invalid graph. | passed |
| T44 | `R::test_transitive_memberships_choose_child_but_parent_alone_does_not` | A supplied child is selected over its ancestor; an ancestor alone does not invent a child. | passed |
| T45 | `R::test_shared_ancestor_does_not_resolve_incomparable_families` | A common ancestor does not choose between two incomparable siblings. | passed |
| T46 | `R::test_synthetic_key_is_not_published_as_official_family_id` | A `local:` family key does not become an official family pair. | passed |
| T47 | `R::test_family_ids_are_not_implicitly_normalized_or_inferred` | Exact IDs `104` and `0104` are not silently equated. | passed |
| T48 | `R::test_family_identifier_alias_requires_explicit_provenance` | The explicit reviewed alias enables the mapping; removing it leaves the family unresolved. | passed |
| T49 | `R::test_type_pair_is_target_specific_even_if_index_is_shared` | A shared `3-02` index does not replace the target-specific type name. | passed |
| T50 | `R::test_family_membership_does_not_replace_target_specific_type` | Family membership does not substitute a family label for a target's type. | passed |
| T78 | `C::test_atomic_pairs`, `C::test_source_reviewed_enzyme_projection` | Both schemas reject half pairs and retain string codes; the bounded source reference rejects unsupported type or taxon substitutions. | 8 + 42 passed |

On Python 3.13.5, the named selection produced **61 passed** with no skipped or
xfail cases. The R source SHA-256 was
`aa105d0f4983868e60df5cb53f8fa2706ed587c93979f47e1ae0519e3b4db5aa`; C and
fixture hashes are above. This is an executed local engineering mapping only;
it does not supply the remaining T-ID oracles, full CI matrix, or biological
method qualification. The selection can be rerun by passing the table's node
suffixes to pytest; the 230- and 63-test commands above execute all these
nodes as well.

The impact selector now maps the new fixture, raw acquisition CSV, draft
ledger and saved UniProt TSV to the F086 contract module. Local
`build_shadow_compare` controls returned that module for each path, without
selecting the full suite. Mapping is not execution: a `docs/**` change alone
does not make the PR tests gate required, and a later PR's actual selected
nodes and CI head must be inspected separately. For the six-path working-tree
diff containing the test, fixture, selector, selector test, evidence and
UniProt TSV, the local classifier selected `tests` and `docs-governance` as
required; shadow selection included the F086 module and selector test among
37 paths, with no unclassified files. No CI receipt for these 42 cases is
claimed here. These bounded cases do not resolve the draft ledger, qualify an
unreviewed full source record, satisfy the production admission sampling
policy, or establish the full T-ID/oracle and CI execution matrices.

The evidence-document impact route now also selects the reference-resolution
module used by candidate T42–T50, the versioned Gold bootstrap module and the
strict Gold validation-policy module. A selector regression test failed before
these three paths were added and passed afterwards. The following local command
completed with **65 passed**, including three Delta pyarrow deprecation warnings:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/unit/scripts/engineering/ci/test_pr_lane_results_iuphar_rf008.py tests/unit/iuphar_target_class/test_extended_reference_resolution.py tests/integration/composite/test_target_versioned_gold_bootstrap.py tests/architecture/test_gold_strict_validation_policy.py
```

Selection remains conditional on the CI tests gate being required; it is not a
receipt for execution on a future PR head or a complete T-ID matrix.

### Self-review passport: full EX-012 closeout under p.312

The owner permits self-review under p.312. This passport records the completed
claim-scoped qualification of all 158 draft ledger observations, the
reference/admission package, and the engineering criteria of issue #13525.
Production admission remains intentionally closed (EX-012 criterion 5).

#### 1. Named EX-012 acceptance criteria

1. T76: version-qualified registry checks new classes without overwriting the
   retained registry or schema hashes.
2. T63/T77: standalone has 24 classification fields and Composite has 13;
   mixed/partial shapes fail and standalone detail is not silently included.
3. T39/T42–T50/T78: partial without target is not matched; IDs/codes remain
   strings; half pairs and unaccepted reference combinations are rejected.
4. T55/T58: legacy semantic/hash fixtures stay stable and strict Gold
   validation is neither disabled nor skipped/quarantined.
5. Inactive exports and fixtures are ready; production default remains unchanged.
6. Generation is reproducible, reviewed changes are scoped, and mandatory
   checks actually run without skip/xfail.
7. Claim-scoped self-review of all 158 draft ledger observations with a
   reference/admission package and this passport.

#### 2. What was checked

Registry/model/published-contract parity, retained snapshots, field and pair
invariants, semantic reference resolution, strict-validation policy, inactive
version wiring, CI impact routing, the bounded exact-head T01–T80 matrix, and
the claim-scoped package
`configs/reference/iuphar/extended-v1/ex012-self-review/` were exercised.
Every draft ledger `record_sha256` has a named claim decision
(`accepted_claim` / `rejected_with_proof` / `not_admitted`) with evidence
refs. The draft ledger itself remains `unresolved=158` by schema. Admission
status is `SELF_REVIEWED_REFERENCE_ONLY` with `production_admission=NOT_ADMITTED`.

#### 3. Named cases, controls and results

- Contract/registry/bootstrap/strict/self-review suite:
  `tests/contract/test_iuphar_extended_contracts.py`,
  `tests/contract/test_gold_schema_snapshot_registry.py`,
  `tests/integration/config/test_contract_registry_active_surface_coverage.py`,
  `tests/integration/composite/test_target_versioned_gold_bootstrap.py`,
  `tests/architecture/test_gold_strict_validation_policy.py`,
  `tests/unit/iuphar_target_class/test_ex012_self_review_qualification.py`.
- Ledger package controls:
  `test_self_review_claims_cover_all_158_draft_records`,
  `test_self_review_admission_keeps_production_closed`,
  `test_self_review_package_bytes_are_canonical`,
  `test_removing_one_claim_is_detectable` (negative: dropping one claim leaves
  157 hashes against 158 draft rows).
- Source-bound fixtures remain: membership target 1 / family 0001; 42
  lanosterol taxon cases; CALM identity rejects; remaining family/type rows.
- Reporter `assess_self_review_qualification()` returns
  `CLAIM_SCOPED_SELF_REVIEW_COMPLETE` when the package is intact; exact-head
  matrix still requires CI JUnit identity on the closing head.

#### 4. Honest limitations

- Decisions are claim-scoped, not whole-row biological acceptance of every
  field in every supplemental CSV row.
- Draft `reviewed-inputs.json` stays `unresolved` (draft schema forbids
  accepted/rejected there).
- Production overlay and candidate acceptance stay fail-closed; policy
  `min_support=300` is not met by 158 observations and is not required for
  EX-012 inactive-default closeout.
- Most T01–T80 matrix oracles remain reviewer-authored candidates from the
  owner baseline’s grouped descriptions, not recovered original issue oracles.
- Q5RK24 type claims stay `not_admitted` (unreviewed UniProt).

#### 5. Acceptance by criterion

| Criterion | Self-review status |
| --- | --- |
| 1. T76 | Accepted: version-qualified registry/fixture/contract checks and retained historical hashes. |
| 2. T63/T77 | Accepted: 24/13 field sets, strict extras, per-field Composite rejection of standalone detail. |
| 3. T39/T42–T50/T78 | Accepted under candidate/source-bound oracles: partial, pairs, reference rejection, and bounded family-104 projections. |
| 4. T55/T58 | Accepted: legacy snapshots stable; strict Gold write path with incomplete-pair rejection before commit. |
| 5. Inactive exports and fixtures | Accepted: prepared artifacts present; production default and admission overlay unchanged/fail-closed. |
| 6. Reproducibility and mandatory checks | Accepted: generator `--check`, impact routing, exact-head evidence lane, and no skip/xfail of required nodes. |
| 7. 158 ledger + reference/admission | Accepted as claim-scoped p.312 package; production admission explicitly NOT_ADMITTED. |

Overall EX-012 closeout under p.312: **accepted** with the limitations above.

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

The manually dispatched PR Gate run `47132181309` for branch head
`d31d34fef3b141e12cb679e6d0be40f524aec02b` completed with
`pr-gate-complete=success`. Its Class lane job `144345150510` invoked the
affected pytest command on `tests/contract/test_iuphar_extended_contracts.py`,
`tests/contract/test_gold_schema_snapshot_registry.py`, and
`tests/integration/config/test_contract_registry_active_surface_coverage.py`
with `-m not serial`; that step succeeded. The output reported one skipped
Windows-only diagnostic test in a different module. The quiet log does not
provide a per-T-ID receipt or a separate result for each F086 parameter.
This was a `workflow_dispatch` for the named commit, not a PR merge-ref or a
receipt for later changes. Run:
https://github.com/SatoryKono/BioactivityDataAcquisition/actions/runs/47132181309

### Per-case PR Gate evidence

The PR Gate coordinator is configured to retain the affected and architecture
pytest JUnit files separately, including parallel and serial passes and any
architecture fallback. Artifact names include the PR head SHA, tested CI SHA
and run attempt. The affected artifact also includes the selected and
deduplicated targets, fixed-lane exclusions and artifact-selection reports.
These files distinguish actual per-case outcomes from selected test modules;
their retention is three days. A selected test, an absent XML entry or a
skipped case is not a passing execution receipt.

Locally, the same resilient runner executed 44 selected contract cases and
generated `junit_parallel.xml` with 44 named, unskipped test cases, including
all 42 enzyme parameters; the empty serial pass recorded no cases. This local
probe verifies the JUnit content but does not establish that a PR run has
uploaded the artifacts. An actual PR artifact must be inspected on its own
head before claiming the corresponding CI outcomes or a full T-ID matrix.

The later PR Gate run `47146462012` for PR #13723 head
`677c061ad9630a0945a820111ff6fc418cb7c95b` did upload both artifacts. Their
names also bind tested merge SHA `d55ce4fc57ef4c27a369c8c863cd97d8c4e8f750`
and attempt 1. Inspection of the JUnit files found 1179 passed and one skipped
in the Class lane, including all 83 F086 cases and all 42 enzyme parameters;
Architecture recorded 5548 passed and two skipped. The skipped cases were a
Windows-only diagnostic and two tests for a retired dashboard. The aggregate
`pr-gate-complete` result was success. This is evidence for that exact head,
not for subsequent commits or every individual T-ID oracle.

### Bounded exact-head execution matrix

The coordinator now selects an additional EX-012 evidence lane when selected
contract, reference, workflow or test inputs change. It checks out the exact
event head read-only, runs the named tests and contract-generation check, and
uploads the JUnit and a case-level JSON matrix bound to the head and run
attempt. The aggregate gate requires the lane to succeed when selected, and
requires it to be skipped otherwise. Missing, failed, skipped, xfailed,
unexpectedly passing or duplicated required cases do not become PASS.
The lane also checks and records the owner-authorized traceability baseline's
SHA-256 `5399328574dfe50db0aa126f937652f6325de1ce1344456868d7b4862ae10f6a`;
changing that baseline selects the lane and requires the matrix to be reviewed
before the pinned digest is updated. The digest identifies the grouped source,
not an independent individual oracle.

The first lane revision covered 16 T-IDs and four additional bounded checks.
For PR #13726 head `cd597cded9a2c77fde4f809d17230615e483c87f`, the actual
PR Gate run `47166640701` uploaded an exact-head matrix: all 16 bounded T-ID
rows and the four additional checks passed, with 64 IDs explicitly unmapped.
The uploaded JUnit SHA-256 was
`764c61d106c68f328958b7f1120e3d2d4c10e49f62dfa37802a60c4ad5a013bd`.
This reports the evidence lane only, not the final aggregate gate outcome.

The expanded matrix supplies a bounded engineering oracle and exact test cases
for each T01–T80 ID, plus the same four additional checks. Most assignments
are reviewer-authored candidates derived from grouped issue descriptions, not
recovered original individual oracles. Tests include synthetic identity,
hierarchy, replay and admission-boundary controls; the CALM and membership
checks remain limited source-backed reviews. A local run of the expanded
selection yielded **207 passed**, with eight Delta pyarrow deprecation warnings.
The JSON reporter marked all 80 bounded rows PASS and no IDs unmapped. Its
local run identity and SHA were **simulated**, so this is not an exact-head CI
receipt. As a negative control, removing the T02 testcase from that local JUnit
made the reporter return exit 1 and mark T02 `MISSING` / `NOT_PASS`.
The reporter continues to mark `full_ex012_qualification` as
`NOT_ESTABLISHED`: an engineering test PASS is neither a source-backed review
of all 158 observations nor a method-admission or production qualification.
An artifact from a later PR-head run must be inspected for its own outcome.

#### Reporter and oracle controls

The bounded reporter now rejects a missing T01–T80 entry and an empty oracle
or case list. Its previous overall result could be PASS despite missing IDs or
an empty case list. The regression control exercises both failures and an
empty oracle; it does not turn a candidate mapping into an original oracle.
The T58 candidate combines configuration defaults and waiver metadata with a
real Composite Gold 1.2 writer control: each of the four half-pair inputs is
rejected before a Delta commit, and the complete source-backed projection is
written afterward. The classifier kernel is exercised separately from the
bypassed Composite stage, so this is not an end-to-end production run or an
admission receipt. Bypassing the Gold writer's record validator caused this
control to fail.

Further controls exercise a wrong-namespace token in the actual T11 query,
reversed evidence and catalog order for T28, distinct family/type agreement
for T40, four identifiers after classification for T65, and a prior derived
family value for T73. T76 pins retained target 3.1 and 3.2 hashes to the
pre-EX-012 baseline, and T77 separately removes every required classification
column from each schema. Mutation probes demonstrated that the former T11,
T28, T73 and T76 checks missed the respective planted regressions, whereas
the updated checks detected them. These controls do not qualify all candidate
oracles or adjudicate the ledger.

The local selection produced by the bounded reporter completed **220 passed**
with eight Delta pyarrow deprecation warnings; the generated-contract check
passed and all 85 bounded/additional rows were PASS. The local reporter run
used simulated run identity and is not a CI receipt. A broader focused selection
of the changed test modules and the related architecture test completed
**365 passed**, with three Delta pyarrow deprecation warnings. The reporter
still marks full qualification as `NOT_ESTABLISHED`.

#### Component-scope controls for T16 and T18

The earlier T16/T18 candidate cases select a component from a separate complex
row, but the complex row does not share the queried identifier. A new
synthetic adversarial fixture supplies an overlapping target-scoped reference
hit whose ID is registered as a complex, so the separate component-to-complex
guard alone cannot explain the outcome. Through `project_target_fields` and
`classify_batch`, four cases check Ensembl, Entrez, HGNC name and gene name:
each single-protein control matches, while the corresponding component-only
channel does not match the complex and reports `identity_channel_scope_mismatch`.
These are synthetic channel controls, not source-backed adjudication or a
claim about every identity channel or whole-complex scenario.

The focused input/matching/reporter/architecture selection passed **211 tests**.
The local bounded selection passed **224 tests**, with eight Delta pyarrow
deprecation warnings; its simulated receipt reported T16 and T18 PASS with
five required cases each. A negative-control mutation that made all projected
channels `single_protein` failed all four new cases. Removing the Ensembl case
from the local JUnit made both T16 and T18 `NOT_PASS`. The local run identity
was simulated and the fixture is synthetic: neither constitutes a CI receipt,
adjudicates the ledger, nor establishes production admission.

### Source-bound projection written to Gold 1.2

`test_target_v120_persists_source_backed_projection` verifies the two source
file digests and individual record digests of the bounded target 1 / family
0001 fixture. A one-entry test catalog feeds its source accession to the
classifier kernel, which resolves the reviewed family and type through the
semantic validator; a different accession remains unmatched and an invented
family ID is rejected. The resulting projection is passed to the configured
Composite Gold 1.2 writer and read back from the real Delta table, including
the string codes `0001` and `1-01`. The catalog is a bounded fixture, and the
Composite classifier stage is intentionally bypassed: this test is not a
production classification run or an admission receipt.

After adding the kernel control, the focused contract, reporter, architecture
and versioned Gold selection completed **153 passed** with three existing
Delta pyarrow deprecation warnings. The bounded reporter selection completed
**224 passed** with eight warnings; its 85 bounded/additional rows were PASS.
Its head, checkout and run identity were simulated on a modified working tree,
so this is not an exact-head CI receipt. `full_ex012_qualification` remained
`NOT_ESTABLISHED`. As a negative control, replacing the fixture catalog's
source accession caused this test to fail at the expected matched-target
assertion; the unmodified test passed.

Before adding the classifier-kernel control, the following local selection
completed with **204 passed**, including three existing Delta pyarrow
deprecation warnings. The test count is not a count of resolved ledger
observations or a CI receipt for the later version of the test.

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/contract/test_iuphar_extended_contracts.py tests/contract/test_gold_schema_snapshot_registry.py tests/integration/config/test_contract_registry_active_surface_coverage.py tests/integration/composite/test_target_versioned_gold_bootstrap.py tests/architecture/test_gold_strict_validation_policy.py
```

The separate selection below completed **3 passed**, with five existing Delta
pyarrow deprecation warnings. It exercises enrich and sealed replay with
synthetic reference receipts, plus Gold 1.2 projection and Delta writing. It
does not combine the source-backed fixture with an admitted production profile
and is not a biological or statistical qualification.

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -o addopts='' -q tests/integration/composite/test_assay_snapshot_merge_replay.py::test_target_v33_enrich_replay_seals_stale_values tests/integration/composite/test_assay_snapshot_merge_replay.py::test_target_enrich_replay_with_gold_v120 tests/integration/composite/test_target_classification_post_join.py::test_v120_gold_projection_and_delta_write
```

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
