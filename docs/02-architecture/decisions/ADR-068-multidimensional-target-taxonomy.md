Version: 1.1.0
Status: Accepted
Class: internal-published
Owner: SatoryKono / BioETL Team
Related: ADR-065, ADR-066, ADR-067
Issues: #14658 (TC-RF-211), #14651 (TC-RF-203)

# ADR-068 Multidimensional taxonomy for pharmacological targets

## Context

Five pharmacological parents remain canonical: Enzyme, Receptor, Ion Channel, Transporter, Other Protein Target. Appendix A and the 2026-12-18 audit showed that a single `target_subclass` column conflates provider classification, pharmacology, structural family, molecular function, catalytic status, component role, gating mechanism, biological process, localisation and provenance. Design must keep those concerns separable while remaining compatible with existing `iuphar_*`, `local_*`, `effective_*`, EC, GO and `target_subgroup` fields.

RF-211 inventories the current representation. It does not add columns and does not rewrite Gold or Silver. The field inventory, worked examples and Gold v13 comparison status are recorded in [rf211-taxonomy-inventory.json](../../../reports/evidence/target-gold-v13/rf211-taxonomy-inventory.json).

## Decision

Adopt a 7-feature model projected from 10 source axes (B.1). The seven plan features are family, subfamily, molecular function, catalytic status, component role, activation mechanism and context. Context splits into biological process, localisation and observation conditions. Observation conditions stay in provenance and review evidence. No new physical column is created in Bronze/Silver/Gold until a consumer proves the existing representation cannot carry the semantics. When a value is missing, prefer a reference to an immutable registry (IUPHAR, EC, GO) over a duplicated text column.

The pharmacological parent is not one of the seven features. It remains `effective_class`.

### Preserved parents

Enzyme, Receptor, Ion Channel, Transporter, Other Protein Target are retained. An additional role or context never changes the parent automatically. Unknown catalytic status is distinct from proven absence. A missing class stays distinct from Other Protein Target.

### Existing field inventory

Production contracts for this inventory are Target `3.7.0` and Composite Gold `1.7.0`. Layers come from `FIELD_LAYER_BY_NAME`:

| Layer | Fields |
| --- | --- |
| ChEMBL object | `target_type` is the ChEMBL object type and never an IUPHAR class |
| `iuphar_*` | reference match, class, family and type fields from the pinned snapshot |
| `local_*` | local-rule class, status, subclasses and rule ids |
| `effective_*` | resolved class, source, subclasses, decision, conflicts and evidence refs |
| catalytic | `ec_top_level_categories`, `ec_assignment_status`, `ec_evidence` on Target `3.5.0+`; `target_ec_numbers` on the entity YAML |
| GO | `target_xref_go_function`, `target_xref_go_process`, `target_xref_go_component` |
| subgroup | optional `target_subgroup`, `target_working_subclass`, `target_subclass_status`, `target_subclass_evidence` |
| provenance | `effective_source`, `decision_status`, `classification_evidence_refs`, profile and catalog hashes |
| Other Protein vocabulary | `reports/evidence/target-gold-v13/rf001b-vocabulary.csv` remains a proposal list; `human_approval` is empty and the list is not approved Gold |

Composite Gold `1.7.0` publishes a subset of the Target `3.7.0` classification fields. Detail arrays that Composite drops stay readable on the standalone Target table. `provider` is entity metadata in `configs/entities/chembl/target.yaml`. There is no Gold column named `provider`.

### Plan features and B.1 axes

Subfamily is a child label of family. It is stored through `effective_subclasses` and the family catalog, not as a second parent. Catalytic status binds to EC reactions through `target_ec_numbers` and `ec_assignment_status`. An empty EC list is not proof that the protein is non-catalytic.

| Source axis | Plan feature | Decision | Target key(s) | Entity level | Cardinality | Source | Absence policy | Existing field |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `provider` | source identity | keep | provider dump | target | 1 | ChEMBL entity provider and pinned IUPHAR snapshot | NOT_NULL | YAML `provider`; no Gold column |
| `pharmacology` | pharmacological parent | keep | `effective_class` | target | 1 | BioETL resolution, ADR-067 | missing class stays unset | `effective_class` |
| `family` | family and subfamily | keep | `effective_subclasses` | target | 0..n | IUPHAR family catalog | EMPTY when unresolved | `effective_subclasses` |
| `function` | molecular function | split from catalysis | `target_xref_go_function` | component | 0..n | GO MF cross-ref | unknown sentinel | `target_xref_go_function` |
| `catalysis` | catalytic status | split | `ec_assignment_status` + EC numbers | component | 1 + 0..n | EC registry, UniProt | `unknown` distinct from empty | `ec_assignment_status`, `ec_evidence`, `target_ec_numbers` |
| `role` | component role | keep | `target_subgroup` | component | 0..1 | reviewed complex composition | NULL; subgroup optional | `target_subgroup` |
| `gating` | activation mechanism | keep | logical `gating_mechanism` | target | 0..1 | IUPHAR gating annotation | NULL when not an ion channel | no dedicated column; do not reuse `effective_subclasses` |
| `process` | context | keep | `target_xref_go_process` | target | 0..n | GO BP cross-ref | EMPTY or unknown | `target_xref_go_process` |
| `location` | context | keep | `target_xref_go_component` | target | 0..n | GO CC cross-ref | EMPTY or unknown | `target_xref_go_component` |
| `provenance` | observation context | keep | evidence envelope | assignment | 1 | source, layer, version, review | NOT_NULL for a stored assignment | `effective_source`, `decision_status`, `classification_evidence_refs` |

