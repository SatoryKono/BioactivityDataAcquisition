______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-09-25'

______________________________________________________________________

# Schema Evolution Guide

## Trigger

- Run this procedure when schema changes affect ingestion, storage, or downstream contract compatibility.
- Escalate according to the priority declared in metadata when operator ownership is unclear.

## Impact

- Priority: P2.
- Delayed handling can extend service disruption, data correctness risk, or operator response time.

## Preconditions

- Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
- Required access: repository checkout, local shell, logs, configuration, and relevant data/control-plane artifacts.

## Procedure

### Scenario 1: Adding a New Field (Backward Compatible)

1. **Update Pydantic Model**:

- Add the new field to the entity model in `src/bioetl/domain/entities/`.
  ```python
  class MyEntity(BaseEntity):
      ...
      new_field: str | None = None  # Must be optional initially
  ```

2. **Update Pandera Schema**:

- Add the field to `src/bioetl/infrastructure/schemas/`.
  ```python
  class MySchema(pa.DataFrameModel):
      ...
      new_field: Series[str] = pa.Field(nullable=True)
  ```

3. **Deploy**:

- Deploy the changes. Delta Lake will automatically handle the schema evolution (mergeSchema).

### Scenario 2: Breaking Change (Rename/Type Change)

1. **Create Migration Plan**:

   - **Option A**: Full Rebuild (Simplest). Delete table and reload.
   - **Option B**: Dual Write (Zero Downtime). See [RULES.md Appendix E.3](../../00-project/RULES.md#e3-field-deprecation-workflow).

1. **Implement Dual Write (If needed)**:

   - Add `new-field`.
   - Populate `new-field` from `old-field` or source.
   - Keep `old-field` for compatibility.

1. **Deprecate Old Field**:

   - Mark `old-field` as deprecated in documentation/schema.
   - Notify consumers.

1. **Remove Old Field**:

   - After deprecation period, remove `old-field`.
   - Run `VACUUM` to clean up old versions.

### Numeric Gold fields stored as strings

A first batch of nulls written by an older Gold writer could create a string
column for a numeric field. A subsequent SCD2 write reports the field and
stops before creating a new Delta version. Inspect the recorded table version
and the active Gold contract. Rebuild a separate versioned table from the
authoritative inputs, preserving the SCD2 keys, validity intervals and history.
Check the numeric Arrow type, current-row counts and a representative numeric
aggregate before switching consumers. Retain the original table for rollback.

### Compound stereochemistry v1 migration passport

This profile applies to the standalone `chembl_molecule` and
`pubchem_compound` Silver and Gold Delta tables. The release owner records the
four physical paths, their starting Delta versions, row counts, schema digests,
the input campaign or release, and the approved deployment window. Rehearse
with separate copies of the pinned snapshots. Keep the source tables intact.

| Fields | Delta type | Meaning |
| --- | --- | --- |
| `enantiomer_pairs`, `chiral_isomers`, `achiral_isomers` | Nullable long | Complete calculation counts. Zero is a measured count. |
| `stereochemistry_status` | Nullable string | Typed outcome for an enabled calculation. |
| `stereochemistry_policy_version` | Nullable string | Calculation policy that produced the result. |
| `stereochemistry_input_source` | Nullable string | SMILES field used for the calculation. |

1. Verify the legacy Gold contract against the physical numeric types. Follow
   the numeric Gold recovery above if the pinned table contains earlier numeric
   types. For an integer-to-double recovery, require a lossless round-trip for
   each promoted column and preserve the keys, row count and SCD2 intervals.
   Keep the original snapshot available for rollback.
2. Add the six nullable fields to each approved table using a metadata-only Delta
   `add_columns` operation. Read the schema back, confirm the partition layout
   and compare the old projection with the pinned snapshot. Historical rows
   retain null in the new columns.
3. Select the layout explicitly in both entity configurations after the
   approved migration. An incremental run verifies both physical schemas
   before extraction. Use the existing strict Silver drift policy for this
   profile.

   ```yaml
   pipeline:
     stereochemistry_output_schema: v1
     stereochemistry:
       enabled: true
     sink:
       silver:
         on_schema_mismatch: error
   ```

4. Verify an old reader with the original column projection, a v1 reader on the
   old snapshot, and a repeated incremental write. Verify serialized nulls and
   integer zero separately. ChEMBL can use its governed canonical SMILES
   fallback. PubChem uses standardized isomeric SMILES, with the original
   isomeric field as fallback. The input source is persisted alongside the
   result.
5. Disable calculation by setting `stereochemistry.enabled: false` while keeping
   the `v1` layout and strict Silver policy. For a data rollback, recover the
   pinned compatible snapshot into a separate table with the v1 schema and
   typed nulls for the added columns. Verify the old projection, row counts
   and SCD2 intervals before switching consumers. The restored table retains
   the six columns.

The execution manifest records the effective policy and RDKit version. Enabled
compound runs include the computed fields in the content hash alongside the
existing provider business fields. Disabled runs use the existing business hash.
A policy version change therefore changes the identity of the calculation under
ADR-014. [ADR-014](../../02-architecture/decisions/ADR-014-deterministic-writes.md)

The integration test can run on isolated fixtures in CI. To rehearse against a
specific local campaign, set the process variable
`BIOETL_STEREOCHEMISTRY_REHEARSAL_SOURCE` to its output directory and run
`pytest tests/integration/infrastructure/storage/test_stereochemistry_delta_migration.py`.
The test copies each source table before evolving it.

### Compound stereochemistry acceptance and release gate

See the [STEREO-06 acceptance and release gate](stereochemistry-release.md).
The feature remains disabled by default; no production migration or activation
is authorized by the existence of that acceptance report.

### Handling Schema Drift Alerts

- **Warning**: "New fields detected: [...]".
  - Review the fields.
  - If useful, add to explicit schema.
  - If garbage, ignore (Silver will store them, Gold might drop them depending on `strict` mode).
- **Critical**: "Missing required field: [...]".
  - **Immediate Action**: Fix the parser or contact provider. Pipeline is broken.

## Compliance

- This runbook MUST be executed within the priority and runtime profile declared in the YAML header.
- Operators SHOULD preserve evidence, commands, and follow-up actions in the Verification and Post-incident sections.

## Verification

- Confirm the triggering condition is cleared or understood with evidence.
- Verify logs, manifests, datasets, or alerts reflect the expected post-procedure state.

## Rollback

- Revert partial changes made during mitigation, including config overrides, restored checkpoints, or rewritten data, if they worsen the situation.
- Return to the last known good state before attempting an alternate recovery path.

## Post-incident

- Record timeline, commands executed, evidence reviewed, and follow-up owners.
- Update related alerts, dashboards, or runbooks when operator gaps or ambiguous steps are discovered.
