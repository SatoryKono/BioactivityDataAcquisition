______________________________________________________________________

Version: 6.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-12-04'

______________________________________________________________________

# CLI Reference

BioETL command-line interface (CLI) - основной способ взаимодействия с системой.
Построен на фреймворке **Click** для стабильности и расширяемости.

**Версия:** 6.1.0 (`bioetl --version`)
**Дата обновления:** 2026-09-03
**Статус покрытия:** published command and operator surface

> **Boundary:** this page is the CLI command reference (what commands exist and their options).
> It does NOT own execution workflows, runtime control flow, or declarative workflow inventory.
> For execution workflows and runtime control flow, see [Running Pipelines](../03-guides/running-pipelines.md).
> For declarative workflow inventory, see [Workflow Catalog](workflow-catalog.md).

______________________________________________________________________

## Запуск CLI

```bash
# Рекомендуемый способ (после установки)
bioetl <command> [options]

# Во время разработки с uv
uv run python -m bioetl <command> [options]

# Или через активированное virtualenv
python -m bioetl <command> [options]
```

Для справки по любой команде добавьте `--help`:

```bash
bioetl --help
bioetl run --help
bioetl --version
```

______________________________________________________________________

## Команды

### `workflow` — Декларативные workflow DAG

Bounded Phase1 surface для workflow YAML из `configs/workflows/`.

**Синтаксис:**

```bash
bioetl workflow run <NAME> [OPTIONS]
bioetl workflow status <NAME> [OPTIONS]
```

**Подкоманды:**

| Подкоманда | Назначение |
| --- | --- |
| `run` | Последовательно выполняет declarative workflow через workflow manifest / ledger / execution-state control plane |
| `status` | Показывает durable workflow status when persisted state exists, otherwise falls back to bounded topology |

#### `workflow run` — Выполнить declarative workflow

**Опции:**

| Опция | Описание |
| --- | --- |
| `--dry-run` | Включить dry-run для pipeline steps |
| `--only-steps a,b` | Выполнить только указанные шаги и их обязательные зависимости |
| `--run-type` | Override для `incremental`, `backfill`, `rebuild` |
| `--start-offset` | Override для `start_offset` у pipeline steps |
| `--reconciliation-mode` | Override reconciliation mode у pipeline steps: `complete-reference` (default) или `selected-snapshot`. `complete-reference` подтверждает полноту reference-данных по evidence. Полное соответствие внешних ключей дополнительно требует `require_closed_cohort`: несовпавшие source-строки блокируют мутацию. Без закрытой когорты доказанно полный reference выполняет guarded deletion или Gold expiry несопоставленных строк, а reference со статусом `unproven` блокирует мутацию и сохраняет просмотренные строки. Независимо заданный limit/offset без явной закрытой reference-когорты отклоняется до destructive execution. `selected-snapshot` сверяет текущие строки выбранных producer run ID с закреплённой Delta-версией reference producer. Пропущенный ключ означает отсутствие в этом bounded snapshot. Режим выполняет scoped deletion или Gold expiry non-null FK строк выбранного source scope, в том числе всех таких строк при пустом закреплённом снимке; строки с NULL или blank FK, а также unrelated и history строки, сохраняются, и `reference_completeness` остаётся `unproven`. Пример: `--reconciliation-mode selected-snapshot` |
| `--limit` | Override для `limit` у pipeline steps |
| `--input-csv` | Override для CSV filter input у pipeline steps |
| `--filter-column` | Override для CSV filter column у pipeline steps |
| `--filter-field` | Override для source filter field у pipeline steps |
| `--vacuum-after-run` | Override VACUUM execution for pipeline steps |
| `--vacuum-retention-days` | Override VACUUM retention for pipeline steps |
| `--log-level` | Override log level for pipeline steps |
| `--ignore-yaml-filter` | Игнорировать YAML filter defaults у pipeline steps |
| `--skip-gold` | Пропустить Gold writes у pipeline steps |
| `--execution-context` | Override execution context у pipeline steps |
| `--use-cached-bronze / --no-cached-bronze` | Override Bronze cache usage у pipeline steps |
| `--cached-bronze-path` | Явный Bronze cache path у pipeline steps |
| `--cached-bronze-date` | Bronze cache date filter у pipeline steps |
| `--exact-replay / --no-exact-replay` | Override strict exact replay request у pipeline steps |
| `--required-persistence-profile <profile>` | Per-run override for the control-plane persistence profile (`degraded_observable`, `replay_ready`, `forensic_grade`) |
| `--no-control-plane-archive` | Skip local control-plane archive pack after successful pipeline steps |
| `--replay-of-run-id` | Explicit parent `run_id` for exact replay pipeline steps |
| `--replay-of-manifest-id` | Explicit parent `manifest_id` for exact replay pipeline steps |
| `--tracing/--no-tracing` | Override distributed tracing for pipeline steps |
| `--debug-export/--no-debug-export` | Включить per-run debug audit pack для workflow pipeline steps |
| `--debug-export-format csv|xlsx` | Repeatable override форматов debug-export pack |
| `--debug-export-dir` | Override root directory для workflow debug-export pack |
| `--resume-last` | Возобновить последний `failed` или `incomplete` workflow run с тем же execution fingerprint |
| `--resume-manifest-id` | Возобновить один конкретный workflow run по `manifest_id` вместо auto-selection через `--resume-last` |
| `--resume-run-id` | Возобновить один конкретный workflow run по `workflow_run_id` |
| `--force-steps a,b` | Явно форсировать указанные шаги при resume вместо обычного skip поведения |
| `--repair-steps a,b` | Явно пометить шаги как repair path для destructive ambiguity recovery |
| `--incremental` | Автоматически продвинуть `start_offset` от последнего успешного workflow execution; несовместим с resume selectors и явным `--start-offset` |
| `--ensure-observability-backend/--no-ensure-observability-backend` | **Default off.** Opt-in auto-start of detached **BioETL Ops HTTP** backend (`bioetl health server`) for Grafana ID/detail panels. Does not start Quarantine Explorer / `:8081`. Prefer a long-lived `bioetl health server --port 8000`. |
| `--observability-backend-port` | Port for the opt-in detached Ops HTTP / health server backend (**default 8000**) |

#### `workflow status` — Показать workflow status

**Опции:**

| Опция | Описание |
| --- | --- |
| `--only-steps a,b` | Показать только указанные шаги и их обязательные зависимости |
| `--format text|json|yaml` | Формат вывода |
| `--run-id` | Показать persisted status для конкретного `workflow_run_id` |

**Published поведение:**

- `workflow run` создаёт immutable workflow manifest до начала исполнения.
- `workflow run` пишет append-only workflow ledger events and mutable
  workflow execution state.
- `workflow status` использует persisted workflow state, если он существует;
  если нет, команда честно возвращает bounded topology-only surface.
- `workflow run --tracing` включает OTLP/export path when configured; Grafana
  Tempo **Explore Traces** handoff was removed from shipped dashboards
  (2026-07-23). Without `--tracing`, runtime may use `NoOpTracing`.
- Structured workflow logs remain in `reports/logs/bioetl.log` (file-based;
  Loki/Promtail no longer shipped).
- `workflow run` starts the local metrics HTTP server on demand and performs a
  best-effort metrics publication flush on command completion so shipped
  Prometheus/Grafana workflow surfaces can observe completed workflow runs.
- workflow telemetry is published with per-run grouping identity so selected-range
  workflow dashboard panels can retain completed short-lived workflow evidence
  after the CLI process exits.
- `workflow run` now accepts the same non-conflicting pipeline runtime
  overrides as `bioetl run`, such as `--limit`, CSV/filter options,
  cache/replay options, vacuum overrides, tracing overrides, debug-export
  overrides, and
  `--required-persistence-profile`.
- `--required-persistence-profile degraded_observable` is still available as an
  explicit local diagnostic opt-down for non-`--exact-replay`, non-critical
  launches that should remain observable without claiming the `replay_ready`
  evidence floor. `--exact-replay`, production/debug critical runtimes, and
  strict workflow steps still promote the effective profile back to the
  published family default or fail closed, so this flag cannot bypass
  exact-replay guardrails.
- pipeline-level `--resume` is intentionally not exposed on `workflow run`;
  workflow control-plane resume stays on `--resume-last`.
- `--resume-last` использует semantic `execution_fingerprint`, а не только имя workflow.
- `--resume-manifest-id` и `--resume-run-id` pin-ят resume на один конкретный
  persisted workflow occurrence, когда оператору недостаточно latest-match
  поведения `--resume-last`.
- `--incremental` разрешён только для обычного workflow launch path и не может
  смешиваться с `--resume-last`, `--resume-manifest-id`, `--resume-run-id` или
  явным `--start-offset`.
- destructive ambiguity recovery не делает silent replay: при `repair_required`
  оператор должен использовать `--repair-steps` или `--force-steps`.

**Примеры:**

