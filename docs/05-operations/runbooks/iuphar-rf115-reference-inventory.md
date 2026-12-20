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

# RF-115. Isolated effective_subclasses reference inventory (#14634)

## Trigger

Use this runbook to reproduce the inventory-first RF-115 slice. The slice
records which reference inputs are present in Git and which freeze
conditions remain blocked.

## Impact

The slice does not freeze an `effective_subclasses` gold set, does not
start RF-103 / #14617, and does not write Gold or Silver tables. Accepted
gain is 0. `HOLD` is not a positive or negative gold label. The claimed
1 536 cards (`979 + 685 - 228 + 100`) are not an approved gold set.

## Preconditions

- Checkout includes `reports/evidence/target-gold-v13/` and
  `configs/reference/iuphar/reviewed-subclasses/v1/`.
- Owner CSV `input.csv`, `blind-review-v2.csv`, protocol A 254 IDs, the
  90 RF-008 class-control IDs, and the 100 outside controls are absent
  from Git. Those dependent checks stay `BLOCKED` or
  `CLAIMED_UNVERIFIED`.

### Local reviewer package

The coordinator's local revision-02 package was checked separately on
2026-12-20. The SHA-256 of `reviewer-v2.zip` is
`b62c819ee060fd372a6bd019d7502bb8731fd59f58dcd3aed4c65693a430a657`.
The archive and both members matched `delivery-v2.json`. The CSV contained
1,536 unique target IDs. All verdict, approval and signature fields were
empty. Independent review remains `PENDING`. This package is outside the
Git inventory. Keep the signed protocol and mapping with the coordinator.

## Procedure

1. Pin the in-repo hashes listed in
   `src/iuphar_target_class/rf115_reference_inventory.py`.
2. Count 685 unique IDs in `rf005a-independent.csv` and 22 unique IDs in
   `rf005a-user22.csv`. Their intersection is 7. All 685 IDs are in
   `rf005c-remaining.csv`.
3. Treat `rf005a-proposals-22.csv` as the RF-008 provenance 22, not as
   the user 22. Proposals-22 ∩ 685 = 0. `rf005a-independent.json` states
   that proposals-22 are provenance controls only.
4. Load the 979 registry. Without `input.csv` the loader stays `BLOCKED`
   with zero decisions. Manifest status is `EXTERNAL_INPUT_REQUIRED`.
5. Confirm RF-008 `SUPPORTED_REFERENCE_FIELDS` and
   `EXTENDED_REFERENCE_FIELDS` omit `effective_subclasses`.
6. Record RF-100 marks: ChEMBL `READY`, Composite `BLOCKED`.
7. Record named controls by membership only. Do not publish expected
   subclass labels. CHEMBL2730 stays Enzyme pending separate Transferase
   labeling. Four of six L2C IDs keep prior `HOLD`.
8. Keep freeze `BLOCKED` until protocol A / #14650 closes the 254-ID key.

Rebuild:

```bash
PYTHONPATH=src python -m iuphar_target_class.rf115_reference_inventory
```

Published artifacts:

| File | Role |
| --- | --- |
| `reports/evidence/target-gold-v13/rf115-reference-inventory.json` | Counts, hashes, BLOCKED freeze |
| `reports/evidence/target-gold-v13/rf115-named-controls.csv` | Named-control membership, no gold labels |

## Positive scenario

Recomputed 685 / 22 / 7 / 0 counts match the pinned hashes, and freeze
remains `BLOCKED`.

## Negative scenario

A mixed expected-label column, a present `input.csv`, or a present
`blind-review-v2.csv` must fail this inventory until a new reviewed
slice is opened. Do not treat 1 536 as approved gold.

## Verification

Run `tests/unit/iuphar_target_class/test_rf115_reference_inventory.py`.
Confirm freeze `BLOCKED`, accepted gain 0, and no Gold/Silver writes.

## Rollback/Recovery

Revert the inventory commit. Working Gold, Silver, and the active profile
stay unchanged because this slice does not write them.

## Post-incident

Record the drifted hash or missing input, keep freeze `BLOCKED`, and do
not start #14617 from an unverified card set.

## Compliance

Do not publish expected subclass labels, closed protocol-A keys, or
reviewer answers in Git. Refs #14634 only.

## Related

Parent classification runbook:
[IUPHAR Target Classification](iuphar-target-classification.md).
