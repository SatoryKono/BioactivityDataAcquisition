______________________________________________________________________

Version: 1.1.0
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

The `c2`, `c3` and `coverage` scopes read only tracked evidence and therefore
reproduce in CI without a machine-local snapshot. The `c1` scope needs the
pinned Gold v13 snapshot because the residual ledger alone cannot express the
conflict membership; without it the generator reports `BLOCKED` instead of
writing a partial registry.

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

### TC-RF-207C - #14684 cross-species donor, pair and recipient cohorts

#### Scope

The audit covers the RF-003b cross-species cohort of issue #14684: 380 pairs
link 251 donors to 150 recipients. A donor may serve several explanations of
one or several recipients, so the donor, the pair and the recipient are
verified separately and the coverage contribution is counted only on the
recipient. The audit does not repeat the 86 agreements of #14620 or the 25
decisions of #14622, and it writes nothing.

#### Inputs

| Input | Identity |
| --- | --- |
| Pair ledger | `reports/evidence/target-gold-v13/rf003b-pairs.csv`, 380 rows |
| Review ledger | `reports/evidence/target-gold-v13/rf003b-review.csv`, 420 rows, 150 recipients |
| Residual ledger | `reports/evidence/target-gold-v13/rf005c-remaining.csv`, 3617 rows |
| Operational projection | `reports/evidence/target-gold-v13/rf005a-operational.csv`, 723 rows |
| GtoPdb family table | `configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv` |
| Enzyme evidence | `configs/reference/iuphar/v37-subclasses-offline/enzymes.csv` |
| Local transporter decisions | `configs/reference/iuphar/rf107-transporter-ion-channel-decisions.csv` |
| Base registry | `reports/evidence/target-gold-v13/rf006c-orthology-registry.csv` and `.json`, scope `c3` |

#### Reproduced balances

| Quantity | Expected | Reproduced |
| --- | --- | --- |
| Unique `(target_id, matched_id)` pairs | 380 | 380 |
| Unique donors | 251 | 251 |
| Unique recipients | 150 | 150 |
| `donor_l1_source` | 250 `iuphar_normalized` + 1 `ec_rule` | same |
| `donor_l2_status` over the 250 normalized donors | 241 `official` + 9 `local` | same |
| `donor_l2_status` over all 251 donors | 241 + 9 + 1 | same |
| Recipient outcome | 133 HOLD + 15 PROPOSAL_PENDING + 2 HYPOTHESIS_REJECTED | same |
| Source `transfer=YES` | 0 | 0 |
| Transfer confirmed by this audit | 0 | 0 |
| Recipients gaining a new concrete subclass | 0 | 0 |

The pair key `(target_id, matched_id)` is unique in all 380 rows, and all
380 pairs are cross-species: the donor taxon differs from the recipient taxon
in every row. Every donor keeps one identity across its pairs:
`matched_accession`, `donor_taxon`, `donor_kb_taxon`, `donor_entry_version`,
`donor_families`, `donor_evidence_sha256`, `donor_iuphar_id`,
`donor_l1_source` and `donor_l2_status` show no drift for any of the 251
donors.

#### Three linked ledgers

| Ledger | Rows | Home |
| --- | --- | --- |
| Donors | 251 | `rf006c-orthology-registry.json`, `ledgers.donors` |
| Pairs | 380 | `rf006c-orthology-registry.csv`, one row per pair |
| Recipients | 150 | `rf006c-orthology-registry.json`, `ledgers.recipients` |

The pair row carries the donor identity, the recipient identity, the orthology
type, the taxonomic agreement, the function conservation, the chain and form
agreement, the subclass provenance, the paralogue presence, the independent
scientific sources, the alternative matches and the individual verdict. The
recipient row carries the outcome, the decision, the donor count, the donor
class set, the arbitration flag, the shared-with-#14681 flag, the proposed
subclass and the coverage delta.

#### Pair verdicts

| Verdict | Pairs |
| --- | --- |
| `HOLD_ORTHOLOGY_NOT_UNIQUE` | 310 |
| `HOLD_FUNCTION_UNCONFIRMED` | 47 |
| `HOLD_LOCAL_SUBCLASS_UNRESOLVED` | 8 |
| `HOLD_PARALOGUE_AMBIGUITY` | 4 |
| `HOLD_DONOR_IDENTITY_UNRESOLVED` | 3 |
| `HOLD_DONOR_CLASS_CONFLICT` | 1 |
| `ELIGIBLE_FOR_ORTHOLOGY_REVIEW` | 7 |

