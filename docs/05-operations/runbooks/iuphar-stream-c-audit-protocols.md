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
## TC-RF-221 - #14669 concrete subclass coverage and the residual ledger

### Measured state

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
They are listed separately and are not counted as concrete subclasses.

### Residual ledger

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

### Methods and their contribution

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

### Why the threshold is not reachable with the identified methods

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

### Status

| Status | Verdict |
| --- | --- |
| SUCCESS | Not reached. `10 x N_CONCRETE >= 9 x 9142` is false for every measured and every scenario value available. |
| SATURATED | Reached for the four identified methods. Each direction is inventoried, counted once and independently rechecked. |
| BLOCKED | The remaining 1 063 targets have no reviewed determination in the repository. A new review campaign with an independent reviewer and an admitted vocabulary is required. |

`SATURATED` and `BLOCKED` are not success. The measured coverage remains
5 525 of 9 142 targets and no target was written to the active tables.

### Exclusions applied to the concrete count

The concrete count excludes empty subclass lists, the common label
`Other protein targets`, every `Unresolved` prefix, role-only labels, family
names used as a subclass, artificial fillers and any repeated target. Each
target is counted once, and the six L2C research targets are not counted twice.