# IUPHAR extended-v1 — draft observations

This is a compact review queue, not a biological reference, qualification,
admission, or authorization to activate a snapshot. Source hashes
establish byte identity, not correctness. The owner approved the admission
policy on 2026-12-02:
https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13518#issuecomment-7345174774
This approval does not itself adjudicate individual biological relations or
record a qualification result.
All source records, including those absent from the ledger, are unreviewed; no
identity, membership, family edge, type, coverage, or rejection is approved or
inferred. A ledger observation is unresolved, not an accepted fact.

## Format and compatibility

`reviewed-inputs.json` is a **new draft observations format**, not the current
experimental v2 reviewed-input schema: its root contains `artifact`
(`bioetl_iuphar_draft_observations`), `schema_version` (1), `status` (`DRAFT`),
`source_sha256`, `blanket_policy`, and `ledger`. Every ledger entry contains
`decision` (`unresolved`), sorted `rules`, `source`, one-based `source_row`,
`source_sha256`, and `record_sha256`. No source row content is copied. The
record hash covers the exact CSV record bytes including the original line
ending. Source record numbers count data records, not necessarily physical
lines. Entries are sorted target source then family source and by record number;
overlapping rules share a single entry. Hashes pin the two files in
`configs/reference/iuphar/2026.3.1/sources/reviewed/`.

This intentionally fails closed against `parse_extended_reviewed_inputs`.
The candidate builder instead verifies this format explicitly with a draft or
approved policy and exposes no accepted facts or coverage. Policy approval does
not change the observations. Do not strip the status or relabel the artifact to
bypass that distinction. An offline candidate does not authorize live
enrichment.

## Selection rules

The executable check below is the normative deterministic extraction recipe.
It uses `parse_supplemental_csv`, exact case-sensitive field comparisons and
original CSV record order, without identifier normalization or deduplication
of distinct source records. A record may satisfy several rules:

* `calm_2351`: target_id `2351` and HGNC_NAME CALM1, CALM2 or CALM3.
* `kinases_homonym`: family_name exactly `Kinases`.
* `hyphenated_family_id`: family_id contains `-`; this detects the supplied
  synthetic-looking keys but does not decide their origin or equivalence.
* `3_02_type_example`: first record in each source for each distinct nonempty
  `type` with `type_index` `3-02`. These are examples, not all 3-02 records.
* `target_family_type_mismatch`: both sides of every exact, nonempty family_id
  join where both `type` fields are nonempty and unequal; comparison is
  string-exact. Multiple matching rows remain separate observations.
* `species_component_gap_example`: first target record if no `species` column
  exists and its `subunit_id` is empty. This is an example of a source gap, not
  a claim that organisms or components do not exist.

For these pinned sources there are 158 distinct ledger entries: 18 CALM,
2 Kinases, 7 hyphenated family ID, 4 type-index examples, 127 mismatch-side
records and one gap example (rule counts overlap). The 127 mismatch-side
records comprise 126 target records and one family record. Other records,
including all unselected 3-02 rows, remain unreviewed under the blanket policy.

Examples of source observations: `Kinases` appears under family IDs 0698 and
1054; `3-02` occurs with both Enzyme.Transferase and Enzyme.Hydrolase; target
record 1120 / target 2435 has family 0104 and Enzyme.Transferase, whereas
the exact family record reports Enzyme.Isomerase. None is an adjudication.
Neither CSV has a species column and every target `subunit_id` is empty;
neither implies that species or components are absent. CALM/2351 rows do not
establish biological identity. Scoped evidence and adjudication, including
the owner's authorized self-review, remain necessary.

## Admission policy

`admission-policy.json` retains schema v1 and records `status: APPROVED` with
the owner's approval reference in `reviewer`. The method and scope strings
retain their original draft labels; recording the approval does not define new
method semantics or assert a qualification result. The policy specifies maximum
error 0.01, a one-sided 95% Clopper–Pearson upper bound, minimum support 300,
and resource limits 100 records / 5 candidates.
Support must mean independently adjudicated examples within the defined scope;
300 zero-error examples give an upper bound approximately 0.00994. Qualification
still needs defined sampling, outcome, independence, multiplicity and method
scopes, as well as actual independently adjudicated results. Resource limits
do not prove accuracy or complete coverage.

