# ChEMBL protein classification layer RF-005

The public ChEMBL status and protein classification resources returned `ChEMBL_37`
and 905/905 classification records. The independently retained 2026-12-21 RF-112
Bronze `chembl/protein_class` files contained the same 905 records, equal across
all fields. The versioned catalog `configs/reference/iuphar/candidate-v4/chembl-protein-class-v1.json`
uses explicit reviewed-anchor candidates and inherited lineage. Its LF-normalized
SHA-256 is `c279643582b20fc71fce1acc4ac098695b797bb5c3fc332c867317f50e7906de`.
Source snapshot and retained Bronze file digests are included in the catalog.

733 of 905 class nodes have a mapped candidate through an explicit ancestor.
172 lack an admitted candidate mapping or have an explicit hold. The nuclear
receptor branch requires the RF-001 official identity; auxiliary, inhibitory,
non-direct transporter and toxin branches need their own evidence. Protein kinase
and phosphatase regulatory subunits use `Regulatory enzyme subunit`, avoiding
an unsupported catalytic assignment from a broader kinase/phosphatase ancestor.

The V4 Composite candidate keeps `configs/composites/target.yaml` L1–L5
projection and applies `chembl_protein_class` only after cascade steps 1–2
(name/synonyms and EC) and before GO, family, gene, domain and frozen mode.
Standalone `3.7.0` does not load this candidate layer.

The Composite mapping table
`configs/reference/iuphar/candidate-v4/chembl-protein-class-l1-l5-v1.json`
projects every catalog node onto `levels: [1, 2, 3, 4, 5]` and records the
reviewed `(effective_class, target_working_subclass)` pair. Its LF-normalized
SHA-256 is `1dc4f95f5e6fa97494e2c0258279b26614ff710e14ee098cbea3d2bb08e00a1c`.
The cascade step loads the hash-pinned catalog
`chembl-protein-class-v1.json`; the L1–L5 table is the published mapping of
those same assignments and is required because Composite Silver stores
`leaf_id` / `l*_id` as text and truncates L6 leaves to the L1–L5 projection.
Runtime resolution accepts those Silver text IDs and L6 descendants. L6 leaves
keep the true `leaf_id` while the projected path is truncated to L5.

The preliminary `step7-1694.csv` audit binds all 1,694 historical Gold mode IDs
to the retained ChEMBL37 relation data from 22 checksummed Bronze batches, 10,885
relations. At the historical parent, 97 overlapping owner IDs remain held, 3 IDs
have a directly mapped candidate and 1,594 lack an admitted bound mapping.
The file SHA-256 is
`e27f6db6fc0febc22c91780afa701a5356682f4d4a44e3ea4cb6f88742346bd1`.
These are diagnostic counts before full V40 runtime qualification and independent
review. The candidate runtime may resolve a missing parent from exact component
lineage, but does not override an existing incompatible parent without admission.

## Post-#15158 named join

`step7-1694-post-15158.csv` joins the same 1,694 IDs to
`reports/evidence/15158/qualification-ledger.jsonl`
(SHA-256 `4e0d078c22b788729ac0e26869fdd959438a37a39f447d8d1863898d07c9fe26`).
The file SHA-256 is
`d733bcaadaa5a11421ab08f73152c22f9a28c05db4e9b8f753118c7f6e43e22f`.

| Status | Count |
| --- | ---: |
| OWNER_APPLY | 95 |
| OWNER_REJECT | 2 |
| MAPPED_CANDIDATE | 3 |
| REMAINS_FOR_CASCADE | 1594 |

The same 1,694 IDs intersect `reports/evidence/15154/cohort-140.csv`
(SHA-256 `aced6ab9c896bd1ea0231460aee19dfb2739c49c45dd479ed2383b71e8cc3abe`)
in 50 rows: 8 `owner_15158` already counted as `OWNER_APPLY`, and 42
`remainder_15156` with empty `candidate_working`. The committed
`#15153` standalone diagnostic `step7-standalone-guarded.csv`
(SHA-256 `48a299f4a8b6794d74cd9deb9d31148f2d30dba91053ebb5f1c816611a8ac984`)
records 1,582 frozen modes, 15 GO hits and 97 owner holds. That replay used
historical Gold features before owner `APPLY` and before this protein-class
order, so it is not the remaining step-7 share after `#15158` + `#15154` +
`chembl_protein_class`.

This join is a registry reconciliation of committed artifacts. It is not a
physical V4 replay of `#15101` Gold, Composite classification projections, or
the retained ChEMBL37 relation batches. Those inputs are absent from this
checkout, so the remaining step-7 share after a live candidate run is not
recomputed here. Historical parent↔subclass contradictions on the 1,694
assignments remain 0. Frozen-mode batch invariance of the 1,594 remaining
IDs is checked on synthetic identity rows without original feature
observations.

## Reproduction

```text
python -m tests.unit.iuphar_target_class._chembl_protein_class_catalog API_SNAPSHOT_JSON BRONZE_PROTEIN_CLASS NEW_JSON
python -m tests.unit.iuphar_target_class._protein_class_rf005_audit OUTPUT_15101 RF112_BRONZE RF112_BRONZE_BATCHES_CSV NEW_DIR
python -m pytest tests/unit/iuphar_target_class/test_chembl_protein_class_15155.py
python -m pytest tests/unit/iuphar_target_class/test_candidate_cascade_runtime.py
```

No production data or profiles are changed by these checks.
Production `table_contract` remains `3.7.0`.
