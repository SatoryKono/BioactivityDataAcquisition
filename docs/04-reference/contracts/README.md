______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-09-25'

______________________________________________________________________

# Contracts Registry

BioETL deliberately splits contract ownership by surface:

- Silver/runtime structural schemas use `src/bioetl/domain/schemas/` Pandera
  `DataFrameModel` classes plus `configs/entities/**` field composition.
- Gold validation contracts use `src/bioetl/domain/contracts/gold/**`.
- DQ/data-contract routing uses `configs/contracts/**`.

JSON-экспорты в `docs/04-reference/contracts/gold/*.json` являются
сгенерированными артефактами Gold-контрактов для публикации и обзора.

Текущий published contract pack должен оставаться согласованным с live code и
config surfaces:

- Silver/runtime schemas: `src/bioetl/domain/schemas/` (Pandera
  `DataFrameModel` contracts)
- Gold domain contracts: `src/bioetl/domain/contracts/gold/`
- Contract configs: `configs/contracts/**`
- Control-plane domain models and ports:
  `src/bioetl/domain/control_plane/`,
  `src/bioetl/domain/ports/control_plane/`

## Published Contract Surfaces

Этот registry является published index для contract surfaces в
`docs/04-reference/contracts/`.

Для верхнеуровневой навигации по всему reference-разделу используйте
[`../index.md`](../index.md).

- **Gold contracts**:
  generated JSON under `docs/04-reference/contracts/gold/*.json`
- **Data Quality contracts**:
  [`dq-contracts.md`](dq-contracts.md) — canonical DQ contract pack backed by
  `configs/contracts/**`
- **Current data contract inventory**:
  [`data-contracts-current.md`](data-contracts-current.md) — current 27-contract
  YAML inventory and runtime contract chain
- **Control-plane contract**:
  [`run-manifest-ledger.md`](run-manifest-ledger.md) — published contract for
  `RunManifest` / `RunLedger`
- **Agent lifecycle evidence contract**:
  [`proof-or-stop-evidence.md`](proof-or-stop-evidence.md) — source-bound
  closeout claims, receipts, trust tiers, and staged enforcement governed by
  [`ADR-056`](../../02-architecture/decisions/ADR-056-proof-or-stop-lifecycle-control.md)

Control-plane контракты `RunManifest` / `RunLedger` документируются отдельно в
[`run-manifest-ledger.md`](run-manifest-ledger.md). Для них текущим source of
truth являются доменные модели и порты в:

- `src/bioetl/domain/control_plane/`
- `src/bioetl/domain/ports/control_plane/`

## Target contract versions

The default registry lookup reads `entries.identity`. An explicit prepared
lookup reads `entries.prepared_versions` and requires `inactive`. The
publication catalog reads `inactive_versions` and reports these exact
non-default descriptors as `experimental`. For versions present in both
views, the identity hashes and DQ metadata agree. These views serve separate
consumers and neither grants write admission.

The current ChEMBL Target configuration selects `enrich` and `3.7.0`.
The paired Composite configuration resolves to Gold `1.7.0`. Historical
readers and rehearsals select their explicit versions and use the matching
published artifact. The default registry and DQ lookups still resolve to
ChEMBL Target `3.0.0` and Composite Target `1.1.0`.

| Contract | Version | Registry view and consumer | Schema SHA-256 prefix | Published schema |
| --- | --- | --- | --- | --- |
| `chembl.target` | `3.0.0` | Active default and default DQ | `89e905a362dd` | [V3.0](gold/chembl_target_v3.0.json) |
| `chembl.target` | `3.1.0` | Supported in the default entry, explicit enrich reader | `1f61df01d647` | [V3.1](gold/chembl_target_v3.1.json) |
| `chembl.target` | `3.2.0` | Supported in the default entry, explicit detail reader | `8339d5b21931` | [V3.2](gold/chembl_target_v3.2.json) |
| `chembl.target` | `3.3.0` | Experimental catalog, explicit detail and rehearsal | `3d99dbeb624b` | [V3.3](gold/chembl_target_v3.3.json) |
| `chembl.target` | `3.4.0` | Prepared selector and experimental catalog, isolated V34 | `0d75bb3a7289` | [V3.4](gold/chembl_target_v3.4.json) |
| `chembl.target` | `3.5.0` | Prepared selector and experimental catalog, historical EC contract | `4054febb375e` | [V3.5](gold/chembl_target_v3.5.json) |
| `chembl.target` | `3.6.0` | Prepared selector and experimental catalog, isolated V36 | `4f04e9122686` | [V3.6](gold/chembl_target_v3.6.json) |
| `chembl.target` | `3.7.0` | Prepared selector and experimental catalog, current configured writer | `8affb6e9b016` | [V3.7](gold/chembl_target_v3.7.json) |
| `composite.target` | `1.1.0` | Active default and default DQ | `42a1787e7c5b` | [V1.1](gold/composite_target_v1.1.json) |
| `composite.target` | `1.2.0` | Prepared selector and experimental catalog, isolated four-table rehearsal | `d9f9c4c7b76e` | [V1.2](gold/composite_target_v1.2.json) |
| `composite.target` | `1.3.0` | Prepared selector and experimental catalog, historical scalar contract | `a3e79ddee290` | [V1.3](gold/composite_target_v1.3.json) |
| `composite.target` | `1.4.0` | Prepared selector and experimental catalog, historical working subclass | `180ff993f959` | [V1.4](gold/composite_target_v1.4.json) |
| `composite.target` | `1.5.0` | Prepared selector and experimental catalog, historical EC contract | `1b107847d876` | [V1.5](gold/composite_target_v1.5.json) |
| `composite.target` | `1.6.0` | Prepared selector and experimental catalog, isolated V36 companion | `54fbe0bfc7f8` | [V1.6](gold/composite_target_v1.6.json) |
| `composite.target` | `1.7.0` | Prepared selector and experimental catalog, current configured writer | `adea6b00a152` | [V1.7](gold/composite_target_v1.7.json) |

