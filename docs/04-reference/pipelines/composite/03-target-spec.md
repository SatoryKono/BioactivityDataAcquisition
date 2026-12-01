______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Last verified: '2026-09-25'

______________________________________________________________________

# Composite Target Pipeline Specification

> **Status**: Canonical compact spec summary. Current detailed contract lives in
> [../../../03-guides/pipeline-configuration.md](../../../03-guides/pipeline-configuration.md)
> and
> `configs/composites/target.yaml`.

## Current Canonical Contract Summary

| Parameter            | Value                                                                                     |
| -------------------- | ----------------------------------------------------------------------------------------- |
| Pipeline ID          | `composite_target`                                                                        |
| Provider             | `composite`                                                                               |
| Entity               | `target`                                                                                  |
| Seed Pipeline        | `chembl_target`                                                                           |
| Dependencies         | `chembl_target_component`, `chembl_protein_class`, `chembl_target_protein_classification`, `uniprot_idmapping`, `uniprot_protein` |
| Join Flow            | seed `target_id` / `primary_component_id` plus chained dependency keys                    |
| Conflict Resolution  | `seed_priority`                                                                           |
| Preserve All Sources | `false`                                                                                   |
| Silver Output        | `data/output/silver/composite/target`                                                     |
| Gold Output          | `data/output/gold/composite/target`                                                       |

## Notes

- Current contract uses snake_case keys such as `target_id`,
  `primary_component_id`, `uniprot_accession`, `mapping_status`.
- Chained dependency behavior is defined in the composite YAML via `key_source`,
  `filter_field`, and `key_filter`; this page no longer republishes the older
  dashed dependency tables.
- Composite join/control fields inherit canonical source-profile normalization.
  `target_id`, `primary_component_id`, `protein_classification_id`, and
  `uniprot_accession` are covered by composite join-key policy; propagated
  controlled fields such as `target_type` must remain governed by the
  `chembl_target` profile before merge.
- For dependency order, merge priorities, and column groups, use the composite
  YAML config above.

## Implemented post-join classification

The optional bound target classification stage builds a whitelisted business
payload from the joined row, not from every retained column. Current bindings
are defined in `src/bioetl/application/composite/helpers/target_classification_bundle.py`:

| Feature | Current joined-row binding |
| --- | --- |
| Identity and context | ChEMBL `target_id`, `target_type`, `pref_name`, `taxonomy_id`, `organism`, `component_accessions`, and `gene_symbol`, with unqualified fallbacks |
| ChEMBL annotations | `target_protein_synonyms`, `target_gene_synonyms`, `target_xref_uniprot_ids`, `target_xref_hgnc_ids`, and `target_ec_numbers` |
| UniProt | idmapping `uniprot_accession`, protein `accession`, or unqualified `uniprot_accession`; protein `protein_ec_numbers` and `keywords`, with unqualified fallbacks |
| Hierarchy | Target-level ChEMBL protein-classification L1–L5 summary and agreed ChEMBL release; the 1:N relation is projected to one deterministic row per target before joining |

The classifier selects UniProt EC before ChEMBL EC and tracks feature origins;
dependency frames supply source hashes, not replacement business values.
The optional-feature completeness indicator concerns EC, hierarchy, keywords,
and accession, not completeness of the reference snapshot. Although the config
retains UniProt protein `gene_primary`, the current classifier's gene binding is
ChEMBL `gene_symbol`; idmapping `gene_primary` is excluded from output. The
config also excludes protein `protein_ec_numbers` from final output, which does
not by itself describe what was available to the earlier classification stage.
No current Ensembl or Entrez classifier binding is established by these sources.

For the bound stage, the runtime order is cross-validation → classification →
conflict resolution, field mappings, lineage, exclusions and ordering →
`seal_decision` → content-hash refresh. The target config currently disables
cross-validation; the ordering still matters when it is enabled. Sealing
rewrites the stage's selected fields, including explicit nulls, after coalescing.
The hash is refreshed at that final point. Evidence is committed after the data
write; a write failure abandons detached evidence, while an evidence failure
after a successful write does not roll back the written data.

The current Composite Gold contract is `1.1.0` and exposes nine classification
fields: `iuphar_target_id`, `iuphar_class`, `iuphar_match_status`,
`iuphar_annotation_status`, `local_class`, `effective_class`,
`effective_source`, `decision_status`, and `target_class_profile_sha256`.
Gold projection hides classification detail and metadata not declared by its
selected schema. A standalone detail contract is not proof of Composite Gold
coverage.

## Planned extension — not implemented or activated

Issues #13524 and #13528 describe a future versioned Composite13 Gold contract:
the nine fields above plus `iuphar_family_name`, `iuphar_family_id`,
`iuphar_type_name`, and `iuphar_type_index`. The working version `1.2.0`
requires registry confirmation; existing `1.1.0` must remain available for
historical reads and replay. Pair/status checks, strict projection and aligned
schema, registry, config and DQ versions are planned, not evidence of release.
The 11 standalone 3.2.0 detail fields are not implicitly added to Composite13;
a separate detail companion is the planned surface for detail, not a claim
that one is already published or activated.

The planned input extension binds UniProt protein and idmapping `gene_primary`
to gene name with source origin, taxon and joined accession; differing genes
must remain independent origins or a conflict, not be silently coalesced.
This requires retained inputs and provider evidence: the current exclusions
and classifier bindings do not establish it. Ensembl, Entrez and HGNC name
inputs require actually persisted fields or structured cross-references and
verified provider bindings; their coverage is not promised. Previously emitted
seed `iuphar_*` values must not become independent identity inputs, and
CV-nullified features must not be restored from dependency frames.

The planned stage seals the entire new result bundle, including nulls, and
updates the hash once at the existing final point without rewrapping a previous
content hash on replay. Activation is a separate gated release after acceptance,
migration and rollback rehearsal; issue publication, a standalone 3.3.0
selector, or config changes alone do not establish a completed release.

## Contract References

| Artifact             | Link                                                                                     |
| -------------------- | ---------------------------------------------------------------------------------------- |
| Canonical guide      | [pipeline-configuration.md](../../../03-guides/pipeline-configuration.md)                |
| Gold contract export | [composite_target_v1.1.json](../../contracts/gold/composite_target_v1.1.json)            |
| Gold schemas index   | [gold-schemas.md](../../contracts/gold-schemas.md)                                       |
| Versioning policy    | [ADR-036](../../../02-architecture/decisions/ADR-036-gold-contract-versioning-policy.md) |

## Compliance

| Control                       | Status | Evidence                                                                                 |
| ----------------------------- | ------ | ---------------------------------------------------------------------------------------- |
| Metadata                      | Pass   | YAML header contains `Version`, `Status`, `Class`, `Owner`, `Reviewers`, `Last verified` |
| Canonical source traceability | Pass   | Page delegates current contract to the linked canonical source and active config surface |
| Contract linkage              | Pass   | [composite_target_v1.1.json](../../contracts/gold/composite_target_v1.1.json)            |
| Published-page role           | Pass   | Canonical compact summary is explicitly bounded by current canonical sources             |
