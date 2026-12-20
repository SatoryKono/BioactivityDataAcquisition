______________________________________________________________________

Version: 1.2.0
Status: active
Class: internal-published
Owner: BioETL Team
Reviewers:
- BioETL Team
  Priority: P1
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-20'

______________________________________________________________________

# Stream C target-class audit protocols

## Trigger

- Use this protocol set when a Stream C audit of the IUPHAR target-classification
  program is requested, when a disputed class or parent assignment must be
  reproduced against the pinned Gold Delta snapshot, or when a coverage
  residual has to be classified by cause before a method is accepted.
- Use the protocol that matches the audited issue: `TC-RF-207A` for #14681,
  `TC-RF-221` for #14669, and the issue-specific sections added by the later
  Stream C stages.
- Do not run a protocol against a snapshot other than the pinned one without a
  new protocol version and a new cohort digest.

## Impact

- Every protocol is read-only against the Delta tables and against the official
  IUPHAR fields. No protocol writes to `gold.chembl.target` or
  `silver.chembl.target`.
- A review status of `HOLD` or `REJECT` is a review outcome and never a write.
- Writing to the active tables stays an owner decision under ADR-067 and the
  independent control of #14657. A correction requires the approved reviewed
  correction path with owner, scientific reviewer, independent reviewer and
  write admission.
- An unsupported classification is refused. An uncertain classification is
  preferred over a biologically unreliable one.

## Preconditions

- Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
- Required access: repository checkout, local shell, the pinned snapshot and the
  tracked Stream C evidence registry.
- Pinned Gold snapshot: Delta `1ae0e175-045e-418f-b537-e6623be4aabb`, version 13.
- Pinned Silver snapshot: Delta `74b18345-f598-419c-8141-e64b8d434076`, version 24.
- Tracked evidence under `reports/evidence/target-gold-v13/` and the approval
  registry `review-key-979.csv` for the coverage residual.
- An explicit approval file for the residual scope; the generator refuses to
  write a registry without it.

## Procedure

### Shared tooling

| Surface | Purpose |
| --- | --- |
| `bioetl.infrastructure.audit.stream_c_class_audit` | Pure cohort and coverage primitives shared by #14681, #14682, #14684 and #14669 |
| `scripts.engineering.qa.report_target_class_stream_c_audit` | Registry generator; scopes `c1`, `c2`, `c3`, `coverage` |
| `reports/evidence/target-gold-v13/rf006*` | Versioned Stream C registries |
| `tests/unit/infrastructure/audit/test_stream_c_class_audit.py` | Reproduced balances and the decision controls |

Regenerate a registry from the repository root:

```bash
python -m scripts.engineering.qa report-target-class-stream-c-audit --scope c1 \
  --evidence-dir reports/evidence/target-gold-v13 \
  --gold-root <path holding gold/chembl/target and silver/chembl/target>
```

The `c2` and `c3` scopes use tracked evidence. For `coverage`, supply
`--approvals <path-to-review-key-979.csv>`. The published registry records the
input SHA-256. Supply `--gold-root` to reproduce the role-only sensitivity
analysis. The `c1` scope requires the pinned Gold v13 snapshot to establish
conflict membership.

Use `--out-dir <fresh-directory>` for a local replay. The generator validates
all requested scopes before writing. A blocked scope returns a nonzero exit
code and leaves existing reports unchanged. CSV and JSON use UTF-8 and LF.

### TC-RF-207A - #14681 disputed filled assignments and parent switches

#### Inputs

| Input | Identity |
| --- | --- |
| Gold snapshot | Delta `1ae0e175-045e-418f-b537-e6623be4aabb`, version 13 |
| Silver snapshot | Delta `74b18345-f598-419c-8141-e64b8d434076`, version 24 |
| Residual ledger | `reports/evidence/target-gold-v13/rf005c-remaining.csv` |
| Operational projection | `reports/evidence/target-gold-v13/rf005a-operational.csv` |
| Cohort digest | `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf` |

#### Reproduced balances

| Quantity | Expected | Reproduced |
| --- | --- | --- |
| Gold targets | 9 142 | 9 142 |
| Filled parents | 9 099 | 9 099 |
| Concrete subclasses | 5 525 | 5 525 |
| Residual gaps | 3 617 | 3 617 |
| Parent switches | 31 | 31 |
| Gold conflicts | 247 | 247 |
| Filled conflicts | 149 | 149 |
| Residual conflicts | 98 | 98 |

The parent switches reproduce the four declared groups: 15 `Receptor -> Ion
Channel`, 8 `Enzyme -> Other Protein Target`, 5 `Receptor -> Other Protein
Target` and 3 `Ion Channel -> Other Protein Target`.