```bash
bioetl workflow run chembl_activity --dry-run
bioetl workflow run chembl_activity --limit 1000
bioetl workflow run chembl_activity --input-csv data/filter-ids.csv --filter-column molecule_id --filter-field molecule_chembl_id
bioetl workflow run chembl_activity --use-cached-bronze --exact-replay --replay-of-run-id parent-run-1 --replay-of-manifest-id manifest-parent-1
# Trust panel 9422 / Run Explorer Replay: READY only with snapshot-backed
# inputs. Live extract with degraded_observable is INSUFFICIENT/N/A until
# Bronze snapshots are on source_refs (or replay from cached Bronze):
# python -m bioetl run --pipeline chembl_tissue --use-cached-bronze \
#   --cached-bronze-date YYYY-MM-DD --exact-replay --replay-of-run-id <id> \
#   --required-persistence-profile replay_ready --no-health-server \
#   --no-ensure-observability-backend
bioetl workflow run chembl_baseline --log-level DEBUG --debug-export --debug-export-format csv --debug-export-format xlsx
bioetl workflow run chembl_target --incremental --use-cached-bronze --cached-bronze-date 2026-06-29
bioetl workflow status chembl_activity
bioetl workflow run publication_provider_pack --dry-run
bioetl workflow run chembl_baseline --dry-run
bioetl workflow run chembl_core --dry-run
bioetl workflow run chembl_core --only-steps summarize_core_extracts
bioetl workflow run chembl_core --resume-last
bioetl workflow run chembl_core --resume-manifest-id wf-manifest-2026-06-30-001
bioetl workflow run chembl_core --resume-run-id 00000000-0000-0000-0000-000000000111
bioetl workflow run chembl_core --resume-last --repair-steps reconcile_assay_target_orphans
bioetl workflow run chembl_reference_pack --limit 100 --required-persistence-profile degraded_observable --no-ensure-observability-backend
bioetl workflow run chembl_reference_pack --observability-backend-port 18081
bioetl workflow status chembl_core
bioetl workflow status chembl_core --run-id 00000000-0000-0000-0000-000000000111
bioetl workflow status chembl_core --format json
```

Grafana identity panels (`ID`, processed-records) use **BioETL Ops HTTP** against
the main health server (`bioetl:8000` in Docker / `BIOETL_OPS_HTTP_URL`).
Default main compose does **not** start `bioetl quarantine serve` on `:8081`.
Record-level quarantine forensics: `bioetl quarantine inspect`. Flag
`--no-ensure-observability-backend` remains for legacy local helpers when present.

______________________________________________________________________

### `run` — Запуск одного пайплайна

#### `run` — Run a configured pipeline

```bash
bioetl run [OPTIONS]
```

Выполняет ETL-пайплайн для указанной сущности.

**Синтаксис:**

```bash
bioetl run --pipeline <NAME> [OPTIONS]
```

**Обязательные параметры:**

| Параметр            | Описание                                                 |
| ------------------- | -------------------------------------------------------- |
| `--pipeline` | Имя пайплайна (соответствует YAML в `configs/entities/`) |

**Опции:**

| Опция                                    | Тип    | По умолчанию  | Описание                                                                                  |
| ---------------------------------------- | ------ | ------------- | ----------------------------------------------------------------------------------------- |
| `--run-type`                             | choice | `incremental` | Тип запуска: `incremental`, `backfill`, `rebuild`                                         |
| `--limit`                                | int    | None          | Максимальное количество записей                                                           |
| `--resume`                               | flag   | False         | Продолжить с последнего checkpoint                                                        |
| `--resume-run-id`                        | str    | None          | Возобновить ordinary pipeline из checkpoint конкретного `run_id` вместо mutable latest pointer |
| `--resume-manifest-id`                   | str    | None          | Возобновить ordinary pipeline из checkpoint конкретного `manifest_id` вместо mutable latest pointer |
| `--start-offset`                         | int    | None          | Начать incremental run с указанного offset                                                |
| `--stereo-enabled / --no-stereo-enabled` | flag | None | Включить или выключить политику стереохимии для этого запуска |
| `--max-isomers-limit` | int | None | Максимум перечисляемых стереоизомеров. Значение политики по умолчанию `1024` |
| `--try-embedding-mode` | choice | None | Режим построения конформеров `never`, `polycyclic` или `always` |
| `--stereo-random-seed` | int | None | Воспроизводимый seed. Значение политики по умолчанию `42` |
| `--dry-run`                              | flag   | False         | Предпросмотр без записи данных                                                            |
| `--yes`, `-y`                            | flag   | False         | Пропустить подтверждение для rebuild/backfill                                             |
| `--input-csv`                            | path   | None          | Путь к CSV с ID для фильтрации                                                            |
| `--filter-column`                        | str    | None          | Имя колонки в CSV; runtime fallback обычно `id`                                           |
| `--filter-field`                         | str    | None          | Поле API; effective default зависит от pipeline                                           |
| `--vacuum-after-run`                     | flag   | None          | Запустить VACUUM после успешного выполнения                                               |
| `--vacuum-retention-days`                | int    | None          | Retention для VACUUM (дней, override YAML config)                                         |
| `--debug`                                | flag   | False         | Включить DEBUG логирование                                                                |
| `--tracing / --no-tracing`                 | flag   | None          | Override distributed tracing for this run                                                 |
| `--debug-export / --no-debug-export`       | flag   | False         | Persist a per-run debug audit pack with Bronze/Silver/Gold traces                         |
| `--debug-export-format`                  | choice | `csv,xlsx`    | Repeatable debug-export formats (`csv`, `xlsx`)                                           |
| `--debug-export-dir`                     | path   | None          | Override the debug-export root directory                                                  |
| `--health-server / --no-health-server`     | flag   | True          | Включить HTTP health server                                                               |
| `--health-port`                          | int    | 8000          | Порт для health/metrics server (Docker main default)                                      |
| `--ensure-observability-backend / --no-ensure-observability-backend` | flag | False | **Default off.** Opt-in auto-start of detached BioETL Ops HTTP backend (`bioetl health server`) |
| `--observability-backend-port`           | int    | 8000          | Port for the opt-in detached Ops HTTP / health server backend                             |
| `--use-cached-bronze / --no-cached-bronze` | flag   | False         | Читать Bronze cache вместо API                                                            |
| `--cached-bronze-date`                   | str    | None          | Фильтровать Bronze cache по дате `YYYY-MM-DD`                                             |
| `--cached-bronze-path`                   | path   | None          | Явный путь к каталогу Bronze cache                                                        |
| `--exact-replay / --no-exact-replay`       | flag   | False         | Включить strict exact replay внутри опубликованной support boundary с fail-closed policy  |
| `--required-persistence-profile`         | choice | None          | Per-run override для control-plane persistence profile (`degraded_observable`, `replay_ready`, `forensic_grade`) |
| `--no-control-plane-archive`             | flag   | False         | Skip local control-plane archive pack after a successful run                              |
| `--replay-of-run-id`                     | str    | None          | Явный parent `run_id` для exact replay                                                    |
| `--replay-of-manifest-id`                | str    | None          | Явный parent `manifest_id` для exact replay                                               |

**Примеры:**

```bash
# Инкрементальный запуск (по умолчанию)
bioetl run --pipeline chembl_activity

# С ограничением записей (для тестирования)
bioetl run --pipeline chembl_activity --limit 100

# Полная перезагрузка данных
bioetl run --pipeline chembl_activity --run-type rebuild --yes

# Предпросмотр очистки без выполнения
bioetl run --pipeline chembl_activity --run-type rebuild --dry-run

# Продолжить прерванный запуск
bioetl run --pipeline chembl_activity --resume

# Продолжить конкретный historical occurrence по run identity
bioetl run --pipeline chembl_activity --resume-run-id 7f26d7b2-2c25-4aef-bf4c-030e4f8a4f87

# Продолжить конкретный historical occurrence по manifest identity
bioetl run --pipeline chembl_activity --resume-manifest-id manifest-parent-001

# Начать incremental run с известного offset
bioetl run --pipeline chembl_activity --start-offset 5000

# С фильтрацией по CSV
bioetl run --pipeline chembl_activity \
    --input-csv data/filter-ids.csv \
    --filter-column molecule_id \
    --filter-field molecule_chembl_id

# С DEBUG логированием
bioetl run --pipeline chembl_activity --debug

# Запуск из локального Bronze cache
bioetl run --pipeline chembl_activity --use-cached-bronze

# Локальный diagnostic live/backfill запуск без replay_ready evidence claim
bioetl run --pipeline chembl_publication --limit 1000 --required-persistence-profile degraded_observable

# Strict exact replay с явным ancestry
bioetl run --pipeline chembl_activity \
    --use-cached-bronze \
    --exact-replay \
    --replay-of-run-id 7f26d7b2-2c25-4aef-bf4c-030e4f8a4f87 \
    --replay-of-manifest-id manifest-parent-001
```

**Operator distinction:**

| Surface                                              | What operators should read it as                                                                             | What operators must not read it as          |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ | ------------------------------------------- |
| `--resume`                                           | Checkpoint continuation of the current pipeline execution                                                    | Strict exact replay of a prior run          |
| `--resume-run-id` / `--resume-manifest-id`           | Occurrence-pinned checkpoint continuation for one explicit historical ordinary-pipeline run                  | A request to ignore compatibility anchors   |
| `--run-type rebuild`                                 | Fresh recomputation of downstream data from available sources/Bronze                                         | Checkpoint continuation or replay proof     |
| `--exact-replay`                                     | Fail-closed request for strict exact replay on snapshot-backed inputs внутри опубликованной support boundary | Ordinary rerun, rebuild, or degraded resume |
| `replay_mode=same_data_state_recovery` in inspection | A manifested run that can recover the same data state from immutable inputs                                  | A separate CLI mode                         |
| `replay_mode=rebuild` in inspection                  | Ordinary rebuild/rerun path outside strict exact replay                                                      | Snapshot-backed same-data-state recovery    |

**Checkpoint resume policy (runtime setting):**

Migration: CLI flag `--checkpoint-compatibility` was removed. Operators set
`settings.pipeline.control_plane.checkpoint_compatibility_policy` in config
(`observe`, `soft_fail`, `hard_fail`). Do not revive the retired flag.