The earlier draft names `target_function`, `catalytic_status`, `component_role`, `gating_mechanism`, `biological_process_refs` and `subcellular_location_refs` are logical keys. They are not new physical columns. Reusing an existing column for a different semantic remains a review failure.

### Lifecycle, versioning and conflict

Priority: official IUPHAR (`iuphar_*`) > local curated (`local_*`) > effective (`effective_*`). Contradiction between official and local creates `CONFLICT_HOLD` and preserves the previous effective value, following ADR-067. Lifecycle stages are reference capture, local review, effective resolution, conflict hold and later correction. Every assignment carries provenance. `target_subgroup` stays optional. Previous records remain readable through the versioned Target and Composite contracts. Writers of later L3B tasks must apply the mapping without rewriting history.

### Layer boundaries

| Concern | Layer |
| --- | --- |
| Axis definitions, cardinality, conflict rules | Domain: `target_classification_contract`, `target_classification_features`, `target_family_subclass_catalog` |
| Provenance envelope, version resolution | Application: `target_classification_*` helpers |
| Persistence of a new physical column | Infrastructure, only when a consumer proves need |
| Writer wiring and contract pairing | Composition |
| Read model, runbook, ADR, RF-211 inventory | Interfaces/Docs |

No new field is introduced without checking the existing `effective_*` representation and downstream consumer impact per ADR-067.

## Consequences

- Catalytic receptors keep both activity and pharmacological parent.
- Role in a complex never substitutes the official class.
- Reusing an existing column for a new semantic is a review failure.
- Compatibility: old rows remain valid; logical axes stay additive and nullable or reference-based.
- RF-212 (#14659) and RF-213 (#14660) receive the ten axes and these relation types: `family_contains_subfamily`, `catalytic_status_binds_ec_reaction`, `role_does_not_replace_parent`, `context_splits_process_location_observation`, `provenance_binds_assignment`.

## Alternatives rejected

- Single flat `target_subclass` for all axes: loses provenance and mixes family with role.
- Immediate addition of 10 physical columns: creates migration debt before a consumer exists.
- Overwriting `iuphar_*` with local values: destroys official replay.
- Treating a missing Gold v13 table as a successful row-for-row comparison.

## Verification

Worked examples, with stored review values and no approved Gold relabel:

- TRPM7 `CHEMBL1250412` / `Q96QT4` / IUPHAR `499`: parent Ion Channel; GtoPdb families TRP (`vgic`) and ChaK (`enzyme`); Gold review status `requires_review`. Channel and kinase stay context. The parent does not change.
- Regulatory subunit PPP1R10 `CHEMBL5725163` / `Q96QC0`: review decision `HOLD_SCREEN`. The subunit role does not replace an official class.
- Endogenous ligand IL5 `CHEMBL1169600` / `P05113`: parent Other Protein Target; Gold status `unassigned`. The cytokine identity does not become a new parent.
- Multifunction protein HSD3B1 `CHEMBL1958` / `P14060`: parent Enzyme; EC `1.1.1.145`, `1.1.1.270`, `1.1.1.210`, `5.3.3.1`. Several functions keep one parent.
- Catalytic receptor Venus kinase receptor 2 `CHEMBL5169215` / `D5JEH1`: parent Receptor. Kinase activity and the receptor parent stay together.

Positive scenario: a catalytic receptor keeps activity and pharmacological parent. Negative scenario: a complex role does not replace the official class, and a reused column semantic is rejected.

Gold v13 pins: 9,142 targets, Delta ID `1ae0e175-045e-418f-b537-e6623be4aabb`, version 13, ID SHA-256 `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf`. The live Delta table and pinned parquet are absent from this checkout. The comparison status is `BLOCKED`, `compared_rows` is 0, and `row_for_row_equal` is unset. This slice writes no Gold or Silver rows, so stored results are unchanged because no writer ran. That is not a completed 9,142-row equality proof.

## Approval

Owner decision recorded here; affected contracts listed above; backward-compatibility path is additive nullable references. Data changes are excluded from #14658.
