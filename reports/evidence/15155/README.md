# ChEMBL protein classification layer RF-005 / #15155

The public ChEMBL status and protein classification resources returned `ChEMBL_37`
and 905/905 classification records. The independently retained 2026-12-21 RF-112
Bronze `chembl/protein_class` files contained the same 905 records, equal across
all fields. The versioned catalog `configs/reference/iuphar/candidate-v4/chembl-protein-class-v1.json`
uses explicit reviewed-anchor candidates and inherited lineage. Its LF-normalized
SHA-256 is `c279643582b20fc71fce1acc4ac098695b797bb5c3fc332c867317f50e7906de`.
Source snapshot and retained Bronze file digests are included in the catalog.

The Composite mapping table
`configs/reference/iuphar/candidate-v4/chembl-protein-class-l1-l5-v1.json`
projects every catalog node onto `levels: [1, 2, 3, 4, 5]` and records the
reviewed `(effective_class, target_working_subclass)` pair. Its LF-normalized
SHA-256 is `1dc4f95f5e6fa97494e2c0258279b26614ff710e14ee098cbea3d2bb08e00a1c`.
L6 leaves keep the true `leaf_id` while the projected path is truncated to L5.

733 of 905 class nodes have a mapped candidate through an explicit ancestor.
172 lack an admitted candidate mapping or have an explicit hold. The nuclear
receptor branch requires the RF-001 official identity; auxiliary, inhibitory,
non-direct transporter and toxin branches need their own evidence. Protein kinase
and phosphatase regulatory subunits use `Regulatory enzyme subunit`, avoiding
an unsupported catalytic assignment from a broader kinase/phosphatase ancestor.

The preliminary `step7-1694.csv` audit binds all 1,694 historical Gold mode IDs
to the retained ChEMBL37 relation data from 22 checksummed Bronze batches, 10,885
relations. At the historical parent, 97 overlapping owner IDs remain held, 3 IDs
have a directly mapped candidate and 1,594 lack an admitted bound mapping.
The file SHA-256 is
`e27f6db6fc0febc22c91780afa701a5356682f4d4a44e3ea4cb6f88742346bd1`.
These are diagnostic counts before full V40 runtime qualification and independent
review. The candidate runtime may resolve a missing parent from exact component
lineage, but does not override an existing incompatible parent without admission.

`step7-1694-named.csv` is the named current-main breakdown of the same 1,694 IDs,
including the 97 owner holds, 50 IDs shared with the #15154 cohort, and the
#15153 guarded standalone replay columns. SHA-256
`8301a252f061415af5be94aec8ab598541feec52b6c413df73cc81bc4a612b25`.
`step7-methodology.json` records the step-7 share formula and the batch-size /
row-order invariance protocol (`1`, `100`, `1 000`, full cohort; ascending and
descending `target_id`) against the versioned donor catalog SHA-256
`e59c34801986cfad0a7fd7d09da7a23293e2a8deae5b55b63c55aec3b600aff9`.
SHA-256 `e74bc082d0232b3e116e796be3562722e62eec1ceb4fc750ed8e3bc8a081967b`.

This slice does not embed `chembl_protein_class` into `cascade_fallback.py`.
That follow-up waits for #15153 and #15158. Full acceptance still requires the
post-merge cascade order, the post-#15158/#15154/#15155 remainder measurement,
zero parent/subclass contradictions on the remainder, and bitwise step-7
reproducibility.

## Reproduction

```text
python -m tests.unit.iuphar_target_class._chembl_protein_class_catalog API_SNAPSHOT_JSON BRONZE_PROTEIN_CLASS NEW_JSON
python -m tests.unit.iuphar_target_class._protein_class_rf005_audit OUTPUT_15101 RF112_BRONZE RF112_BRONZE_BATCHES_CSV NEW_DIR
```

No production data or profiles are changed by these checks.