- `settings.pipeline.control_plane.checkpoint_compatibility_policy=observe`
  Degraded operator mode: продолжить можно только при несовместимостях вне
  canonical execution identity; identity mismatch всё равно блокирует resume.
- `settings.pipeline.control_plane.checkpoint_compatibility_policy=soft_fail`
  (по умолчанию) Заблокировать resume при несовместимости.
- `settings.pipeline.control_plane.checkpoint_compatibility_policy=hard_fail`
  Прервать запуск ошибкой при несовместимости.
- `required_persistence_profile=replay_ready` и `forensic_grade` не
  используют effective `observe`; runtime повышает policy до `hard_fail`.
- если текущий запуск выполняется как `exact_replay`, runtime принудительно
  применяет `hard_fail`, даже если в settings запрошен более мягкий policy;
  для published contract это режим strict `exact replay`, а не degraded resume.
- `--replay-of-run-id` и `--replay-of-manifest-id` допустимы только вместе с
  `--exact-replay`; они публикуют explicit replay ancestry в manifest/inspection
  surface и не должны использоваться для обычного rerun/rebuild.

Supported resume modes:

- ordinary `bioetl run --resume` uses the latest checkpoint pointer plus
  compatibility checks without ledger suffix replay;
- ordinary `bioetl run --resume-run-id` / `--resume-manifest-id` pins resume to
  one explicit historical checkpoint occurrence and still applies the same
  compatibility gates;
- composite resume uses checkpoint snapshot state as the base and then replays
  the ledger suffix strictly after `last_event_id`.
- `execution_fingerprint` остаётся canonical semantic identity, а
  `composite_run_identity` используется как occurrence-scoped resume anchor для
  composite path.
- `run_id` остаётся canonical occurrence anchor, а `manifest_id` — immutable
  persisted manifest record key для этого occurrence.

Checkpoint load telemetry uses bounded statuses. In particular:

- `observe_blocked_identity` means `observe` mode still rejected resume because
  canonical execution identity mismatched.
- `observe_loaded_degraded` means `observe` mode allowed resume only after a
  non-identity compatibility warning.

**Типы запуска:**

| Тип           | Описание                                        | Очистка данных |
| ------------- | ----------------------------------------------- | -------------- |
| `incremental` | Обработка новых записей с последнего checkpoint | Нет            |
| `backfill`    | Обработка определённого диапазона               | Silver/Gold    |
| `rebuild`     | Полная перезагрузка производных данных          | Silver/Gold    |

**Exit Codes:**

| Код | Значение                    |
| --- | --------------------------- |
| 0   | Успешное выполнение или подтверждённый drain с сохранением checkpoint |
| 82  | Ошибка выполнения пайплайна |
| 83  | Превышен порог Data Quality |
| 84  | Блокировку запуска получить не удалось (`LockAcquisitionError`) |
| 86  | Сетевая ошибка              |
| 130 | Внезапное прерывание Ctrl+C |

______________________________________________________________________

### `run-all` — Запуск всех пайплайнов провайдера

#### `run-all` — Run all configured pipelines

```bash
bioetl run-all [OPTIONS]
```

