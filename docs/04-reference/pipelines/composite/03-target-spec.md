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
and accession, not completeness of the reference snapshot. The historical
classification projection uses ChEMBL `gene_symbol`; it does not consume the
extended scoped gene identifiers. When present in the joined row, qualified
UniProt protein and idmapping `gene_primary` values are captured as separate
gene-name origins with accession scope and available taxon/source hashes. The
extended stage consumes these origins, whereas legacy replay does not. The
config excludes idmapping `gene_primary` and protein `protein_ec_numbers` from
final output; those exclusions do not by themselves establish which values
were available to the earlier classification stage. No current Ensembl or
Entrez classifier binding is established by these sources.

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

## Prepared extension — not activated

Issues #13524 and #13528 describe a versioned Composite13 Gold contract:
the nine fields above plus `iuphar_family_name`, `iuphar_family_id`,
`iuphar_type_name`, and `iuphar_type_index`. The `1.2.0` schema and its
family/type pair and status checks exist, and the contract registry and DQ
configuration identify it as an inactive prepared version. The active version
remains `1.1.0`; historical reads and replay must keep that version available.
These prepared artifacts do not establish a migrated or activated release.
Gold `1.3.0` adds `iuphar_family_paths` to the `1.2.0` projection as an
inactive prepared contract. A run must pin standalone detail contract
`3.2.0` or `3.3.0`. The field stores canonical JSON objects with `family_id`
and `root_to_leaf` string identifiers, ordered by family and then path. Null
denotes uncomputed detail and `[]` denotes computed detail without a path.
The snapshot normalizes SLC9 `0181` to graph identifier `181`. The path
retains provider provenance. The scalar family identifier retains its own
scope. The `1.1.0` and `1.2.0` write and replay projections remain available.

The extended gene-name input preserves distinct UniProt protein and idmapping
origins instead of silently coalescing differing values. Its actual coverage
still requires retained inputs and provider evidence. Ensembl, Entrez and HGNC
name inputs require actually persisted fields or structured cross-references and
verified provider bindings; their coverage is not promised. Previously emitted
seed `iuphar_*` values must not become independent identity inputs, and
CV-nullified features must not be restored from dependency frames.

The versioned stage seals its selected result bundle, including nulls, and
refreshes the hash at the existing final point. Activation is a separate gated
release after acceptance, migration and rollback rehearsal; issue publication,
a standalone `3.3.0` selector, or config changes alone do not establish a
completed release.

## Candidate EC inputs

For an isolated EC candidate run, set the optional
composite configuration field `target_ec_policy` to `validated_sources_v1`.
It independently parses ChEMBL and UniProt Enzyme Commission codes and records
raw values, source columns, component scope and parsed depth. The classifier
consumes reconciled codes when they establish one group. Conflicting sources
and multiple reported groups enter the evidence without selecting a group
for effective classification. An omitted selector uses the historical policy
and is omitted from the serialized replay configuration.

The separate candidate policy `validated_activity_v1` also treats catalytic
names as review hints. Unambiguous terms such as receptor and channel retain
their existing rules. A name that explicitly qualifies a protein as
catalytically inactive and a bound EC code are retained together as conflicting
evidence for review. An official pharmacological class retains its scope.

## UniProt Protein coverage at the Silver boundary

The structured INFO event `target_protein_coverage` describes the finalized
post-join frame before persistence. Use `run_id`, `stage=post_join`, version
`protein_coverage_v1` and `scope_sha256` to correlate the DEBUG event
`target_protein_coverage_ids` (sorted target IDs in batches of up to 100 per
category). The scope contains distinct ChEMBL target IDs after cross-validation.
Conflicting target aliases or an empty scope leave the totals unknown.
`projection_sha256` versions the relevant ID mapping, Protein and composite
projections by content. Equal projected rows collapse before hashing. These
digests describe the inputs seen by the merge, without asserting a Delta
commit or subsequent write.

Match the ID mapping by target ID and the Protein row by the mapped accession.
Require agreement with the qualified Silver mapping and Protein values.
The event lists the 25 fields in order: the `protein_function`, `disease_pharma`,
`ontology_structure` and `protein_properties` groups in the target configuration,
plus the Silver `publication_count` (non-negative). Only `uniprot.protein.*`
values count. Zero publications, `reviewed=false` and valid empty collections
such as serialized `[]` count as present. Accession, technical metadata and
same-named ID mapping fields supply no value evidence. Composite Gold retains
an accession anchor and reports `gold=N/A` for this Silver projection.

For example, seven synthetic IDs yield the following partition:

| Category | IDs | Interpretation |
| --- | ---: | --- |
| found_values | 3 | Matching record with at least one non-null value |
| found_no_record | 1 | No row for the accession and all projected values null |
| found_all_null | 1 | Matching row with every selected value null |
| not_found | 1 | No mapping |
| multiple | 1 | Ambiguous mapping, even with Protein values |
| error | 0 | Mapping error |
| unknown | 0 | Incomplete or contradictory evidence |

Here `scope_ids=7`, `numerator=3` and `denominator=5` (all three found
categories). A measured scope without found IDs is N/A. Mapping errors,
conflicting duplicates, missing projections or incomplete dependencies yield
UNKNOWN with null numerator and denominator. Check `dependencies` for execution
status. Coverage describes presence only and assigns no DQ warning, error or
scientific class. Historical A2/B2 counts used a different 62-column projection
and require separate physical qualification.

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
