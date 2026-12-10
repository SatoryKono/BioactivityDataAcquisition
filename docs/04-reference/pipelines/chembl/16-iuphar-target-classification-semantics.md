______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P1
Last verified: '2026-11-28'

______________________________________________________________________

# IUPHAR Target Classification Semantics (RF-001)

Contract/baseline for [#13309](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13309)
under epic [#13308](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13308).
This page records vocabulary and decision boundaries. It does **not** admit
biological accuracy, migrate V30 tables, or rewrite historical results.

Canonical machine sources:

- `src/iuphar_target_class/semantics.py` (`rf001-2026-11-23`)
- `data/iuphar_target_class/rf001/baseline_manifest.json`
- `src/bioetl/domain/config/target_classification.py`
- `src/iuphar_target_class/policy.py` → `rf001_semantics`
- `configs/entities/chembl/target.yaml` (standalone)
- `configs/composites/target.yaml` (enriched composite)

## Field dictionary

| Field / prefix | Layer | Meaning |
| --- | --- | --- |
| `target_type` | ChEMBL object | Provider object type (`SINGLE PROTEIN`, …). Never an IUPHAR class. |
| `iuphar_*` | Reference / direct | Snapshot identity and approved type/family mapping outputs. |
| `local_*` | Local rules | EC / annotation / prediction rules. Must not be copied into `iuphar_*`. |
| `effective_*`, `decision_status` | Final + provenance | Resolution-table outcome and its source (`iuphar_normalized`, `local_rule`, `none`). |
| `legacy_iuphar_class` | Legacy comparison | Historical M/Excel value for comparison only. |

Nine additive V31 business columns (enrich only): see
`TARGET_CLASSIFICATION_FIELDS` in `src/bioetl/domain/config/target_classification.py`
and [chembl_target_v3.1.json](../../contracts/gold/chembl_target_v3.1.json).

## Statuses

- **Match:** `matched`, `ambiguous`, `identity_conflict`, `insufficient_input`,
  `source_unavailable`, `not_found`, `contract_error`.
- **Annotation:** `available`, `partial`, `unmapped_type`, `conflicting`,
  `not_available`.
- **Local:** `supported`, `not_supported`, `candidate_only`, `conflicting`.
- **Decision:** `resolved`, `requires_review`, `unresolved`.
- **Completeness:** `family_only`, `admission_complete`, `complete`, `incomplete`.
- **Uncertainty tokens:** `unknown` / `partial` / `ambiguous` / `conflict` stay
  explicit; do not collapse them into a class.

`source_unavailable` means required snapshot sources are incomplete.
`not_found` means the snapshot is complete and searchable channels yield no hit.
They remain distinct.

## Capability matrix

| Surface | Priority | Full features | Notes |
| --- | --- | --- | --- |
| `composite_target` | 1 | After dependency joins | UniProt protein, idmapping accession, L1–L5 protein-class summary. |
| standalone `chembl_target` | 2 | No | Seed fields only; early classification cannot use post-join features. |

Ordinary runs use the RF-008 accepted profile in `enrich` mode. The match count
measures IUPHAR identifier coverage.
`biological_accuracy_accepted` stays `false` unless independently proven.

## Extended classification: release contract

Epic #13513 and task #13528 specify R1–R6 for an extended release. Individual
components are being implemented independently; their presence is not proof of
end-to-end qualification, migration, or activation. T01–T80 require actual
execution evidence rather than an inferred result from issue status.

Standalone `chembl_target`, workflows and post-join `composite_target` share
the `chembl_target` configuration. It selects `enrich`, table contract `3.1.0`,
and `configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json`.
Historical replay restores the original profile, receipt and snapshot pins.
The v2 profile assigns `Transporters.SLC superfamily of solute carriers`
when an eligible single protein has no effective class after v1 and its
preferred name contains `exchanger` (case-insensitive).

The active `hgnc-uniprot-reviewed-target-class-v3` policy runs the complete
v2 decision first. For unresolved single proteins it checks the primary ChEMBL
component ID, accession and taxon. Molecular function, cellular component and
biological process terms keep their GO identifiers and aspects. The primary
gene symbol comes from the same component. A local assignment requires a
qualified rule for that exact protein and a matching fingerprint of its input
features. The resulting evidence records the rule, its source and the observed
features. Conflicting primary identities remain available for review. The accepted
registry contains 323 approvals. RF-008 reproduced all 99 bounded reference
cases, including a representative of each of the 23 rules and six held cases.

`matching.py` implements extended direct/text resolution under
`EXTENDED_POLICY_VERSION` (R1–R3 on EX-003 reference interfaces): stable-ID AND/OR,
gene-only without a second ID, and synonym-only when the EC gate allows it and no
other option remains. `evidence_origins` are value-scoped
`(match_method, value, origin_group)` triples: same origin is OR'd as one evidence
unit, distinct origins stay independent (AND), and same-origin text must not
AND-narrow a strong multi-set. Legacy policy still fails closed for isolated
extended inputs. The legacy ranked text path still requires gene-ID or gene-symbol
corroboration for a synonym and is not the R3 fallback. Channel definitions do
not establish end-to-end provider bindings or full R1–R6 qualification.

### Planned R1–R6

1. **R1 — direct identifiers.** Add direct matching for `HGNC_NAME` (a verified
   human approved HGNC symbol, not an HGNC full name or ID), `ensembl_gene` and
   `entrez_gene`. Keep their namespaces distinct from each other and from the
   existing IUPHAR ID, HGNC ID and primary UniProt channels. Do not infer a
   namespace, species or component from adjacent values.
2. **R2 — gene name.** In the absence of a stronger admissible decision, accept
   a single compatible `gene_name` candidate without a second identifier or
   manual confirmation. Gene name text is neither a stable ID nor automatically
   an approved HGNC symbol; do not apply R3's EC gate to it.
3. **R3 — synonym.** Use a synonym when there is no valid EC and require
   corroboration by an identifier or gene symbol. If no other matching options
   exist, a synonym may be used without corroboration. Lack of corroboration
   alone does not imply `requires_review`; ambiguity, conflicts and scope still
   matter. This exception does not permit bypassing the valid-EC gate.
4. **R4 — reference relationships.** Use accepted `_IUPHAR_target.csv` and
   `_IUPHAR_family.csv` relationships for missing or multiple candidates and
   incomplete annotation. Preserve unresolved alternatives in the candidate
   ledger; do not delete them to manufacture uniqueness. Partial consensus
   must not manufacture a matched identity or a provider annotation.
5. **R5 — family pair.** `iuphar_family_name` and `iuphar_family_id` are an
   atomic scalar pair: do not publish one without its corresponding other.
   Incomparable families default to null rather than an arbitrary choice;
   a synthetic local family key is not an official family ID.
6. **R6 — type pair.** `iuphar_type_name` and `iuphar_type_index` are an atomic
   scalar pair. `iuphar_type_index` is a local string index, not a universal
   official code or unique lookup key. Do not substitute a family type for a
   target-specific type without an explicit rule.

Identity, family, type and `effective_class` are separate outcomes: a decision
in one does not imply completion or uniqueness in the others. Preserve string
IDs, including leading zeros, and null semantics. Apply accepted species,
entity/component and source-coverage scopes; the ordinary cohort remains
`SINGLE PROTEIN`, and one component must not identify an entire complex.
Scoped exclusions, missing sources and resource limits cannot be flattened into
an unconditional `not_found` or truncated `matched`. Evaluate independent
stable channels together: alternatives within a group are OR, mandatory
independent groups are AND; disjoint hits are `identity_conflict`, while a
no-hit channel alone is not a conflict. These release requirements are not a
claim of current provider coverage or broad biological accuracy.

The standalone `3.3.0` selector contains 24 classification fields: the nine
`3.1.0` fields, the 11 `3.2.0` detail fields, and the four R5/R6 scalars.
Composite Gold `1.2.0` selects 13: the nine `1.1.0` fields and the four
scalars, not the standalone detail fields. Both versions are prepared in the
contract registry but inactive for this release; the active configurations are
not evidence of their activation. Qualification, migration and activation
require their own evidence; no thresholds, approvals or actual table contents
are implied by this page.

## Владельцы и поддержка проекций V34–V37

Номера в таблице относятся к физическим контрактам ChEMBL Target и Composite
Gold. Они выбирают поля и правила их формирования. Версия
`classification_schema_version` внутри профиля имеет отдельный смысл.

| ChEMBL / Composite Gold | Владелец проекции | Подтверждённые потребители и область поддержки |
| --- | --- | --- |
| 3.4.0 / 1.4.0 | `detail_projection.py` и `subclass_projection.py` в адаптере IUPHAR | Добавляет рабочий подкласс, подгруппу, статус и evidence. Standalone V31 → V34 поддержан для изолированной репетиции из закреплённых исторических YAML. Для Composite подтверждены версия полей и тестовые маршруты. Live-допуск отложен. |
| 3.5.0 / 1.5.0 | Общая проекция подкласса и `ec_projection.py` | Подготовленный контракт независимой EC-аннотации. Тесты читают данные из standalone и Composite Delta и сверяют выгрузки. Активный конфиг записи выбирает V37. |
| 3.6.0 / 1.6.0 | Общая EC-проекция и историческая ветка `effective_enzyme_projection.py` | Отдельная ветка квалификации с привязкой Silver/Gold и проверяемым evidence формы фермента. Контрольные тесты читают сохранённую проекцию. Запись другого контракта в эти пути требует физического отката. |
| 3.7.0 / 1.7.0 | Общие detail, subclass и EC-проекции адаптера и правила `target_classification_values.py` и `target_effective_subclass.py` из domain | Текущий конфиг записи standalone и Composite. По [#14011][v37-qualification] подтверждены свежие таблицы, их exact replay и XLSX. Эксплуатационный cutover ведётся в [#14025][v37-cutover]. |

Адаптер выбирает набор полей по контракту. В V36 исторический EC-выбор учитывает результат проверки evidence формы. В V37
адаптер формирует доказательства семейства и EC, затем применяет доменные правила
разделения родительского класса и окончательного подкласса. Это сохраняет
отдельную трактовку пустого EC, конфликтов источников и неприменимых меток в
данных каждого поколения. [Селектор и порядок проекций][projection-adapter].

Граф этих пяти модулей ацикличен. Адаптер вызывает четыре проекции, а слой
исторического выбора фермента обращается к общей EC-проекции. Детализация,
подклассы и EC используются в действующем V37. Разделение реализации по историческим
номерам добавило бы ещё один уровень маршрутизации. В #14017 зафиксирована
существующая граница. Файлы, подписи вызовов и сериализация всех
четырёх версий сохранены. [Версионные правила EC][projection-ec-routing].

См. [обычный и исторический порядок работы с таблицами][projection-runbook],
[закрепление V31 → V34][projection-v34] и [тест физических таблиц и
выгрузок][projection-readback].

[v37-qualification]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14011
[v37-cutover]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14025
[projection-adapter]: ../../../../src/bioetl/infrastructure/adapters/iuphar/adapter.py
[projection-ec-routing]: ../../../../src/bioetl/infrastructure/adapters/iuphar/effective_enzyme_projection.py
[projection-runbook]: ../../../05-operations/runbooks/iuphar-target-classification.md
[projection-v34]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14012
[projection-readback]: ../../../../tests/integration/composite/test_target_ec_axis_readback.py

## Paths, missing markers, legacy Other

- Canonical path direction is **root → leaf** (`root_to_leaf`).
- `leaf_to_root` is migration/comparison text only and does not choose a class.
- Multi-parent paths are retained; graph defects do not invent a class from a
  cut path. `Table.Distinct`-style collapse is not an identity decision.
- **RF-005 (#13313):** repeated family IDs with the same payload **union**
  parent sets (order-independent). Conflicting payloads stay a graph defect.
  `iuphar_subclass` comes only from the approved type/family dictionary and
  does **not** elevate `annotation_capability` above `family_only`.
  `local:` / `synthetic:` / `legacy:` IDs stay outside the official numeric
  family graph. Coverage matrix:
  `data/iuphar_target_class/rf005/coverage_matrix.json`.
- Missing markers currently: `#n/a`, `N/A`, `n/a`, `""`, plus null and
  whitespace-only. `missing_markers_version` remains unset (`не утверждено`).
- **Other Protein Target** is allowed only from an approved direct/family
  mapping, an explicit local rule, or as a legacy comparison value. It is
  forbidden as a default for unmapped/unknown/ambiguous rows or from L1/L2
  prediction alone.

## Versioning / profile change rules

| Surface | RF-001 historical baseline | Change rule |
| --- | --- | --- |
| `rules_version` | `local-rules-2026.11.23` | New rules → new version; `plan-v1-r9` is the dictionary plan pin; `plan-v1-r8` stays on historical runs |
| `normalization_version` | unset | Approving missing markers publishes a new version |
| `classification_schema_version` (profile) | `3.1.0` when shadow/enrich enabled | Adapter field; not the same as table contract |
| table / business contract | off/shadow → V30 / `3.0.0`; enrich → V31 / `3.1.0` | Nine additive columns only after enrich admission |
| originals | stage-0 + acceptance artifacts | Preserve; recompute as a separate run |

## Baseline manifest

`data/iuphar_target_class/rf001/baseline_manifest.json`
pins **immutable** stage-0 / acceptance / upstream hashes under
`pinned_artifacts`. Live configs, docs, and source contracts are listed under
`mutable_surfaces` (path + role only) so comment-level edits do not invalidate
the RF-001 baseline. Excel/M caches outside the repository stay `not_pinned`.
Audit control counts from epic #13308 are observations only.

## Audit counterexamples (manual)

1. Local output must not appear in `iuphar_*`.
2. Multi-parent hierarchy must not lose parents.
3. Unmapped/unknown must not become false Other.
4. `Table.Distinct`-style selection must not hide ambiguity.
5. Matched counts ≠ `biological_accuracy_accepted`.

## Incremental T01–T80 engineering evidence (#13518)

The EX-006 passport in
`tests/unit/iuphar_target_class/test_ex006_remainder_passport.py` maps named
pytest nodes to its engineering criteria. In
`tests/unit/iuphar_target_class/test_extended_text_matching.py`, the named
tests `test_t01_*` through `test_t35_*`, plus `test_t52_*`, `test_t61_*`,
`test_t74_*`, `test_t75_*` and `test_t80_*`, provide direct fixture-level
evidence for their named behaviors. Each name resolves to a distinct node;
the full node IDs can be listed with `pytest --collect-only` for that file.

Additional named evidence is in `test_extended_identity_inputs.py` (T11,
T27/T34/T35, T64/T66, T73/T80) and
`test_ex008_serialization_remainders.py` (T55, T64, T65, T70), both under
`tests/unit/iuphar_target_class/`. These names do not establish the complete
original criterion.

The EX-012 execution evidence also associates T39/T78 with two nodes in
`tests/contract/test_iuphar_extended_contracts.py`:
`test_partial_annotation_requires_a_matched_target` checks that a partial
annotation requires a target ID, and
`test_reference_projection_accepts_reference_and_rejects_invented_pair`
checks reference projection and rejects an invented pair. Both use synthetic
fixtures. Running those two nodes on main `a871c29795a2` produced three passing
cases; this is bounded engineering evidence, not a source-backed acceptance
or proof of either complete original criterion. Other T-ID mappings and
execution evidence remain incomplete.

For **every** T-ID, the original matrix oracle, independent biological
acceptance and final profile qualification remain NOT_PROVEN. Test names,
historical passport labels and passing synthetic fixtures cannot establish
those claims. The repository now contains an owner-authored T01–T80 baseline
at `docs/01-requirements/traceability/bioetl_iuphar_test_traceability_v3_1.csv`
(SHA-256 `5399328574dfe50db0aa126f937652f6325de1ce1344456868d7b4862ae10f6a`).
It records grouped scenario descriptions, not an individual oracle for each
T-ID, and does not match the previously specified original SHA-256
`74c950bbba97eeb29b5e3ec8aa360c2e5a39c5bdc445e7f5c1b83f91d7dee43d`.
Its presence does not establish the original file's contents or absence
elsewhere, nor does it constitute qualification or acceptance.

## Related

- Runbook: [iuphar-target-classification.md](../../../05-operations/runbooks/iuphar-target-classification.md)
- Target pipeline spec: [04-target-spec.md](04-target-spec.md)