## Deterministic verification

From the repository root, the following rebuilds the entire selection and
compares each entry, ordering, per-record hash, and source hash. It also checks
that the reviewed-input parser rejects the draft observations format and that
the policy validator preserves its recorded approval and reference.

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python - <<'PY'
import json
from collections import defaultdict
from pathlib import Path
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import parse_supplemental_csv
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import parse_extended_reviewed_inputs
from bioetl.infrastructure.adapters.iuphar.admission_policy import validate_admission_policy
p = Path('configs/reference/iuphar/extended-v1')
s = Path('configs/reference/iuphar/2026.3.1/sources/reviewed')
tn, fn = '_IUPHAR_target.csv', '_IUPHAR_family.csv'
raw = {n: (s / n).read_bytes() for n in (tn, fn)}
src = {n: parse_supplemental_csv(raw[n], n) for n in (tn, fn)}
t, f = src[tn].records, src[fn].records
selected = defaultdict(set)
def add(n, r, rule): selected[n, r.record_number].add(rule)
for r in t:
    if r.fields['target_id'] == '2351' and r.fields['HGNC_NAME'] in {'CALM1', 'CALM2', 'CALM3'}:
        add(tn, r, 'calm_2351')
for r in f:
    if r.fields['family_name'] == 'Kinases': add(fn, r, 'kinases_homonym')
    if '-' in r.fields['family_id']: add(fn, r, 'hyphenated_family_id')
for n, records in ((tn, t), (fn, f)):
    seen = set()
    for r in records:
        typ = r.fields['type']
        if r.fields['type_index'] == '3-02' and typ and typ not in seen:
            seen.add(typ)
            add(n, r, '3_02_type_example')
by_family = defaultdict(list)
for r in f: by_family[r.fields['family_id']].append(r)
for r in t:
    v = r.fields
    for fr in by_family[v['family_id']]:
        fv = fr.fields
        if v['family_id'] and v['type'] and fv['type'] and v['type'] != fv['type']:
            add(tn, r, 'target_family_type_mismatch')
            add(fn, fr, 'target_family_type_mismatch')
if t and 'species' not in t[0].fields and not t[0].fields['subunit_id']:
    add(tn, t[0], 'species_component_gap_example')
records = {n: {r.record_number: r for r in src[n].records} for n in (tn, fn)}
expected = []
for (n, i), rules in sorted(selected.items(), key=lambda x: ((tn, fn).index(x[0][0]), x[0][1])):
    expected.append({'decision': 'unresolved', 'rules': sorted(rules), 'source': n,
                     'source_row': i, 'source_sha256': src[n].sha256,
                     'record_sha256': records[n][i].sha256})
d = json.loads((p / 'reviewed-inputs.json').read_bytes())
assert set(d) == {'artifact', 'schema_version', 'status', 'source_sha256', 'blanket_policy', 'ledger'}
assert (d['artifact'], d['schema_version'], d['status']) == ('bioetl_iuphar_draft_observations', 1, 'DRAFT')
assert d['source_sha256'] == {n: src[n].sha256 for n in (tn, fn)}
assert d['blanket_policy'] == {'status': 'unreviewed', 'scope': 'all source records, including records not in ledger', 'effect': 'No identity, membership, family edge, type, coverage or rejection is approved or inferred.'}
assert d['ledger'] == expected
assert len(expected) == 158
policy = json.loads((p / 'admission-policy.json').read_bytes())
assert policy['status'] == 'APPROVED'
assert policy['reviewer'] == 'https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13518#issuecomment-7345174774'
try:
    parse_extended_reviewed_inputs((p / 'reviewed-inputs.json').read_bytes(), sources=raw)
except ValueError as e:
    print('reviewed-inputs expected rejection:', e)
else:
    raise AssertionError('reviewed-inputs validator changed; reassess DRAFT safety')
parsed_policy = validate_admission_policy(policy)
assert parsed_policy.status == 'APPROVED' and parsed_policy.reviewer == policy['reviewer']
print('Verified source-bound unresolved entries:', len(expected))
PY
```

This check does not validate biological correctness, authorize policy, or run
qualification. If the parsers change, reassess compatibility rather than merely
removing the expected-rejection checks.
