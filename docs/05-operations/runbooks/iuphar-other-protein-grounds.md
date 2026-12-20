______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-20'

______________________________________________________________________

# RF-006b. Other Protein Target single-basis HOLD inventory (#14682)

## Trigger

Use this runbook to reproduce the isolated inventory of 536 Gold v13
Other Protein Target rows that still have only one evidence basis.

## Impact

The slice records HOLD outcomes only. It does not change the working
profile, Gold, Silver, or the L2D package. Accepted gain is 0.

## Preconditions

- Checkout includes `reports/evidence/target-gold-v13/` and
  `configs/reference/iuphar/v37-subclasses-offline/other-proteins.csv`.
- Appendix A (#14650) is absent from the repository; that dependent check
  stays `BLOCKED`.

## Procedure

1. In `rf005c-remaining.csv` keep `parent=Other Protein Target` and
   `outcome=HOLD`.
2. Join 233 `FAMILY_ONLY` to `rf002d-review.csv` (`decision`), 195
   `FUNCTION_ONLY` to `rf002e-review.csv` (`decision`), and 108
   `MEMBERSHIP_ONLY` to `rf001b-review.csv` (`ai_review`). RF-001b uses
   `uniprot` and `taxon`.
3. Confirm the three lists are disjoint and that their union does not
   intersect the 496 `PROPOSAL_PENDING` Other Protein Target IDs.
4. Assign one owner: 449 to #14682, 86 `extension685=1` rows to #14616,
   and CHEMBL5291576 to #14681 until the Enzyme / Other Protein Target
   conflict is resolved.
5. Keep every subclass outcome at HOLD. Family and function fields are
   observations, not assignments.
6. Leave `reviewed_other_family` limited to the five historical RF-001b
   IDs. Isolated rule `other-protein-grounds-1.0.0` refuses a substituted
   accession, taxon, form, component, source, or parent. CHEMBL2388 stays
   refused because the parent is unconfirmed.

Named controls:

| Target | Identity | HOLD reason |
| --- | --- | --- |
| CHEMBL1075053 | P02754 | Retinol binding is not transport |
| CHEMBL1163110 | P35570 | IRS-1 adapter function is not partner catalysis |
| CHEMBL1075094 | Q16236 | Node 1019 is not ancestor 972 |
| CHEMBL2388 | Q9UDW1 | Parent class unconfirmed |
| CHEMBL5291576 | Q91WD7 | Wait for #14681; component_id missing in-repo |

Published ledgers:

| Ledger | SHA-256 |
| --- | --- |
| [rf006b-family-only-grounds.csv](../../../reports/evidence/target-gold-v13/rf006b-family-only-grounds.csv) | `799cc8dcbde65aa2df966654cd010ebc26675b5a7d4c29cdbdcec2014db23cda` |
| [rf006b-function-only-grounds.csv](../../../reports/evidence/target-gold-v13/rf006b-function-only-grounds.csv) | `bade6be4c1782af9e235a5559c21096c7a0e04f2fa0b63818bd302caf74a71f8` |
| [rf006b-membership-only-grounds.csv](../../../reports/evidence/target-gold-v13/rf006b-membership-only-grounds.csv) | `a2097f44a671ce794ab7f6e6b9a081c6c16ac50cc57890394ae0b26e40f59e70` |
| [rf006b-other-protein-grounds.json](../../../reports/evidence/target-gold-v13/rf006b-other-protein-grounds.json) | `c7f6ee67267ebb098daa4470c68a199a2ff2aef3ed780a6319cfea9971153f65` |

Cohort ID digest:
`5fdee1afd0e0d67160b5474b2ba193b7628c2b1962f4af17fe8ffba0919964b6`.
New vocabulary terms stay candidates for #14659. Unique-ID gain after
readback for #14626 and #14669 is 0.

```bash
python -m pytest -q tests/unit/iuphar_target_class/test_other_protein_grounds.py tests/contract/test_target_other_protein_vocabulary.py tests/unit/iuphar_target_class/test_subclass_review.py tests/unit/iuphar_target_class/test_rf005c_coverage.py
```

Parent classification runbook:
[IUPHAR Target Classification](iuphar-target-classification.md).

### Isolated controls and physical readback

The `rf006b-isolated-v1` controls use synthetic approvals. An exact match
requires a confirmed parent, target, taxon, component, accession, form,
source and applicable function evidence. The projection preserves the
provider fields and keeps accepted gain at zero. No published HOLD supplies
a test approval.

A separate read of Gold Delta v13 on 2026-12-20 matched all 536 accessions,
taxa and parents. CHEMBL5291576 has component 20384 in Delta. The tracked
inputs lack this component and the parent conflict still requires #14681.
The form text differs from the Gold evidence for CHEMBL6067098, CHEMBL6067315,
CHEMBL4105996, CHEMBL5291540 and CHEMBL5444. Keep these mismatches on hold
until a reviewer confirms equivalence. The inventory cannot establish
independent approval or an overlap with the signed appendix A.

## Verification

- Rebuild the inventory with
  `tests/unit/iuphar_target_class/test_other_protein_grounds.py`.
- Confirm 233 + 195 + 108, owners 449 / 86 / 1, intersection with 496 = 0,
  appendix A `BLOCKED`, accepted gain 0, and production writes 0.
- Confirm the published ledger hashes above.

## Rollback/Recovery

This slice writes only isolated evidence files. Restore the previous
working tree copies of the four `rf006b-*` artifacts if a rebuild is
rejected. Do not write Gold or Silver during recovery.

## Post-incident

Keep the HOLD ledgers, input hashes, and the BLOCKED appendix A note with
the review record. Do not promote any of the 536 IDs without a later
independent acceptance.

## Compliance

Do not expand L2D, do not change `reviewed_other_family`, and do not treat
test substitutions as accepted gain.