Последовательно выполняет все пайплайны для указанного провайдера.
Для пакетного запуска с проверкой каждого Run ID в Run Explorer используйте
[launcher кампаний](../05-operations/runbooks/observability-checklist.md#publish-isolated-campaign-runs-to-run-explorer).

**Синтаксис:**

```bash
bioetl run-all --source <PROVIDER> [OPTIONS]
```

**Опции:**

| Опция                                | Тип    | По умолчанию  | Описание                                        |
| ------------------------------------ | ------ | ------------- | ----------------------------------------------- |
| `--source`                           | str    | Required      | Имя провайдера (chembl, pubchem, uniprot и др.) |
| `--run-type`                         | choice | `incremental` | Тип запуска                                     |
| `--limit`                            | int    | None          | Лимит записей для каждого пайплайна             |
| `--dry-run`                          | flag   | False         | Показать пайплайны без выполнения               |
| `--yes`, `-y`                        | flag   | False         | Пропустить подтверждение                        |
| `--list-only`                        | flag   | False         | Только показать список пайплайнов               |
| `--debug`                            | flag   | False         | DEBUG логирование                               |
| `--health-server / --no-health-server` | flag   | True          | Включить HTTP health server                     |
| `--health-port`                      | int    | 8000          | Порт для health/metrics server                  |
| `--ensure-observability-backend / --no-ensure-observability-backend` | flag | False | Opt-in detached BioETL Ops HTTP backend         |
| `--observability-backend-port`       | int    | 8000          | Port for the opt-in Ops HTTP backend            |

**Примеры:**

```bash
# Запуск всех ChEMBL пайплайнов
bioetl run-all --source chembl

# Только просмотр списка
bioetl run-all --source chembl --list-only

# Предпросмотр
bioetl run-all --source pubchem --dry-run

# Rebuild всех пайплайнов провайдера
bioetl run-all --source chembl --run-type rebuild --yes
```

______________________________________________________________________

### `run-composite` — Запуск композитных пайплайнов

#### `run-composite` — Run a composite pipeline

```bash
bioetl run-composite [OPTIONS]
```

Выполняет композитный пайплайн (seed + enrichers) согласно ADR-026.

**Синтаксис:**

```bash
bioetl run-composite --composite <NAME> [OPTIONS]
```

**Опции:**

| Опция                                                          | Тип  | По умолчанию | Описание                                             |
| -------------------------------------------------------------- | ---- | ------------ | ---------------------------------------------------- |
| `--composite`                                                  | str  | Required     | Имя композитного пайплайна                           |
| `--resume`                                                     | flag | False        | Продолжить с checkpoint snapshot + ledger replay     |
| `--dry-run`                                                    | flag | False        | Предпросмотр без записи                              |
| `--seed-limit`, `--limit`                                      | int  | None         | Лимит записей для seed пайплайна (равнозначные опции) |
| `--enrich-only`                                                | str  | None         | Запустить только указанные enrichers (через запятую) |
| `--required-only`                                              | flag | False        | Пропустить опциональные enrichers                    |
| `--force-enricher`                                             | str  | None         | Принудительный перезапуск enricher                   |
| `--use-cached-bronze / --no-cached-bronze`                       | flag | False        | Читать Bronze cache вместо API                       |
| `--cached-bronze-date`                                         | str  | None         | Фильтровать Bronze cache по дате `YYYY-MM-DD`        |
| `--cached-bronze-path`                                         | path | None         | Явный путь к каталогу Bronze cache                   |
| `--cached-bronze-enrichers / --no-cached-bronze-enrichers`       | flag | None         | Override cached Bronze только для enrichers          |
| `--cached-bronze-dependencies / --no-cached-bronze-dependencies` | flag | False        | Override cached Bronze для dependency pipelines      |
| `--required-persistence-profile`                               | choice | None       | Per-run override control-plane profile (`degraded_observable`, `replay_ready`, `forensic_grade`). Composite is outside exact-replay; `replay_ready`/`forensic_grade` fail-close |
| `--debug`                                                      | flag | False        | DEBUG логирование                                    |
| `--health-server / --no-health-server`                           | flag | True         | Включить HTTP health server                          |
| `--health-port`                                                | int  | 8000         | Порт для health/metrics server                       |
| `--ensure-observability-backend / --no-ensure-observability-backend` | flag | False    | Opt-in detached BioETL Ops HTTP backend              |
| `--observability-backend-port`                                 | int  | 8000         | Port for the opt-in Ops HTTP backend                 |

**Примеры:**

```bash
# Запуск композитного пайплайна публикаций
bioetl run-composite --composite publication

# С ограничением seed
bioetl run-composite --composite publication --seed-limit 100

# Только определённые enrichers
bioetl run-composite --composite publication --enrich-only crossref,openalex

# Только обязательные enrichers
bioetl run-composite --composite publication --required-only

# Composite run из Bronze cache
bioetl run-composite --composite publication --use-cached-bronze
```

Composite resume semantics:

- composite resume сначала загружает checkpoint snapshot;
- затем runtime валидирует compatibility anchors;
- среди них `composite_run_identity`, который отделён от semantic
  `execution_fingerprint` и блокирует drift между разными occurrence одного и
  того же semantic запуска;
- когда ledger attached, composite path воспроизводит suffix событий строго
  после `last_event_id`, чтобы восстановить coarse-grained lifecycle milestones
  без фабрикации rich checkpoint payloads.

______________________________________________________________________

### `replay-composite` — Replay saved composite inputs offline and verify Silver/Gold

#### `replay-composite`

```bash
bioetl replay-composite [OPTIONS]
```


Offline replay of a digest-bound composite parent envelope (ADR-062). Reproduces
Silver/Gold in a new isolated directory without invoking provider APIs.

```bash
bioetl replay-composite --envelope <path/to/parent.json> --sha256 <parent-envelope-digest> --output <new-directory>
```

| Опция | Описание |
| --- | --- |
| `--envelope` | Путь к файлу `parent.json` (required) |
| `--sha256` | Дайджест из parent run report для верификации (required) |
| `--output` | Новая изолированная директория для вывода (required) |


All three options are required. The envelope must be named `parent.json`; use the
SHA-256 recorded by the parent run report. Missing or inconsistent evidence stops
the command instead of claiming replay equivalence.

### `replay-assay` — Replay saved assay inputs offline and verify Silver/Gold

#### `replay-assay`

```bash
bioetl replay-assay [OPTIONS]
```


Compatibility command for the same offline replay callback and required options:

```bash
bioetl replay-assay --envelope <path/to/parent.json> --sha256 <parent-envelope-digest> --output <new-directory>
```

| Опция | Описание |
| --- | --- |
| `--envelope` | Путь к файлу `parent.json` (required) |
| `--sha256` | Дайджест из parent run report для верификации (required) |
| `--output` | Новая изолированная директория для вывода (required) |

Все три опции обязательны. Envelope должен называться `parent.json`; используйте
SHA-256 из отчёта родительского прогона.

### `run-manifest` — Inspect control-plane manifests and ledgers

Просмотр immutable run manifest и append-only ledger history для уже
запущенных пайплайнов.

Это published inspection surface и CLI-leg traceability documentation pack,
зафиксированного в
[D-01](../00-project/governance/01-documentation-governance-style-guide.md).

Поведение inspection surface зависит от rollout flags на runtime object path
`settings.pipeline.control_plane` (source-of-truth model:
`src/bioetl/infrastructure/config/_base.py`):

- `settings.pipeline.control_plane.run_manifest_enabled`
- `settings.pipeline.control_plane.run_ledger_enabled`
- `settings.pipeline.control_plane.required_persistence_profile`
- `settings.pipeline.control_plane.checkpoint_compatibility_policy`

Operational semantics:

- executable standard/composite runs требуют `run_manifest_enabled=true`; если
  новый run появился без manifest, это уже нарушение текущего runtime
  контракта, а не штатный режим;
- если `run_manifest_enabled=true` и `run_ledger_enabled=false`, `show`
  вернёт manifest payload, но без ledger history там, где такой degraded mode
  ещё допускается;
- `run_ledger_enabled=true` допустим только при `run_manifest_enabled=true`;
- `required_persistence_profile=replay_ready` требует
  `run_manifest_enabled=true` и execution context внутри опубликованной strict
  exact-replay support boundary;
- `required_persistence_profile=forensic_grade` требует и
  `run_manifest_enabled=true`, и `run_ledger_enabled=true`, плюс replay-ready /
  lineage-closure surfaces внутри той же опубликованной boundary;
- `checkpoint_compatibility_policy` принимает значения `observe`, `soft_fail`,
  `hard_fail` и управляет resume-поведением при checkpoint identity mismatch.
- `observe` не является strict reproducibility mode: canonical
  execution-identity mismatch всё равно блокирует resume, даже если другие
  degraded signals могут быть только зафиксированы warning-ом.
- strict persistence profiles (`replay_ready`, `forensic_grade`) поднимают
  effective resume policy до `hard_fail`.
- historical universe claim surfaces не должны читаться из одного `show/score`
  результата как global promise; literal wording про **любой historical run**
  требует отдельного authoritative `universe-report` artifact.

Resume contract:

- ordinary resume uses checkpoint snapshot state and compatibility checks
  without ledger suffix replay;
- composite resume uses checkpoint snapshot state as the base and then replays
  the ledger suffix strictly after `last_event_id`.
- `resume_contract.resume_guarantee` publishes the operator guarantee: ordinary
  `checkpoint_snapshot_only_resume` is
  `compatibility_checked_checkpoint_snapshot_resume`, composite
  `checkpoint_snapshot_plus_ledger_suffix_resume` is
  `bounded_composite_reconstructive_resume`, and exact replay remains
  `strict_evidence_boundary_exact_replay`.

Canonical storage layout:

- `data/output/control/run_manifest/{manifest_id}.json`
- `data/output/control/run_manifest/_by_run_id/{run_id}.txt`
- `data/output/control/run_ledger/{manifest_id}.jsonl`
- `data/output/control/run_ledger/_by_run_id/{run_id}.txt`

Current event baseline for ledger-backed runs:

- `manifest_created`
- `run_started`
- `stage_started`
- `stage_completed`
- `artifact_published`
- `run_finished`
- `run_failed`
- `run_shutdown`
- `dq_policy_applied`
- `composite_dependency_completed`
- `composite_enricher_completed`
- `composite_merge_completed`
- `input_snapshot_published`

#### `run-manifest show` — Показать manifest и ledger

```bash
bioetl run-manifest show <run-id|manifest-id> [--format text|json|yaml]
```

Команда:

- сначала пытается разрешить `manifest_id` напрямую;
- затем при UUID-like identifier выполняет `run_id -> manifest_id` lookup;
- выводит `manifest`, `ledger_entries`, `diagnostics`;
- добавляет ledger history для этого же manifest, если ledger включён.
- в inspection payload сохраняет replay ancestry через
  `replay_of_run_id`, `replay_of_manifest_id`, `replay_parentage`;
- публикует semantic lineage anchors как `lineage_fragment_id`, а
  occurrence-scoped persisted lineage records как `stored_fragment_id`, когда
  historical fragment lookup должен различать несколько occurrence одного
  semantic fragment.

Когда `diagnostics` отражает rejected/degraded resume path, inspection payload
дополнительно показывает компактные forensic blocks:

- `current_identity`
- `checkpoint_identity`

Они содержат resume-critical anchors: `execution_fingerprint`, `manifest_id`,
`effective_config_hash`, `contract_ref`, `contract_version`, `exact_replay`,
`input_snapshot_ids`, `input_snapshot_content_hashes`. Для composite-specific
resume diagnostics дополнительно показывается `composite_run_identity` как
occurrence-scoped drift guard, а не как generic semantic replay identity.

Output metadata sidecars remain the operator-facing occurrence surface. Their
`runtime` block publishes `exact_replay`, `replay_of_run_id`,
`replay_of_manifest_id`, and `input_snapshot_fingerprint`; corresponding
`artifact_published` ledger details repeat these anchors together with
`execution_fingerprint`, `effective_config_artifact_id`, `contract_ref`, and
`contract_version` so replay ancestry can be checked without reconstructing the
whole manifest by hand.

В `text`/`json`/`yaml` diff output отдельное поле `replay_relationship`
показывает, является ли один manifest exact replay другого, вместо того чтобы
смешивать replay ancestry с `occurrence_only` или `semantic_drift`.

По умолчанию команда использует человекочитаемый `text`-формат. Для
machine-readable вывода укажи `--format json` или `--format yaml`.

`text`-рендерер группирует ответ по секциям `Manifest`, `Code Provenance`,
`Execution Inputs`, `Ledger`, `Diagnostics`, чтобы оператору не приходилось
читать сырой JSON при triage.

**Примеры:**

```bash
bioetl run-manifest show 7f26d7b2-2c25-4aef-bf4c-030e4f8a4f87
bioetl run-manifest show 8d166b4d-c4a8-4755-896e-cf9158c5b5ec --format yaml
bioetl run-manifest show 7f26d7b2-2c25-4aef-bf4c-030e4f8a4f87 --format json
```

#### `run-manifest score` — Показать reproducibility audit score

```bash
bioetl run-manifest score <run-id|manifest-id> [--format json|yaml|text]
```

Команда выводит только machine-readable `reproducibility_audit_score` block
из manifest diagnostics. JSON/YAML payload содержит `schema_version`,
`contract_version`, `overall_score`, `category_scores`, `blockers`,
`evidence_refs`, `scored_at` и `source`.

#### `run-manifest diff` — Сравнить два запуска

```bash
bioetl run-manifest diff <left> <right> [--format text|json|yaml]
```

Команда сравнивает все top-level поля двух manifest по каноническому JSON
сравнению значений. На практике чаще всего различаются:

- `pipeline_name`, `run_type`
- `runtime_config`, `resolved_config`
- `code_provenance`
- `source_refs`, `planned_artifacts`
- `run_id`, `manifest_id`

По умолчанию diff печатается в компактном `text`-виде. Для автоматической
обработки используй `--format json` или `--format yaml`.

Forensic/cross-surface payloads также показывают `artifact_byte_equivalence`.
Это отдельный verdict от `semantic_execution_equivalence`: semantic replay
может быть `true`, даже если sidecars или occurrence-scoped artifacts
побайтно различаются.

**Примеры:**

```bash
bioetl run-manifest diff 7f26d7b2-2c25-4aef-bf4c-030e4f8a4f87 17f6799e-6c1a-4dd6-a7a1-b1fe2ea3e9ae
bioetl run-manifest diff 8d166b4d-c4a8-4755-896e-cf9158c5b5ec d775f516-ff3e-4d66-a369-1417c3ff093f --format yaml
```

#### `run-manifest universe-report` — Full-universe historical replay claim

```bash
bioetl run-manifest universe-report [--external-pack path/to/archive-pack.json ...] [--write] [--require-universal-claim] [--require-durable-evidence-coverage] [--format text|json|yaml]
```

Команда собирает authoritative full-universe historical replay artifact из
локального retained corpus и одного или более archived/offline packs. Ключевые
режимы:

- `--write` сохраняет artifact в
  `data/output/control/historical_replay_universe/{report_id}.json`;
- `--require-universal-claim` завершает команду с non-zero exit, если
  `universal_claim.claimed != true`;
- `--require-durable-evidence-coverage` завершает команду с non-zero exit, если
  `durable_evidence_coverage_claim.claimed != true`.

Artifact также публикует `governed_full_corpus_gate`. Это machine-readable
gate для wording уровня `all_known_historical_runs`: universal historical
exact-replay claim допустим только когда этот gate имеет
`satisfied=true`.

Используй оба `--require-*` флага для fail-closed release/operator gates,
когда нужна строгая проверка wording уровня "любой historical run".

#### `run-manifest verify` — Replay evidence across stores

```bash
bioetl run-manifest verify <left> <right> [--format text|json|yaml]
```

Сравнивает replay evidence двух identifier-ов across manifest и
effective-config stores.

#### `run-manifest forensic-diff` — Forensic cross-surface diff

```bash
bioetl run-manifest forensic-diff <left> <right> [--format text|json|yaml]
```

#### `run-manifest inventory` — Certified historical tranche inventory

```bash
bioetl run-manifest inventory [--format text|json|yaml]
```

#### `run-manifest replay-bundle` — Replay-bundle descriptor

```bash
bioetl run-manifest replay-bundle <identifier> [--format text|json|yaml]
```

#### `run-manifest closure-report` — Retained-corpus closure

```bash
bioetl run-manifest closure-report [--dispositions FILE] [--write] [--format text|json|yaml]
```

`--write` сохраняет artifact в
`data/output/control/historical_replay_closure`.

#### `run-manifest certify-historical-bulk` — Bulk certification plan

```bash
bioetl run-manifest certify-historical-bulk <PLAN_PATH> [--format text|json|yaml]
```

See also:

- [Run Manifest and Run Ledger Contract](contracts/run-manifest-ledger.md)
- [Run Manifest Inspection Runbook](../05-operations/runbooks/run-manifest-inspection.md)
- [ADR-044](../02-architecture/decisions/ADR-044-run-manifest-ledger-control-plane.md)
- [ADR-045](../02-architecture/decisions/ADR-045-dq-contract-system.md)
- [D-01 Documentation Governance](../00-project/governance/01-documentation-governance-style-guide.md)
- [Project Navigator](../00-project/00-map.md)

______________________________________________________________________

### `report` — Инспекция run reports

Локальные pipeline/workflow run reports (`reports/run-reports` по умолчанию).
Не путать с `run-manifest universe-report`.

**Синтаксис:**

```bash
bioetl report [COMMAND] [OPTIONS]
```

#### `report show` — Показать один report

```bash
bioetl report show --pipeline <NAME> [--run-id <UUID>] [--latest] [--json]
bioetl report show --workflow <NAME> [--workflow-run-id <UUID>] [--latest] [--json]
```

| Опция | Описание |
| --- | --- |
| `--pipeline` | Имя пайплайна |
| `--run-id` | Pipeline run id |
| `--workflow` | Имя workflow |
| `--workflow-run-id` | Workflow run id |
| `--latest` | Читать `_latest` pointer |
| `--root` | Корень reports (default `reports/run-reports`) |
| `--json` | Печать JSON вместо markdown |

Нужен `--pipeline` или `--workflow`. Опцию `--pipeline` нельзя сочетать с
`--workflow` или `--workflow-run-id`.

#### `report list` — Список недавних reports

```bash
bioetl report list [--pipeline <NAME>] [--workflow <NAME>] [--limit 20] [--root PATH]
```

Опции `--pipeline` и `--workflow` взаимоисключающие.

#### `report diff` — Diff двух pipeline runs

```bash
bioetl report diff --pipeline <NAME> --run-id-a <UUID> --run-id-b <UUID> [--root PATH]
```

Печатает JSON (funnel / top reasons).

#### `report prune` — Удаление старых report directories

По умолчанию dry-run. `--apply` удаляет.

```bash
bioetl report prune --kind <pipeline|workflow> [--owner <NAME>] [--max-count N] [--max-age-days N] [--apply] [--root PATH]
```

______________________________________________________________________

### `adr` — Работа с ADR

Утилиты для просмотра и валидации архитектурных решений (Architecture Decision Records).

#### `adr list` — Список ADR

```bash
bioetl adr list [--json]
```

#### `adr show` — Просмотр ADR

```bash
bioetl adr show <NUMBER> [--raw]
```

#### `adr validate` — Валидация ADR репозитория

```bash
bioetl adr validate [--json]
```

______________________________________________________________________

### `export` — Экспорт данных

#### `export` — Экспорт артефактов пайплайна

```bash
bioetl export [OPTIONS] [TABLE]
```

Экспортирует Delta-таблицы Silver/Gold в CSV, XLSX или TSV.

**Синтаксис:**

```bash
bioetl export [TABLE] [OPTIONS]
```

**Аргументы:**

| Аргумент | Описание                                                           |
| -------- | ------------------------------------------------------------------ |
| `TABLE`  | Имя таблицы в формате `provider.entity` (опционально при `--list`) |

**Опции:**

| Опция             | Тип    | По умолчанию   | Описание                             |
| ----------------- | ------ | -------------- | ------------------------------------ |
| `--list`          | flag   | False          | Показать все доступные таблицы       |
| `--preview`       | flag   | False          | Показать схему и sample данных       |
| `--format`, `-f`  | choice | `csv`          | Формат: `csv`, `xlsx`, `tsv`         |
| `--layer`, `-l`   | choice | `silver`       | Слой: `silver`, `gold`               |
| `--output`, `-o`  | path   | `data/exports` | Директория для экспорта              |
| `--limit`         | int    | None           | Максимальное количество строк        |
| `--columns`, `-c` | str    | None           | Колонки для экспорта (через запятую) |
| `--profile` | choice | `compact` для XLSX `chembl.target` | `compact` или `full`. Несовместим с `--columns` |
| `--table-version` | int    | None           | Точная версия Delta для экспорта |
| `--manifest-generated-at` | str | None      | Время ISO-8601 для детерминированного manifest |
| `--requester`     | str    | None           | Requester identity for governed export audit metadata |
| `--role`          | choice | `viewer`       | `viewer`, `investigator`, `exporter`, `admin` |
| `--filters-hash`  | str    | None           | Stable SHA/hash of query filters for parity auditing |
| `--expires-at`    | str    | None           | ISO-8601 expiry timestamp for governed export download semantics |
| `--redaction-profile` | choice | `default`  | `default` or `none` (`none` requires a privileged role) |

Успешный export создает не только data-файл, но и sidecar manifests:

| Файл | Назначение |
| ---- | ---------- |
| `*.provenance-manifest.json` | Dataset bundle ID, BioETL version, source providers, schema fields, row count и data-file checksum |
| `*.licensing-manifest.json` | Provider attribution/licensing notes и отдельная запись MIT-лицензии кода |
| `*.checksums-manifest.json` | sha256/size для data-файла и sidecar manifests |

Licensing manifest не является юридическим заключением; он фиксирует known
provider obligations и не трактует merged outputs как MIT-licensed data.

**Примеры:**

```bash
# Список всех таблиц
bioetl export --list

# Предпросмотр таблицы
bioetl export chembl.activity --preview

# Экспорт в CSV (по умолчанию)
bioetl export chembl.activity

# Экспорт в Excel
bioetl export chembl.activity --format xlsx
```

Для `chembl.target` в формате XLSX CLI по умолчанию выбирает `compact`.
Профиль включает 30 полей идентификации, таксономии, компонентов, EC,
классификации и подклассов, включая статусы и SHA-256 профиля классификатора.
В Gold отбор `_is_current = true` выполняется до `--limit`. В Silver
сохраняются все строки выбранного снимка в пределах заданного лимита.
Для старых схем без обязательных полей используйте `--profile full`.
Этот профиль сохраняет историю и все разрешённые для роли колонки.
Оба профиля требуют явного `--manifest-generated-at`.

Каждый профиль создаёт подкаталог `compact/` или `full/` внутри `--output`.
Для нового запуска выбирайте отдельный каталог. Явный `--columns` без
`--profile` сохраняет прежний режим экспорта выбранных колонок без фильтра
актуальности и без подкаталога профиля. CSV, TSV и другие таблицы
экспортируются по прежним правилам.

```bash
bioetl export chembl.target --format xlsx --layer gold --table-version 0 --manifest-generated-at 2026-01-01T00:00:00Z --output exports/run-01
bioetl export chembl.target --format xlsx --layer gold --profile full --table-version 0 --manifest-generated-at 2026-01-01T00:00:00Z --output exports/run-01
```

Текст длиннее 32767 символов в XLSX режется на части. Первая часть остаётся в исходной колонке, следующие называются `<колонка>__bioetl_part_0002` и далее. Лист `_bioetl_export_manifest` (`xlsx-text-parts-v1`) хранит карту частей, пустые строки, числовые типы и связь с run, профилем и версией таблицы. Чтение только исходной колонки не возвращает хвост длинного значения.

```bash

# С ограничением строк и колонок
bioetl export chembl.activity --limit 10000 --columns id,name,value

# Экспорт Gold-слоя
bioetl export chembl.activity --layer gold

# В указанную директорию
bioetl export chembl.activity -o ./my-exports
```

______________________________________________________________________

### `debug` — Отладка пайплайнов

#### `debug` — Отладка пайплайна с диагностическим логированием

```bash
bioetl debug [OPTIONS]
```

Запускает пайплайн с DEBUG-логированием и ограничением количества записей.
Поддерживается только режим `log` без точек останова. Интерактивное пошаговое
выполнение и инспекция состояния на breakpoints не реализованы.

**Синтаксис:**

```bash
bioetl debug --pipeline <NAME> [OPTIONS]
```

**Обязательные параметры:**

| Параметр            | Описание                                                 |
| ------------------- | -------------------------------------------------------- |
| `--pipeline` | Имя пайплайна (соответствует YAML в `configs/entities/`) |

**Опции:**

| Опция            | Тип    | По умолчанию  | Описание |
| ---------------- | ------ | ------------- | -------- |
| `--breakpoints`  | str    | None          | Зарезервированная опция; непустое значение не поддерживается и завершается с кодом 80 (`CONFIG_ERROR`). Не задавайте её |
| `--limit`        | int    | 10            | Максимальное количество записей |
| `--mode`         | choice | `log`         | Поддерживается только `log`; значение `interactive` принимается парсером, но отклоняется при выполнении с кодом 80 (`CONFIG_ERROR`) |
| `--run-type`     | choice | `incremental` | `incremental`, `backfill`, `rebuild` |

Migration: `--breakpoint` (singular), `--step-into`, `--inspect-state`,
`--debugger-port` и `--dry-run` **удалены**. Не восстанавливать remote
debugger port как canonical debug surface.

**Примеры:**

```bash
bioetl debug --pipeline chembl_activity
bioetl debug --pipeline chembl_activity --mode log --limit 10
bioetl debug --pipeline chembl_activity --run-type incremental
```

**См. также:**

- `bioetl run` — для обычного выполнения
- [Debugging Guide](../03-guides/troubleshooting.md)

______________________________________________________________________

### `diagnostics` — Диагностика системы

Click **group** (не набор root flags). `bioetl diagnostics --help` показывает
подкоманды. Root flags `--metrics` / `--health` / `--checkpoints` /
`--manifests` / `--quarantine` / `--since` / `--output` **удалены**; не
восстанавливать их как canonical surface.

**Синтаксис:**

```bash
bioetl diagnostics [COMMAND] [OPTIONS]
```

**Подкоманды:**

| Подкоманда | Назначение |
| --- | --- |
| `guide` | Canonical diagnostics discovery / routing guide |
| `health` | Provider health diagnostics (`--provider`, `--json`) |
| `metrics` | Metrics/admin observability workflow summary (`--json`) |
| `run` | One-run forensic dossier by `--run-id` |
| `dossier` | One-run dossier by `--run-id` **или** `--manifest-id` |
| `contract-checks` | Public observability contract checks (`--json`) |
| `checkpoint` | Checkpoint state + correlated audit/manifest context |
| `manifest` | Inspect one run manifest / ledger |
| `forensic-diff` | Compare two runs or manifests |
| `quarantine` | Quarantine statistics (same options as `quarantine stats`) |

**Примеры:**

```bash
bioetl diagnostics guide
bioetl diagnostics health --provider chembl --json
bioetl diagnostics metrics --json
bioetl diagnostics contract-checks
bioetl diagnostics dossier --run-id <RUN_ID>
bioetl diagnostics dossier --manifest-id <MANIFEST_ID>
```

#### `diagnostics guide`

```bash
bioetl diagnostics guide
```

#### `diagnostics health`

```bash
bioetl diagnostics health [--provider chembl] [--json]
bioetl diagnostics health -p chembl --json
```

#### `diagnostics metrics`

```bash
bioetl diagnostics metrics [--json]
```

#### `diagnostics run`

```bash
bioetl diagnostics run --run-id <RUN_ID> [--limit 100] [--format text|json|yaml]
```

#### `diagnostics dossier`

```bash
bioetl diagnostics dossier --run-id <RUN_ID> [--limit 100] [--format text|json|yaml]
bioetl diagnostics dossier --manifest-id <MANIFEST_ID> [--limit 100] [--format text|json|yaml]
```

#### `diagnostics contract-checks`

```bash
bioetl diagnostics contract-checks [--json]
```

#### `diagnostics checkpoint`

```bash
bioetl diagnostics checkpoint --pipeline <NAME> [--run-id <UUID>] [--manifest-id <ID>] [--audit-limit 100] [--format text|json|yaml]
```

#### `diagnostics manifest`

```bash
bioetl diagnostics manifest <run-id|manifest-id> [--format text|json|yaml]
```

#### `diagnostics forensic-diff`

```bash
bioetl diagnostics forensic-diff <left> <right> [--format text|json|yaml]
```

#### `diagnostics quarantine`

```bash
bioetl diagnostics quarantine --pipeline <NAME> [--json] [--error-code CODE] [--run-id UUID] [--group-by reason-code] [--top 10]
```

`bioetl diagnostics dossier` принимает ровно один идентификатор:
`--run-id <RUN_ID>` или `--manifest-id <MANIFEST_ID>`.
Manifest-rooted lookup сначала разрешает canonical `run_id` из manifest store,
затем собирает audit, checkpoint и run-manifest diagnostics. В replay/forensic
решениях учитывайте `artifact_publication_closure`: только `closed` является
полным produced-artifact evidence gate.

**См. также:**

- `bioetl health` — для health checks
- `bioetl run-manifest` — для inspection manifests

______________________________________________________________________

### `dq` — Конфигурация Data Quality

Управление конфигурацией Data Quality: валидация, просмотр и тестирование DQ правил.

**Синтаксис:**

```bash
bioetl dq [COMMAND] [OPTIONS]
```

**Команды:**

| Команда | Назначение |
| --- | --- |
| `show <PIPELINE>` | Показать DQ configuration (`--format json\|yaml`) |
| `show-effective <PIPELINE>` | Effective config artifact (`--format`, repeatable `--override key=value`) |
| `validate <PIPELINE>` | Валидация DQ configuration (`--config-file PATH` optional) |
| `check-compatibility <A> <B>` | Совместимость двух configuration artifacts |

Migration: `bioetl dq validate --entity <PROVIDER.ENTITY>` **удалён**.
Canonical: `bioetl dq validate <PIPELINE>` (например `chembl_activity`).
Flags `--strict` / `--show-rules` / `--test-data` больше не существуют.

#### `dq show` — Показать DQ configuration

```bash
bioetl dq show <PIPELINE> [--format yaml|json]
```

#### `dq show-effective` — Effective configuration artifact

```bash
bioetl dq show-effective <PIPELINE> [--format yaml|json] [--override key=value]
```

#### `dq check-compatibility` — Совместимость двух artifacts

```bash
bioetl dq check-compatibility <ARTIFACT1> <ARTIFACT2>
```

#### `dq validate` — Валидация DQ конфигурации

```bash
bioetl dq validate <PIPELINE> [--config-file PATH]
```

**Примеры:**

```bash
bioetl dq validate chembl_activity
bioetl dq validate chembl_activity --config-file custom_dq_config.yaml
bioetl dq show chembl_activity --format json
bioetl dq show-effective chembl_activity --override batch_size=100
bioetl dq check-compatibility artifact1.json artifact2.json
```

**См. также:**

- [DQ Contracts](contracts/dq-contracts.md)
- `bioetl config validate` — для общей валидации конфигурации

______________________________________________________________________

### `lineage` — Инспекция lineage

Инструменты для анализа и визуализации lineage (происхождения данных) в пайплайнах.

**Синтаксис:**

```bash
bioetl lineage [COMMAND] [OPTIONS]
```

**Команды:**

Migration: `bioetl lineage show --entity --record-id` **удалён**
(`No such command 'show'`). Canonical surface:

| Подкоманда | Назначение |
| --- | --- |
| `explain` | Lineage graph одного run/manifest (`--run-id` **или** `--manifest-id`) |
| `trace` | Immediate upstream/downstream для `--dataset-ref` |
| `show-fragment` | Один fragment по `FRAGMENT_ID` (`--semantic` для semantic lookup) |

`--format` для всех трёх: `text`, `json`, `yaml` (не `dot`).

#### `lineage explain` — Lineage одного run или manifest

```bash
bioetl lineage explain --run-id <RUN_ID> [--format text|json|yaml]
bioetl lineage explain --manifest-id <MANIFEST_ID> [--format text|json|yaml]
```

#### `lineage trace` — Upstream/downstream для dataset ref

```bash
bioetl lineage trace --dataset-ref silver:chembl.activity@12 [--format text|json|yaml]
```

#### `lineage show-fragment` — Один lineage fragment

```bash
bioetl lineage show-fragment <FRAGMENT_ID> [--semantic] [--format text|json|yaml]
```

**Примеры:**

```bash
bioetl lineage explain --run-id 7f26d7b2-2c25-4aef-bf4c-030e4f8a4f87
bioetl lineage trace --dataset-ref silver:chembl.activity@12 --format json
bioetl lineage show-fragment fragment-001 --semantic
```

**См. также:**

- [Lineage Architecture](contracts/run-manifest-ledger.md)
- `bioetl run --tracing` — для включения tracing

______________________________________________________________________

### `config` — Управление конфигурацией

Просмотр и валидация конфигурации пайплайнов.

#### `config show` — Показать конфигурацию пайплайна

```bash
bioetl config show <PIPELINE> [--format yaml|json]
```

**Примеры:**

```bash
bioetl config show chembl_activity
bioetl config show chembl_activity --format json
```

#### `config validate` — Валидация конфигурации

```bash
bioetl config validate <PIPELINE>
```

Выводит: Provider, Entity type, Silver table, Gold table (если есть).

#### `config show-settings` — Глобальные настройки

```bash
bioetl config show-settings [--format yaml|json]
```

Показывает все `BIOETL-*` переменные окружения (API-ключи маскируются).

#### `config list-pipelines` — Список пайплайнов

```bash
bioetl config list-pipelines
```

______________________________________________________________________

### `quarantine` — Управление карантином

Migration: `--silver-filter-only` removed after sunset 2026-09-30.
Use `--error-code FILTERED_OUT_SILVER` for `quarantine inspect`,
`quarantine stats` and `diagnostics quarantine`; the old flag is a usage error.
This selects Silver structural rejects, not Gold contract/semantic rejects.

**Breaking-change migration (#12054; next release: 7.0.0):**

1. Operators and owners of scripts, scheduled jobs and monitoring commands must
   find invocations of the removed flag in all three commands above.
2. Remove `--silver-filter-only` and every existing `--error-code` argument,
   then supply exactly one `--error-code FILTERED_OUT_SILVER`. The retired alias
   overrode any explicit error code; repeating `--error-code` instead lets Click
   use the last value and can silently select different records.
   Preserve `--pipeline`, `--run-id`, limits and output options. First-party
   consumers already use the canonical filter.
3. Validate each migrated invocation against the same quarantine data: it must
   select Silver structural rejects and exclude Gold semantic rejects. The old
   flag now exits with Click usage code 2; do not suppress that error in wrappers.

For example, replace the old `bioetl quarantine inspect --pipeline chembl_activity
--silver-filter-only --error-code OTHER` invocation with:

```bash
bioetl quarantine inspect --pipeline chembl_activity \
  --error-code FILTERED_OUT_SILVER
```

This removal requires the next major release (7.0.0); package version 6.1.0
continues to identify the last release until the release process updates it.

CLI surface для работы с проблемными записями.

#### `quarantine inspect` — Просмотр записей

```bash
bioetl quarantine inspect --pipeline <NAME> [OPTIONS]
```

| Опция                  | Тип  | По умолчанию | Описание                                        |
| ---------------------- | ---- | ------------ | ----------------------------------------------- |
| `--pipeline`           | str  | Required     | Имя пайплайна                                   |
| `--limit`              | int  | 100          | Максимум записей                                |
| `--error-code`         | str  | None         | Фильтр по коду ошибки                           |
| `--run-id`             | str  | None         | Ограничить просмотр одним run                   |

**Примеры:**

```bash
bioetl quarantine inspect --pipeline chembl_activity
bioetl quarantine inspect --pipeline chembl_activity --error-code DQ-MISSING-FIELD
bioetl quarantine inspect --pipeline chembl_activity --error-code FILTERED_OUT_SILVER
```

#### `quarantine stats` — Статистика

```bash
bioetl quarantine stats --pipeline <NAME> [--json]
```

| Опция                  | Тип  | По умолчанию | Описание                                                                                                               |
| ---------------------- | ---- | ------------ | ---------------------------------------------------------------------------------------------------------------------- |
| `--pipeline`           | str  | Required     | Имя пайплайна                                                                                                          |
| `--json`               | flag | False        | Вывод в JSON                                                                                                           |
| `--error-code`         | str  | None         | Ограничить статистику одним кодом ошибки                                                                               |
| `--run-id`             | str  | None         | Ограничить статистику одним run                                                                                        |
| `--group-by`           | str  | None         | Фокусная Silver-группировка (`reason-code`, `field`, `rule-type`, `operator`, `reason-code-field`, `reason-signature`) |
| `--top`                | int  | 10           | Лимит элементов в группировках                                                                                         |

Показывает: общее количество, распределение по кодам ошибок, статусы (`NEW`, `UNDER_REVIEW`, `IGNORED`, `REPROCESSED`, `EXPIRED`).

#### `quarantine replay` — Повторная обработка

```bash
bioetl quarantine replay --pipeline <NAME> [OPTIONS]
```

| Опция            | Тип  | По умолчанию | Описание                     |
| ---------------- | ---- | ------------ | ---------------------------- |
| `--pipeline`     | str  | Required     | Имя пайплайна                |
| `--error-code`   | str  | None         | Фильтр по коду ошибки        |
| `--max-age-days` | int  | 7            | Максимальный возраст записей |
| `--dry-run`      | flag | False        | Предпросмотр                 |

`quarantine replay` подготавливает записи к повторной обработке:
в non-dry-run режиме подходящие записи помечаются как `REPROCESSED`.
Команда не запускает полный rerun пайплайна сама по себе.

#### `quarantine purge` — Удаление старых записей

```bash
bioetl quarantine purge --pipeline <NAME> [OPTIONS]
```

| Опция               | Тип  | По умолчанию | Описание                     |
| ------------------- | ---- | ------------ | ---------------------------- |
| `--older-than-days` | int  | 30           | Удалить записи старше N дней |
| `--dry-run`         | flag | False        | Предпросмотр                 |
| `--force`           | flag | False        | Без подтверждения            |

#### `quarantine resolve` — Пометить как решённое

```bash
bioetl quarantine resolve --pipeline <NAME> --payload-hash <HASH> [--status IGNORED|REPROCESSED]
```

Допустимые значения `--status`: `IGNORED`, `REPROCESSED`.

#### `quarantine serve` — Legacy HTTP helper (not canonical Ops HTTP)

```bash
bioetl quarantine serve [--host 127.0.0.1] [--port 8000] [--data-root PATH]
bioetl quarantine serve -p 8000
```

Retired Grafana Explorer path. Shipping Grafana identity panels use
`bioetl health server` / BioETL Ops HTTP on `:8000`. Do not treat
`quarantine serve` as the canonical HTTP surface.

______________________________________________________________________

### `checkpoint` — Управление checkpoint

Checkpoint inspection surfaces also expose correlated run-manifest diagnostics.
For `bioetl checkpoint audit-run --run-id <UUID>`, the text renderer now
includes:

- `persistence_profile`;
- `composite_resume_reconstructability` for the bounded composite replay
  contract;
- `alert_signals`;
- `next_steps`.

CLI reference owns the command and option inventory for this inspection
surface. The control-plane contract owns persistence-profile semantics,
event taxonomy, and rollout flags.

#### `checkpoint list` — Список checkpoint

```bash
bioetl checkpoint list --pipeline <NAME>
```

| Опция        | Тип | По умолчанию | Описание      |
| ------------ | --- | ------------ | ------------- |
| `--pipeline` | str | Required     | Имя пайплайна |

#### `checkpoint audit-run` — Correlated audit + run-manifest view for one run

```bash
bioetl checkpoint audit-run --run-id <UUID> [--limit 100] [--format text|json|yaml]
```

| Опция      | Тип    | По умолчанию | Описание               |
| ---------- | ------ | ------------ | ---------------------- |
| `--run-id` | str    | Required     | `RUN_ID` запуска       |
| `--limit`  | int    | `100`        | Максимум audit entries |
| `--format` | choice | `text`       | `text`, `json`, `yaml` |

Показывает correlated inspection payload для одного `run_id`:

- audit entries;
- linked run-manifest diagnostics;
- `persistence_profile`;
- `composite_resume_reconstructability`;
- `alert_signals`;
- `next_steps`.

#### `checkpoint inspect` — Checkpoint state with correlated audit and manifest context

```bash
bioetl checkpoint inspect --pipeline <NAME> [--run-id <UUID>] [--manifest-id <ID>] [--audit-limit 100] [--format text|json|yaml]
```

| Опция           | Тип    | По умолчанию | Описание                          |
| --------------- | ------ | ------------ | --------------------------------- |
| `--pipeline`    | str    | Required     | Имя пайплайна                     |
| `--run-id`      | str    | None         | Опциональный `RUN_ID`             |
| `--manifest-id` | str    | None         | Опциональный `MANIFEST_ID` для immutable checkpoint lookup |
| `--audit-limit` | int    | `100`        | Максимум correlated audit entries |
| `--format`      | choice | `text`       | `text`, `json`, `yaml`            |

Показывает:

- checkpoint metadata and identity anchors;
- correlated run-manifest context;
- compatibility taxonomy;
- bounded audit history for triage.

______________________________________________________________________

### `health` — Health checks

#### `health server` — HTTP health server

```bash
bioetl health server [--host 127.0.0.1] [--port 8000]
bioetl health server -p 8000
```

Docker main stack publishes health/metrics on `127.0.0.1:8000`. Grafana
identity panels use datasource **BioETL Ops HTTP** → this server (not
Quarantine Explorer / `:8081`). Control-plane helpers live under
`/ops/control-plane/*`.

**Endpoints:**

- `GET /health` — общий статус
- `GET /healthz` — alias of `/health` (kube-style liveness/readiness clients)
- `GET /health/live` — Kubernetes liveness probe
- `GET /health/ready` — Kubernetes readiness probe
- `GET /health/providers` — детальный статус провайдеров
- `GET /metrics` — Prometheus text exposition (`bioetl_health_server_scrape_up` plus injected metrics)
- `GET /ops/control-plane/*` — identity / filter-options / validation evidence for Grafana Ops HTTP
- `GET /ops/observability/*` — processed-records and pipeline/workflow run-report helpers
- `GET /ops/quarantine/*` — read-only Silver reject explorer (`filtered-records`, `filtered-stats`, `filter-options`)

#### `health check` — Проверка провайдеров

```bash
bioetl health check [--provider chembl] [--json]
```

Проверяет connectivity и health всех или указанных провайдеров.

**Примеры:**

```bash
bioetl health check
bioetl health check --provider chembl --provider pubchem
bioetl health check -p chembl -p pubchem
bioetl health check --json
```

______________________________________________________________________

### `lock` — Inspect and manage local runtime locks

Inspection and manual release surface for the Local-Only runtime lock files.
This CLI group does **not** represent an inter-process lock manager or external
coordinator.

#### `lock release` — Освобождение блокировки

```bash
bioetl lock release --pipeline <NAME> --run-id <UUID> [--exclusive]
```

> **Внимание:** Используйте только если уверены, что пайплайн не выполняется.

#### `lock check` — Проверка статуса блокировки

```bash
bioetl lock check --pipeline <NAME> --run-id <UUID>
```

______________________________________________________________________

### `maintenance` — Maintenance операции

#### `maintenance vacuum` — VACUUM одной таблицы

```bash
bioetl maintenance vacuum <TABLE> [OPTIONS]
```

| Опция                    | Тип  | По умолчанию | Описание                   |
| ------------------------ | ---- | ------------ | -------------------------- |
| `--retention-days`, `-r` | int  | 7            | Минимальный возраст файлов |
| `--dry-run`              | flag | False        | Предпросмотр               |

**Примеры:**

```bash
bioetl maintenance vacuum chembl.activity
bioetl maintenance vacuum chembl.activity --dry-run
bioetl maintenance vacuum chembl.activity -r 30
```

#### `maintenance vacuum-all` — VACUUM всех таблиц

```bash
bioetl maintenance vacuum-all [OPTIONS]
```

| Опция                    | Тип    | По умолчанию | Описание                      |
| ------------------------ | ------ | ------------ | ----------------------------- |
| `--retention-days`, `-r` | int    | 7            | Минимальный возраст файлов    |
| `--dry-run`              | flag   | False        | Предпросмотр                  |
| `--layer`                | choice | `all`        | Слой: `all`, `silver`, `gold` |

#### `maintenance archive` — Архивирование таблицы

```bash
bioetl maintenance archive <TABLE> <TARGET-PATH> [--remove-source]
```

#### `maintenance bronze-cleanup` — Очистка Bronze

```bash
bioetl maintenance bronze-cleanup [OPTIONS]
```

| Опция                    | Тип  | По умолчанию | Описание                    |
| ------------------------ | ---- | ------------ | --------------------------- |
| `--retention-days`, `-r` | int  | 90           | Удалить файлы старше N дней |
| `--dry-run`              | flag | False        | Предпросмотр                |

#### `maintenance cleanup-preview` — Предпросмотр cleanup scope

```bash
bioetl maintenance cleanup-preview --pipeline <NAME>
```

Показывает dry-run scope для Silver/Gold cleanup по конкретному pipeline без
фактического удаления данных.

| Опция        | Тип | По умолчанию | Описание                                   |
| ------------ | --- | ------------ | ------------------------------------------ |
| `--pipeline` | str | Required     | Имя pipeline (например, `chembl_activity`) |

**Пример:**

```bash
bioetl maintenance cleanup-preview --pipeline chembl_activity
```

#### `maintenance control-plane-lifecycle` — Lifecycle cleanup control-plane artifacts

```bash
bioetl maintenance control-plane-lifecycle [OPTIONS]
```

Планирует или применяет cleanup для `data/output/control`,
`data/output/checkpoints` и `data/output/bronze`. По умолчанию команда работает
в dry-run режиме.

| Опция                                      | Тип    | По умолчанию | Описание                                    |
| ------------------------------------------ | ------ | ------------ | ------------------------------------------- |
| `--retention-days`, `-r`                   | int    | 90           | Удалить unprotected artifacts старше N дней |
| `--apply`                                  | flag   | False        | Применить план удаления                     |
| `--format`                                 | choice | `text`       | Формат вывода: `text`, `json`               |
| `--protected-manifest-id`                  | repeat | None         | Manifest ID, который нельзя удалять         |
| `--protected-run-id`                       | repeat | None         | Run ID, который нельзя удалять              |
| `--protected-effective-config-artifact-id` | repeat | None         | Effective-config artifact ID для защиты     |
| `--protected-lineage-fragment-id`          | repeat | None         | Lineage fragment ID для защиты              |
| `--protected-snapshot-id`                  | repeat | None         | Content-addressed snapshot ID для защиты    |
| `--allow-profile-floor-violation`          | flag   | False        | Allow deletion of stale artifacts required by replay_ready/forensic_grade floors |

**Примеры:**

```bash
bioetl maintenance control-plane-lifecycle --retention-days 90
bioetl maintenance control-plane-lifecycle --retention-days 90 --apply
bioetl maintenance control-plane-lifecycle --format json
```

#### `maintenance plan` — План миграции контракта

```bash
bioetl maintenance plan <PIPELINE> [--format text|json|yaml]
```

Planner-only inspection command для versioned contract rollout. Команда не
выполняет orchestration и не запускает backfill автоматически; она печатает
transition summary, required actions и operator notes для выбранного pipeline.

| Опция      | Тип    | По умолчанию | Описание                              |
| ---------- | ------ | ------------ | ------------------------------------- |
| `--format` | choice | `text`       | Формат вывода: `text`, `json`, `yaml` |

**Примеры:**

```bash
bioetl maintenance plan chembl_activity
bioetl maintenance plan chembl_activity --format json
bioetl maintenance plan chembl_activity --format yaml
```

Типичный planner output включает:

- active contract version и rollout mode;
- read/write/shadow versions;
- migration transitions и migration guides, если они объявлены;
- required actions. Для `affects_hash=true` planner возвращает как минимум:
  `silver_backfill_rebuild`, `gold_backfill_rebuild`,
  `verification_before_cutover`.

______________________________________________________________________

## Переменные окружения

| Переменная               | Описание                       | По умолчанию |
| ------------------------ | ------------------------------ | ------------ |
| `BIOETL_ENV`                            | Окружение (`dev`, `staging`, `prod`) | `dev`   |
| `BIOETL_DATA_DIR`                       | Директория данных                    | `./data` |
| `BIOETL_METRICS_ENABLED`                | Включить Prometheus метрики          | `true`  |
| `BIOETL_METRICS_PORT`                   | Порт для Prometheus                  | `8000`  |
| `BIOETL_OBSERVABILITY__TRACING_ENABLED` | Включить OpenTelemetry tracing       | `false` |

Уровень логов по умолчанию — `INFO`. Для pipeline run используйте `bioetl run --debug`, для шагов workflow — `--log-level`. Переменной окружения для уровня логов нет.

**API-ключи провайдеров:**

- `BIOETL_UNIPROT_API_KEY` — optional higher-throughput UniProt profile
- `BIOETL_OPENALEX_API_KEY` — required for production-like OpenAlex runs
- `BIOETL_SEMANTICSCHOLAR_API_KEY`

______________________________________________________________________

## Exit Codes

Коды возврата определены в `src/bioetl/interfaces/cli/exit_codes.py` по
конвенциям Unix (sysexits.h). Реально CLI эмитит только подмножество —
через `click.exceptions.Exit(ExitCode.…)`, маппинг
`EXCEPTION_EXIT_CODES` и сам Click. Остальные константы зарезервированы в
перечислении, но ни один путь их сейчас не выставляет. Ошибки
использования командной строки обрабатывает Click: usage-ошибки
завершаются кодом `2`, а не `EX_USAGE`.

| Код | Константа          | Статус              | Описание                              |
| --- | ------------------ | ------------------- | ------------------------------------- |
| 0   | OK                 | эмитится            | Успешное выполнение или подтверждённый graceful drain с сохранённым checkpoint |
| 1   | FAIL               | эмитится            | Неспецифицированная ошибка            |
| 2   | — (Click builtin)  | эмитится            | Usage-ошибка Click (не `EX_USAGE`)    |
| 64  | EX_USAGE           | зарезервирован      | Ошибка использования командной строки |
| 65  | EX_DATAERR         | эмитится            | Ошибка формата данных                 |
| 66  | EX_NOINPUT         | эмитится            | Не удалось открыть входные данные     |
| 67  | EX_NOUSER          | зарезервирован      | Адресат неизвестен                    |
| 68  | EX_NOHOST          | зарезервирован      | Имя хоста неизвестно                  |
| 69  | EX_UNAVAILABLE     | зарезервирован      | Сервис недоступен                     |
| 70  | EX_SOFTWARE        | зарезервирован      | Внутренняя ошибка ПО                  |
| 71  | EX_OSERR           | зарезервирован      | Ошибка ОС                             |
| 72  | EX_OSFILE          | зарезервирован      | Отсутствует критический файл ОС       |
| 73  | EX_CANTCREAT       | зарезервирован      | Не удалось создать выходной файл      |
| 74  | EX_IOERR           | зарезервирован      | Ошибка ввода-вывода                   |
| 75  | EX_TEMPFAIL        | эмитится (маппинг)  | Временная ошибка                      |
| 76  | EX_PROTOCOL        | зарезервирован      | Ошибка протокола                      |
| 77  | EX_NOPERM          | зарезервирован      | Отказано в доступе                    |
| 78  | EX_CONFIG          | зарезервирован      | Ошибка конфигурации                   |
| 80  | CONFIG_ERROR       | эмитится            | Ошибка конфигурации пайплайна         |
| 81  | INIT_ERROR         | зарезервирован      | Ошибка инициализации                  |
| 82  | PIPELINE_ERROR     | эмитится            | Ошибка выполнения пайплайна           |
| 83  | DATA_QUALITY_ERROR | эмитится (маппинг)  | Превышен DQ порог                     |
| 84  | LOCK_ERROR         | эмитится (маппинг)  | Отказ захвата, потеря или ошибка проверки блокировки |
| 85  | STORAGE_ERROR      | эмитится            | Ошибка хранилища                      |
| 86  | NETWORK_ERROR      | эмитится (маппинг)  | Сетевая ошибка                        |
| 87  | CHECKPOINT_ERROR   | зарезервирован      | Ошибка checkpoint                     |
| 130 | SIGINT             | эмитится            | Внезапное прерывание Ctrl+C           |
| 143 | SIGTERM            | эмитится (сигнал)   | Внезапное завершение по SIGTERM       |

«эмитится (маппинг)» — код выставляется через
`get_exit_code_for_exception()` при соответствующем доменном исключении;
«эмитится (сигнал)» — код возвращает сама ОС при внезапном завершении
процесса по SIGTERM. После подтверждённого graceful drain и сохранения
checkpoint CLI возвращает `0`; внезапные прерывания и ошибки остаются
ненулевыми. Код `0` в этом случае не означает, что вся запланированная
работа завершена.

______________________________________________________________________

## См. также

- [Running Pipelines](../03-guides/running-pipelines.md) — руководство по запуску
- [Pipeline Configuration](../03-guides/pipeline-configuration.md) — настройка конфигураций
- [Metrics & Monitoring](../03-guides/metrics-monitoring.md) — метрики и мониторинг
- [Troubleshooting](../03-guides/troubleshooting.md) — решение проблем