The seven pairs that pass every orthology gate belong to `CHEMBL3122`,
`CHEMBL3288`, `CHEMBL3817718`, `CHEMBL4169`, `CHEMBL4295638`,
`CHEMBL4745` and `CHEMBL5132`. None of them is a transfer: the transfer
stays prohibited because the recipient decision is not a confirmed transfer.
`CHEMBL3122` and `CHEMBL4169` already hold a local proposal from their own
review, so the orthology confirms a pending proposal and adds no subclass.
The other five recipients keep their HOLD status.

The recipient verdicts are 120 `HOLD`, 12 `HOLD_PARENT_VERDICT_REQUIRED`,
15 `LOCAL_PROPOSAL_PENDING`, 2 `TRANSFER_REJECTED` and 1
`HOLD_ARBITRATION_REQUIRED`. The 15 proposals keep their status: eleven
`G protein-coupled receptors`, three `SLC` and one
`Voltage-gated ion channels`. No recipient receives a new concrete subclass
from this audit, so the coverage delta is 0.

#### Nine local-subclass donors and their five recipients

The nine donors with an official parent and a local subclass are
`CHEMBL1075303`, `CHEMBL1615382`, `CHEMBL2052034`, `CHEMBL2073691`,
`CHEMBL2073714`, `CHEMBL2337`, `CHEMBL3308921`, `CHEMBL4556` and
`CHEMBL4605`. Their nine pairs sit on five recipients.

| Recipient | Donor | Taxon | Official label after the local evidence is removed | Local subclass |
| --- | --- | --- | --- | --- |
| `CHEMBL1293301` | `CHEMBL1615382` | 9606 | Histone acetyltransferases > Chromatin modifying enzyme > Enzyme | Transferase |
| `CHEMBL3509595` | `CHEMBL2073691` | 10116 | SLC15 family of peptide transporter > SLC superfamily of solute carrier > Transporter | SLC |
| `CHEMBL3509595` | `CHEMBL2073714` | 10090 | as above | SLC |
| `CHEMBL3509595` | `CHEMBL4605` | 9606 | as above | SLC |
| `CHEMBL3638333` | `CHEMBL1075303` | 10090 | Glycine transporter subfamily > SLC6 neurotransmitter transporter family > SLC superfamily of solute carrier > Transporter | SLC |
| `CHEMBL3638333` | `CHEMBL2337` | 9606 | as above | SLC |
| `CHEMBL3638333` | `CHEMBL4556` | 10116 | as above | SLC |
| `CHEMBL5291533` | `CHEMBL3308921` | 9606 | SLC16 family of monocarboxylate transporter > SLC superfamily of solute carrier > Transporter | SLC |
| `CHEMBL5465311` | `CHEMBL2052034` | 9606 | Class II transporter > SLC2 family of hexose and sugar alcohol transporter > SLC superfamily of solute carrier > Transporter | SLC |

`CHEMBL1615382` is the one case that differs: its official label is the
enzyme group, its local subclass is `Transferase`, and its rule is the EC
category 2 rule `enzyme-ec-subclasses-1.2.0` of the local catalog
`local-rules-2026.11.23`. The other eight carry the local transporter label
`SLC` of the rule `rf107_slc`. The applicability scope of both rules is
the exact component: the donor accession, the donor taxon and the donor entry
version of the row, with the GtoPdb family id as the family anchor. None of
the nine donors is an addressable row of the tracked decision tables: the
`SLC` donors are absent from
`configs/reference/iuphar/rf107-transporter-ion-channel-decisions.csv` and
`CHEMBL1615382` is absent from
`configs/reference/iuphar/v37-subclasses-offline/enzymes.csv`, so their local
labels are recorded as `DONOR_ROW_ABSENT`.

After the local evidence is removed, the common official label of the eight
donors is the GtoPdb `Transporters` group and the official label of
`CHEMBL1615382` is the `Enzymes` group. A parent group is not a concrete
subclass: the official label resolves neither an `SLC` nor a `Transferase`
transfer, and the registry records
`donor_official_resolves_local_subclass=NO` for all ten local donors. The
three SLC recipients that hold a proposal (`CHEMBL3509595`,
`CHEMBL5291533`, `CHEMBL5465311`) hold it from their own `rf107_slc`
rows, not from the donors. `CHEMBL3638333` has no such row and keeps
`CASE_HOLD`, and `CHEMBL1293301` is not an SLC target at all: its donor
projects the receptor coactivator as an enzyme, the pair carries
`PARENT_MISMATCH` and the pair verdict is
`HOLD_DONOR_CLASS_CONFLICT`.

#### CHEMBL5303564 - the single ec_rule donor

