Version: 1.0.0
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

## Purpose

This runbook records the reproducible protocols of the Stream C audits of the
IUPHAR target-classification program. Each section states the pinned inputs,
the executed method, the reproduced balances and the remaining refusals.

Every protocol is read-only with respect to the Delta tables and the official
IUPHAR fields. A review status of `HOLD` or `REJECT` is a review outcome and
never a write. Writing to the active tables stays an owner decision under
ADR-067 and #14657.

## Shared tooling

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

## TC-RF-207A - #14681 disputed filled assignments and parent switches

### Inputs

| Input | Identity |
| --- | --- |
| Gold snapshot | Delta `1ae0e175-045e-418f-b537-e6623be4aabb`, version 13 |
| Silver snapshot | Delta `74b18345-f598-419c-8141-e64b8d434076`, version 24 |
| Residual ledger | `reports/evidence/target-gold-v13/rf005c-remaining.csv` |
| Operational projection | `reports/evidence/target-gold-v13/rf005a-operational.csv` |
| Cohort digest | `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf` |

### Reproduced balances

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

### Decision controls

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

### Residual and hand-off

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

### Known limitation

The sealed classifier projection binds the target, the component identifier,
the taxon and the accession, but it does not bind the processed component form.
A form substitution therefore passes the candidate projection check. The
correction gate now refuses such a substitution, and the remaining binding
belongs to the strict-identity owner of TC-RF-204 (#14617). Changing the
projection would invalidate the pinned RF-008 qualification, so Stream C does
not change it inside this audit.