The V3.1 and V3.2 schema hashes are published in their JSON files and verified
against the selected runtime schemas. They have no separate per-version hash
in the default registry entry. The V3.1 normalization metadata correction
binds the original JSON by SHA-256 and records the runtime profile hash.
The V3.1 JSON bytes and both historical schemas are preserved.
[Generated V3.1 erratum](gold/errata/chembl_target_v3.1.json)

The current Gold schemas require the effective subclass marker `1.1.0`.
The field retains its Pandera and Delta nullability metadata. The Pandera row
check and the published JSON constant reject missing, null or different marker
values. Historical V36 uses the separate `enzyme_subclass_projection_version`
marker `2.0.0`. Composite Gold 1.7.0 validates the reviewed component against
the persisted, source-bound EC evidence when raw source columns are removed
by projection. The physical schemas and their hashes remain unchanged.

## Supported Inspection Surface Pack

Для supported control-plane inspection surface published documentation MUST
оставаться связанной как единый feature-rollout pack:

- contract:
  [`run-manifest-ledger.md`](run-manifest-ledger.md)
- CLI reference:
  [`../cli.md`](../cli.md)
- mandatory runbook:
  [`../../05-operations/runbooks/run-manifest-inspection.md`](../../05-operations/runbooks/run-manifest-inspection.md)
- governing ADRs:
  [`ADR-044`](../../02-architecture/decisions/ADR-044-run-manifest-ledger-control-plane.md),
  [`ADR-045`](../../02-architecture/decisions/ADR-045-dq-contract-system.md)

Этот pack относится к published documentation surface и не должен
трактоваться как internal-only traceability artifact, пока inspection CLI и
runbook остаются supported.

Правило синхронизации:

- изменения Silver/runtime schemas выполняются в `src/bioetl/domain/schemas/`
  и связанных `configs/entities/**`;
- изменения Gold schemas выполняются в `src/bioetl/domain/contracts/gold/`;
- после изменения Gold contracts необходимо перегенерировать exported JSON;
- parity-check между Gold contract code и exported JSON не должен допускать
  расхождений по `name/type/nullable/description`.

## Published Surface Hygiene

**Forbidden artifacts in active published tree**:

- Backup files (например, `*.backup-*`, `*.bak`) запрещены в `docs/04-reference/contracts/`
- Все backup artifacts должны храниться в `docs/99-archive/`
- Published contract surface должен содержать только активные, утверждённые контракты

Эта политика предотвращает неоднозначность и риск случайной публикации/ссылок на устаревшие артефакты.

Для test-facing drift baselines Gold layer теперь использует отдельный bounded
snapshot registry:

- `tests/fixtures/golden/gold/schema_registry.v1.json`
- `tests/contract/test_gold_schema_snapshot_registry.py`
- `tests/contract/test_gold_dq_golden_snapshots.py`

Этот registry не заменяет published JSON exports; он фиксирует canonical local
baseline для schema drift и bounded DQ-sensitive output bundles.

Repo-only planning or audit artifacts under `docs/plans/**`, `docs/reports/**`,
and `docs/99-archive/**` MAY be cited as supporting context, but they are not
part of the published contract surface.

Обновление выполняется через unified script entry point:

```bash
python -m scripts.schema generate-contracts
```