The donor is ChEMBL target `CHEMBL5303564`, accession `A0A287BRW8`, taxon
9823 (pig), component 20475, entry version 47, donor evidence
`b049ebd840f2dc580bdde37a7c498bdf3e7b9e88df7ce17e224136ce9cccc5a2`. The
enzyme evidence table records label `Ligase`, component EC `6.2.1.45`,
reaction EC `6.2.1.45`, active EC `6.2.1.45`, no linked EC, no experimental
EC, no PMID, `reviewed=0`, caution `inspect_role`, independent screen
`UNREVIEWED` and disposition `identity_or_record_hold`. The pair ledger
records `donor_l1_source=ec_rule`, `donor_l2_status=local`,
`matched_status=requires_review`, an empty `donor_iuphar_id`, empty
`donor_families` and the function text of the gonadotropin-releasing
hormone receptor.

The contradiction is therefore unresolved inside the repository. The record
claims a ubiquitin-conjugating enzyme through EC 6.2.1.45 while its stored
product text is the GnRH receptor description; the record carries no
provider anchor, no family, no linked or experimental EC and no PubMed
reference, and its own disposition is an identity and record hold. Nothing in
the tracked evidence ties the pig sequence to the receptor product, so the
identity, the form and the function do not match.

The verdict is HOLD with the reason `identity_or_record_hold`. The transfer
prohibition stays on the three recipients `CHEMBL3988612`,
`CHEMBL5303550` and `CHEMBL5647`; all three pairs carry
`HOLD_DONOR_IDENTITY_UNRESOLVED`, `class_agreement=MISMATCH` and
`transfer_decision=PROHIBITED`. The recorded recipient status is unchanged:
`CHEMBL3988612` is HOLD with `IDENTITY_HOLD`, `CHEMBL5303550` and
`CHEMBL5647` are HYPOTHESIS_REJECTED with `REJECT_OWNER_TRANSFER`. The
reopen condition stays the one recorded in the review ledger: restore the
taxon link and the current record, map the original component to the current
full form of the same taxon and verify its signalling.

#### Twelve recipients waiting for the #14681 parent verdict

The following HOLD recipients also carry `class_delta=RF006_CHANGE` in
`rf005a-operational.csv` and therefore wait for the parent verdict of
#14681 before any orthology decision: `CHEMBL2150833`, `CHEMBL2365`,
`CHEMBL3097`, `CHEMBL3288`, `CHEMBL3666`, `CHEMBL3916`,
`CHEMBL4020`, `CHEMBL4745`, `CHEMBL5169123`, `CHEMBL5317`,
`CHEMBL5569` and `CHEMBL5934`. All twelve change from `Receptor` to
`Ion Channel` in the operational projection, and all twelve keep the HOLD
status in this audit.

#### Arbitration

Three recipients have donors of different classes and are flagged for
independent arbitration: `CHEMBL3988612`, `CHEMBL5303550` and
`CHEMBL5647`. Their donor set is `CHEMBL1855`, `CHEMBL3066`,
`CHEMBL3232679` (Receptor, G protein-coupled receptors) and `CHEMBL5303564`
(Enzyme, Ligase). The recipient is therefore never classified by a single
donor. The only pair-level class mismatch outside this trio is
`CHEMBL1293301` with its single donor `CHEMBL1615382`; it carries
`PARENT_MISMATCH` and is a class conflict rather than a donor dispute.

#### Decision controls

| Control | Result |
| --- | --- |
| Permutation of the pair rows | No verdict changes |
| Repetition of a donor | No verdict changes |
| Conflicting paralogue (`ortholog_many2many`) | Transfer prohibited |
| Broken identity (`matched_status=requires_review`) | Transfer prohibited |
| Family divergence between donor and recipient | Transfer prohibited |
| Confirmed family or role alone | No coverage increase |
| Match on the name `Uncharacterized protein` only | Excluded from the transferable set |
| Transfer with an unresolved conflict | None |

The last control holds by construction: the module fails closed when any pair
would be transferred or when any recipient would gain a subclass.

#### Regeneration

The extension rebuilds the shared base registry through the shared generator
in a temporary directory and writes the extended artifacts:

```bash
python -m scripts.engineering.qa.report_target_class_orthology \
  --evidence-dir reports/evidence/target-gold-v13
```

The shared scope `c3` writes the same artifact names with the base columns
only. Run it before the extension, never after it, otherwise the extension is
overwritten by the base.

#### Known limitations

The official label of `CHEMBL5849` and `CHEMBL5850` cannot be resolved
from the pinned family table, because their family id 1113 is absent from it;
their subclass is official, so the transfer analysis does not depend on the
missing chain. The `ec_rule` donor has no provider anchor at all, so its
official label is empty by construction. The function evidence is thin: 90 of
the 380 pairs carry no PMID on either side and 244 carry a PMID only on the
donor side. The audit is offline: no live UniProt, PubMed or GtoPdb record was
re-read, and the identity of `CHEMBL5303564` stays unresolved until an
independent owner check restores the taxon link and the current record.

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