The conflict filter is the single union of `conflicting_activity_name`,
`direct_class_conflict` and `direct_local_conflict`, counted once per target.
The 149 filled conflicts carry the declared parent split of 142 `Receptor`,
5 `Transporter` and 2 `Ion Channel`, and their sorted identifiers hash to
`0d198d974226ef901412635c0da1e4ee07751603d93ddd490b1c26c379e07d5a`. The 98
residual conflicts equal, by identifier, the `gold_conflict=1` rows of the
residual ledger. The filled conflicts and the 31 parent switches do not
intersect.

#### Decision controls

The isolated-profile controls for #14681 exercise the correction gate of
ADR-067 rather than the classifier, because the classifier projection is
pinned by RF-008 and must not change inside an audit.

| Control | Result |
| --- | --- |
| Component identifier substitution | Refused |
| Accession substitution | Refused |
| Taxon substitution | Refused |
| Profile digest substitution | Refused |
| Processed component form substitution | Refused |
| Stale previous state without supersession | Refused |
| Repeated decision | Refused |
| Official IUPHAR field mutation | Refused |
| L2D correction of an assigned parent | Refused |

The form control required a strengthening of the correction binding. The
decision identity key now carries the processed component form and the form
recorded in the sealed prior state; a correction that states another form is
refused with `FORM_SUBSTITUTION_REFUSED`, and a correction that omits either
form is refused with `INCOMPLETE_IDENTITY_KEY`. `FILL_MISSING` stays available
for a target without a processed form.

#### Residual and hand-off

The filled conflicts carry a concrete subclass today, so no correction is
proposed for them on the evidence available in the repository. Each target
keeps its previous assignment until an independent conclusion exists.

| Hand-off | Recipient | Content |
| --- | --- | --- |
| 31 parent switches | #14652 | Full identity key, prior and proposed parent |
| 149 filled conflicts | #14651 | Prior class, full prior subclass set, conflict codes |
| 98 residual conflicts | #14669 | Residual ledger rows with `gold_conflict=1` |
| `CHEMBL5291576` | #14682 | Parent decision is required before the subclass review |
| 12 shared recipients | #14684 | Parent verdict before the orthology transfer |

The registry `reports/evidence/target-gold-v13/rf006a-class-conflict-registry.csv`
holds one row per conflict with the effective class, the full subclass set,
the conflict codes, the component identity, the taxon and the processed form.
The registry does not contain a proposed class: the conflict is recorded, not
decided.

#### Known limitation

