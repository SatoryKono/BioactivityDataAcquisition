Version: 1.0.0
Status: active
Class: internal-published
Owner: BioETL Team
Related: ADR-067, #14651

# TC-RF-203 acceptance scenarios

Executable checks live in
`tests/unit/iuphar_target_class/test_target_classification_correction.py`.
The authority matrix is
`bioetl.domain.normalization.target_classification_correction`.

## Positive

| ID | Profile | Operation | Expectation | Execution layer |
| --- | --- | --- | --- | --- |
| P1 | L2D | `FILL_MISSING` | Apply when previous assignment empty and write admission present | Domain matrix |
| P2 | L3A | `CORRECT_PARENT` | Apply when previous set matches, subclasses compatible, all four roles approve, independent conclusion present | Domain matrix |
| P3 | L3A | `CORRECT_SUBCLASS` | Apply when parent unchanged and subclass set changes under required approvals | Domain matrix |
| P4 | L3A | `ANNOTATE_ROLE` | Apply annotation-only without class change | Domain matrix |

## Negative

| ID | Profile | Operation | Expectation | Execution layer |
| --- | --- | --- | --- | --- |
| N1 | L2D | `CORRECT_PARENT` | Refuse; zero L2D corrections of existing classes | Domain matrix |
| N2 | L3A | `CORRECT_PARENT` | Refuse stale replay without supersession | Domain matrix |
| N3 | L3A | `CORRECT_PARENT` | Refuse supersession cycle | Domain matrix |
| N4 | L3A | `CORRECT_PARENT` | Refuse missing owner approval | Domain matrix |
| N5 | any | any | Refuse mutation of official IUPHAR fields | Domain matrix + official field guard |
| N6 | L3A | `CORRECT_PARENT` | `CONFLICT_HOLD` when parent change and subclass set are incompatible as an atomic unit | Domain matrix |
| N7 | L2D/L3A | unknown | Refuse unknown operation | Domain matrix |
| N8 | L3A | `CORRECT_PARENT` | Refuse when `review_status` is `HOLD` or `REJECT` | Domain matrix |

## Category control (28 of 67)

| Control | Expectation |
| --- | --- |
| Category code | `OFFICIAL_PARENT_MISMATCH` |
| Cohort sizes | 67 parent-change proposals; 28 official-parent mismatches |
| Cohort digest | `a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9` |
| Official fields | Unchanged under every local verdict |
| Subject review | #14652; ID list import gated on #14650 appendix A |
