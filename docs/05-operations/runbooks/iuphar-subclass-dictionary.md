______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-12-20'

______________________________________________________________________

# IUPHAR subclass dictionary

## Trigger

Use this procedure when a subclass label, alias, or historical designation must
be read against dictionary version `1.0.0` for TC-RF-212 (#14659).

## Impact

A context-free string replacement can mix official, working, and effective
texts. The dictionary keeps those layers distinct and does not rewrite
`iuphar_*`. A production classifier switch needs a separate owner decision.
`target_subgroup` is optional.

## Preconditions

Read the executable dictionary in
`src/bioetl/domain/normalization/target_subclass_dictionary.py`.
The parent procedure remains
[IUPHAR Target Classification](iuphar-target-classification.md).
Live Gold v13, the owner CSV for registry 979, and the appendix A extract are
required for the blocked counts named below. Do not substitute another list.

## Procedure

Alias lookup and collision checks use one key: `source`, `layer`,
`target_class`, `version`, `dimension_id`, `original_label`.

Update order: `validate_key`, `require_dimension`, `exact_lookup`,
`scoped_alias`, `collision_exit`, `hold`.

A label without an established dimension stays `HOLD`. Two rows with the same
full key and different canonical labels are a collision. Normalize the forward
and reverse input order and require the same ordered result. Keep the original
string beside the canonical node.

| Original label | Layer | Dimension | Current node | Relation |
| --- | --- | --- | --- | --- |
| `Cyclins (CCN)` | local / `rf001b` | `family` | `Cyclins` | alias |
| `GPCR` | owner / `owner-979` | `pharmacology` | `G protein-coupled receptors` | alias |
| `G protein-coupled receptors` | working, official, effective | `pharmacology` | same text | identity |
| `Nuclear hormone receptors` | working, official | `pharmacology` | same text | identity |
| `Nuclear receptor` | effective | `family` | same text | identity |
| `Multifunctional` | effective | `catalysis` | same text | identity |
| `Regulatory enzyme subunit` | effective | `role` | same text | identity |

`Nuclear hormone receptors` and `Nuclear receptor` are a layer refinement, not
an alias. The `GPCR` alias applies only for source `owner-979`, layer `owner`,
class `Receptor` and dimension `pharmacology`. An unknown abbreviation, an
incompatible parent, and a role label requested as a family stay `HOLD`.

Shared labels, unknown values and `Unresolved` labels are excluded from the
specific-subclass count. Count dictionary size, unique `(target_id, label)`
pairs, and unique `target_id` values with at least one specific subclass
separately. A second specific label increases the pair count and the target
label set. The filled-id count stays the same. A swap of two targets' labels
is detected by comparing label sets per key.

| Code | Status | Meaning |
| --- | --- | --- |
| `live_gold_v13_absent` | BLOCKED | Live Gold v13 Delta and parquet are absent. |
| `owner_registry_979_absent` | BLOCKED | Owner CSV for registry 979 is required and absent. |
| `appendix_a_absent` | BLOCKED | Appendix A extract is absent. |
| `dependency_14658_open` | BLOCKED | Issue #14658 is still open. ADR-068 on main supplies the axes used here. |
| `research_proposal_outside_vocabulary` | HOLD | A research proposal outside the approved vocabulary is not a new class. |
| `provider_type_name_historical` | EXPLAINED | Provider `Type_name` text is historical and is not a subclass alias. |

Approved local Other Protein Target labels keep inclusion and exclusion text in
`reports/evidence/target-gold-v13/rf001b-vocabulary.csv`.

## Verification

```text
python -m pytest tests/unit/domain/normalization/test_target_subclass_dictionary.py tests/contract/test_target_subclass_dictionary_evidence.py
```

Historical Gold v13 profile `005` pins 5525 specific rows of 9142 and 23
distinct specific labels in
`reports/evidence/target-gold-v13/rf005c-coverage.json`. That check reads the
committed transition table. The checks of 36 labels on 496 candidates and 37
labels on 501 rows including TEAD stay blocked without the owner CSV.

## Rollback/Recovery

Revert the dictionary module, its tests, and this runbook. Do not rewrite
stored Gold rows or official IUPHAR fields as part of recovery.

## Compliance

The dictionary is a read model. It does not admit production writes, does not
change tech-debt budgets, and does not replace official labels.

## Post-incident

Record the dictionary version, the full key, the original label, and whether
the outcome was resolved or `HOLD`. Keep the missing-input blockers separate
from a successful local normalization test.