The sealed classifier projection binds the target, the component identifier,
the taxon and the accession, but it does not bind the processed component form.
A form substitution therefore passes the candidate projection check. The
correction gate now refuses such a substitution, and the remaining binding
belongs to the strict-identity owner of TC-RF-204 (#14617). Changing the
projection would invalidate the pinned RF-008 qualification, so Stream C does
not change it inside this audit.

### TC-RF-221 - #14669 concrete subclass coverage and the residual ledger

#### Measured state

| Quantity | Value |
| --- | --- |
| Targets | 9 142 |
| Concrete subclasses | 5 525 |
| Coverage | 60.44 % |
| Targets without a concrete subclass | 3 617 |
| Threshold | 8 228 |
| Shortfall | 2 703 |
| Concrete count excluding role-only labels | 5 516 |

The role sensitivity follows the audit control of 2026-12-18. Nine targets
carry a single role label (`Regulatory enzyme subunit`, `Enzyme inhibitor`,
`Enzyme cofactor` or `Enzyme-associated protein`) and no concrete subclass.
Excluding those nine targets reduces the baseline count from 5 525 to 5 516.

#### Residual ledger

The ledger `reports/evidence/target-gold-v13/rf006d-coverage-residual.csv`
holds one row per residual target with exactly one primary cause.

| Primary cause | Targets |
| --- | --- |
| EVIDENCE_HOLD | 1 782 |
| PROPOSAL_PENDING | 584 |
| NO_VALIDATED_MAPPING | 535 |
| SINGLE_BASIS_FAMILY_ONLY | 265 |
| SINGLE_BASIS_FUNCTION_ONLY | 195 |
| SINGLE_BASIS_MEMBERSHIP_ONLY | 108 |
| GOLD_CONFLICT | 98 |
| MISSING_PARENT | 38 |
| NAME_EXCLUDED | 7 |
| OWNER_PARENT_CONFLICT | 5 |

By parent the residual is 2 648 `Other Protein Target`, 429 `Enzyme`, 355
`Receptor`, 93 `Ion Channel`, 49 `Transporter` and 43 without a parent.

#### Methods and their contribution

A method contributes only the targets that no earlier method already counts.

| Method | Candidates | Unique contribution | Protocol | Status |
| --- | --- | --- | --- | --- |
| Approval registry | 979 | 979 | #14615, #14617, #14626 | Qualification pending |
| Residual proposals | 594 | 0 (subset of the approval registry) | #14652, #14653 | Qualification pending |
| Other Protein Target research | 568 (536 inside the #14682 scope) | 568 | #14682 | Research only |
| Orthology research | 150 | 150 | #14684 | Research only |
| **Union** | | **1 640** | | |

Adding the union to the measured base gives a ceiling of 7 165 targets, or
78.37 %. The threshold of 8 228 stays 1 063 targets away.

The 43 targets without a parent are excluded from the union on purpose: a
confirmed parent alone does not produce a concrete subclass, so it cannot
change the coverage numerator.

#### Why the threshold is not reachable with the identified methods

- The union of every identified method is 1 640 targets. The arithmetic ceiling
  is 7 165 of 9 142, which is below the 8 228 threshold.
- Reaching the threshold needs 1 063 further independently reviewed subclass
  determinations. The majority must come from inside `Other Protein Target`,
  which holds 2 648 residual targets.
- The 979 approvals introduce 37 subclass labels outside the 23-label concrete
  vocabulary measured in Gold v13. Their admission depends on the vocabulary
  owner #14659 and on #14661, not on this audit.
- The scenario of 6 504 targets, which follows from connecting the whole
  approval set, is a scenario and not a measurement. The measured value stays
  5 525 until the qualification gates pass.

#### Status

| Status | Verdict |
| --- | --- |
| SUCCESS | Not reached. `10 x N_CONCRETE >= 9 x 9142` is false for every measured and every scenario value available. |
| SATURATED | Reached for the four identified methods. Each direction is inventoried, counted once and independently rechecked. |
| BLOCKED | The remaining 1 063 targets have no reviewed determination in the repository. A new review campaign with an independent reviewer and an admitted vocabulary is required. |

`SATURATED` and `BLOCKED` are not success. The measured coverage remains
5 525 of 9 142 targets and no target was written to the active tables.

#### Exclusions applied to the concrete count

The concrete count excludes empty subclass lists, the common label
`Other protein targets`, every `Unresolved` prefix, family
names used as a subclass, artificial fillers and any repeated target. Each
target is counted once. The role-only sensitivity is reported separately. The six L2C research targets are not counted twice.

## Verification

- Rerun the scope command from the repository root and compare the reproduced
  balances with the tables in the protocol section. A difference stops the
  audit and blocks the hand-off.
- Confirm the cohort digest and the sorted-identifier hash of every cohort
  before the registry is accepted as evidence.
- Run `python -m pytest -q tests/unit/infrastructure/audit/test_stream_c_class_audit.py`
  and the correction contract tests that cover the decision controls.
- Run `python -m scripts.docs check-links` and
  `python -m scripts.docs generate-cleanup-inventory --check` after any
  documentation change.
- After a change under `src/bioetl/`, refresh the module coverage inventory
  with `python -m scripts.engineering.qa report-module-coverage --allow-missing-coverage-xml`.
- Verify the head SHA of every draft PR and read the CI result on that SHA
  before any merge.

## Rollback/Recovery

- No protocol writes to a data table, so there is no data rollback. The
  recoverable state is the generated registry and this document.
- A registry that does not reproduce its expected balances is discarded and
  regenerated from the pinned snapshot; a partially written registry is
  removed rather than patched.
- A correction that was applied outside the approved path is reverted through
  the reviewed correction mechanism with an explicit `supersedes` reference;
  it is never repaired by a direct table edit.
- If the pinned snapshot is no longer available, the protocol reports `BLOCKED`
  and no registry is written. A missing snapshot never becomes a partial
  result.

## Post-incident

- Record the executed scope, the snapshot identifiers, the cohort digests and
  the reproduced balances in the issue hand-off comment.
- Report every refusal, `HOLD` and `REJECT` with its evidence reference so the
  next reviewer can reproduce the decision without re-deriving it.
- When a defect is found in the decision gate, add the control to the decision
  control table of the protocol and to the unit tests before closing the
  issue.
- When a protocol result contradicts a pinned qualification, escalate to the
  owner of the qualification instead of relaxing the check.

## Compliance

- This runbook MUST be executed within the priority and runtime profile
  declared in the header.
- The classifier projection stays pinned by RF-008. Stream C changes the
  decision gate and the evidence registries, never the sealed projection.
- The official IUPHAR fields are immutable. A parent change requires the
  approved reviewed correction path of ADR-067 with owner, scientific
  reviewer, independent reviewer and write admission.
- Technical-debt budgets may only decrease. Stream C never raises a budget.
- An unsupported classification, an unapproved new class and an unreviewed
  correction are refused.
- Machine-local coordinator material is read but never committed. Only the
  source identifiers, the Gold v13 state and the Stream C verdict are tracked.
