# RF-211 inventory ADR-068

Issue: #14658. ADR: ADR-068.
Новые физические столбцы: 0. Записи Gold/Silver: 0. accepted_gain: 0.

## Gold v13

- Delta ID: `1ae0e175-045e-418f-b537-e6623be4aabb`
- Version: 13
- Rows: 9142
- ID SHA-256: `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf`
- Comparison: BLOCKED
- compared_rows: 0
- row_for_row_equal: None
- Reason: Tracked inventory only. A separate live comparison is required.

## Parents

Receptor, Ion Channel, Enzyme, Transporter, Other Protein Target

## Axes

| Axis | Plan feature | Existing field | Absence |
| --- | --- | --- | --- |
| provider | source_identity | configs/entities/chembl/target.yaml provider; no Gold column named provider | NOT_NULL |
| pharmacology | pharmacological_parent | effective_class | missing class stays distinct from Other Protein Target |
| family | family | effective_subclasses; subfamily stays a child label of family | EMPTY when unresolved |
| function | molecular_function | target_xref_go_function | unknown sentinel; distinct from proven absence |
| catalysis | catalytic_status | ec_assignment_status, ec_evidence, target_ec_numbers | unknown is distinct from an empty EC list |
| role | component_role | logical component_role_ref only, preserve historical target_subgroup | unknown without an applicable reviewed reference |
| gating | activation_mechanism | no dedicated Gold column; do not reuse effective_subclasses | NULL when not an ion channel |
| process | context | target_xref_go_process | EMPTY or unknown sentinel |
| location | context | target_xref_go_component | EMPTY or unknown sentinel |
| provenance | observation_context | effective_source, decision_status, classification_evidence_refs | NOT_NULL for a stored assignment |

## Examples

- trpm7: `CHEMBL1250412` parent `Ion Channel` from `reports/evidence/target-gold-v13/rf003b-review.csv`; approved_gold=false
- regulatory_subunit: `CHEMBL5725163` parent `` from `reports/evidence/target-gold-v13/rf002c-review.csv`; approved_gold=false
- endogenous_ligand: `CHEMBL1169600` parent `Other Protein Target` from `reports/evidence/target-gold-v13/rf001b-review.csv`; approved_gold=false
- multifunction_protein: `CHEMBL1958` parent `Enzyme` from `reports/evidence/target-gold-v13/rf001a-review.csv`; approved_gold=false
- catalytic_receptor: `CHEMBL5169215` parent `Receptor` from `reports/evidence/target-gold-v13/rf003b-review.csv`; approved_gold=false

## Handoff

Оси и типы связей передаются в #14659 и #14660. Словарь и стабильные ID в этом срезе не вводятся.
