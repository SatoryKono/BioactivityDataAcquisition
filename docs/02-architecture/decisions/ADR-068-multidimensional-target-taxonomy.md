Version: 1.0.0
Status: Accepted
Class: internal-published
Owner: SatoryKono / BioETL Team
Related: ADR-065, ADR-066, ADR-067
Issues: #14658 (TC-RF-211), #14651 (TC-RF-203)

# ADR-068 Multidimensional taxonomy for pharmacological targets

## Context

Five pharmacological parents remain canonical: Enzyme, Receptor, Ion Channel, Transporter, Other Protein Target. Appendix A and the 2026-12-18 audit showed that a single `target_subclass` column conflates provider classification, pharmacology, structural family, molecular function, catalytic status, component role, gating mechanism, biological process, localisation and provenance. Design must keep those concerns separable while remaining compatible with existing `iuphar_*`, `local_*`, `effective_*`, EC, GO and `target_subgroup` fields.

## Decision

Adopt a 7-feature model projected from 10 source axes (B.1). No new physical column is created in Bronze/Silver/Gold until a consumer proves the existing representation cannot carry the semantics. When a value is missing, prefer a reference to an immutable registry (IUPHAR, EC, GO) over a duplicated text column.

### Preserved parents

Enzyme, Receptor, Ion Channel, Transporter, Other Protein Target are retained. An additional role or context never changes the parent automatically. Unknown catalytic status is distinct from proven absence.

### Source axes B.1 → target keys

| Source axis | Decision | Target key(s) | Entity level | Cardinality | Source | Absence policy | Existing field |
| --- | --- | --- | --- | --- | --- | --- | --- |
| classification `provider` | keep | `provider` | target | 1 | ChEMBL/IUPHAR provider dump | NOT_NULL | `provider` (existing) |
| pharmacology `pharmacology` | keep | `effective_class` | target | 1 | BioETL LF1-05 resolution (TC-RF-203) | NOT_NULL | `effective_class` |
| structural family `family` | keep | `effective_subclasses` | target | 0..n | IUPHAR family via `target_family_subclass_catalog` | EMPTY when unresolved | `effective_subclasses` |
| molecular function `function` | split → function + catalysis | `target_function` (GO MF ref) | component | 0..n | GO / EC cross-ref | NULL when unknown | new reference (no column until consumer, else `target_function_refs`) |
| catalytic activity `catalysis` | split | `catalytic_status` (`active`/`inactive`/`unknown`) + `ec_numbers` | component | 1 + 0..n | EC registry, UniProt | `unknown` distinct from empty | `ec_numbers` existing, `catalytic_status` new enum |
| component role `role` | keep | `component_role` | component | 0..1 | Complex composition (UniProt comment) | NULL = not a complex | `component_role` (logical, maps to `target_subgroup` when present) |
| gating mechanism `gating` | keep | `gating_mechanism` | target | 0..1 | IUPHAR gating annotation | NULL when not an ion channel | `gating_mechanism` logical |
| biological process `process` | keep | `biological_process_refs` | target | 0..n | GO BP registry | EMPTY | reference only |
| localisation `location` | keep | `subcellular_location_refs` | target | 0..n | GO CC / UniProt SL | EMPTY | reference only |
| provenance `provenance` | keep | `provenance` (source, layer, version) | assignment | 1 | `provenance` envelope per Gold row | NOT_NULL | `provenance` |

Cardinality, source and absence are enforced by `target_classification_contract` and `target_classification_features`. Renames are justified: `function`/`catalysis` split avoids conflating "what it binds" with "whether it catalyses". All other renames keep the original axis name as the primary key where a column already exists.

### Lifecycle, versioning and conflict

Priority: official IUPHAR (`iuphar_*`) > local curated (`local_*`) > effective (`effective_*`). Contradiction between official and local creates `CONFLICT_HOLD` and preserves the previous effective value. Every assignment carries `provenance`, `effective_*` version and `target_subgroup` when present. Previous records remain readable via the versioned registry; writers apply the new mapping without rewriting history.

### Layer boundaries

| Concern | Layer |
| --- | --- |
| Axis definitions, cardinality, conflict rules | Domain: `target_classification_contract`, `target_classification_features`, `target_family_subclass_catalog` |
| Provenance envelope, version resolution | Application: `target_classification_*` helpers |
| Persistence of new reference columns | Infrastructure (only when consumer proves need) |
| Read model, runbook, ADR | Interfaces/Docs |

No new field is introduced without checking the existing `effective_*` representation and downstream consumer impact per TC-RF-203 policy.

## Consequences

- Catalytic receptors keep both activity and pharmacological parent.
- Role in a complex never substitutes the official class.
- Reusing an existing column for a new semantic is a review failure.
- Compatibility: old rows remain valid; new axes are additive and nullable/reference-based.

## Alternatives rejected

- Single flat `target_subclass` for all axes: loses provenance and mixes family with role.
- Immediate addition of 10 physical columns: creates migration debt before a consumer exists.
- Overwriting `iuphar_*` with local values: destroys official replay.

## Verification

Examples: TRPM7 (channel + kinase), regulatory subunit (role without catalytic status), endogenous ligand (provenance = endogenous), multi-function protein (multiple `target_function` refs, single `effective_class`). Old vs new model compared row-for-row on Gold v13; no stored result changed.

## Approval

Owner decision recorded here; affected contracts listed above; backward-compatibility path is additive nullable references.
