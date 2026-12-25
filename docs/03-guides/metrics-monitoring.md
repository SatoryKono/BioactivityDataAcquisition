______________________________________________________________________

Version: 6.3.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-09-25'

______________________________________________________________________

# Metrics & Monitoring Guide

Руководство по настройке и использованию системы метрик и мониторинга в BioETL.

**Версия:** 6.3.0
**Дата обновления:** 2026-04-05

> **Boundary:** this guide focuses on local observability setup, metric
> semantics, and implementation-facing monitoring usage. For shipped operator
> dashboards and alert triage use [Monitoring Guide](../05-operations/01-monitoring-guide.md)
> and [Observability Checklist](../05-operations/runbooks/observability-checklist.md).

______________________________________________________________________

## Обзор

BioETL предоставляет комплексную систему observability:

- **Prometheus Metrics:** Автоматический сбор метрик выполнения
- **Structured Logging:** JSON-логи с correlation ID
- **OpenTelemetry Tracing:** Распределённая трассировка (опционально)
- **Health Checks:** HTTP endpoints для мониторинга состояния

### Canonical operator workflow

Для operator-facing observability discovery используйте один маршрут:

1. `bioetl diagnostics guide` — показать canonical routing по diagnostics surface.
1. `bioetl diagnostics metrics [--json]` — проверить metrics/admin profile:
   текущий metrics endpoint, running/stopped status, tracing/audit flags и
   Pushgateway publication mode.
1. `bioetl diagnostics health [--json]` — проверить provider health.
1. `bioetl diagnostics run --run-id <run-id>` или
   `bioetl diagnostics checkpoint --pipeline <pipeline>` — углубиться в
   run/checkpoint diagnostics.
1. `python -m scripts.engineering.qa report-observability-metric-inventory --json` —
   сверить canonical metric vocabulary между runtime emitters, docs и rules.
1. Сравнить inventory output с
   `grafana/prometheus-rules/bioetl_observability.yml` и shipped Grafana
   dashboard JSON до того, как трактовать missing panel data как runtime outage.

Важно:

- metrics HTTP server startup остаётся auto-managed during normal
  `bioetl run`, `bioetl run-all` и `bioetl run-composite` execution when
  metrics are enabled;
- Pushgateway publication остаётся best-effort on run completion and uses
  replace-style bounded aggregate snapshots;
- canonical `HELP`/`TYPE` metadata comes from the code metric registry and is
  preserved by both direct scrape and Pushgateway publication;
- Prometheus `/api/v1/metadata` is the live verification surface, while the
  shipped container target is `pushgateway:9091` (`localhost:9091` is only the
  host-side publication address);
- `bioetl diagnostics metrics` — canonical operator summary для этих
  auto-managed behaviors.
- `bioetl diagnostics run --run-id <run-id>` показывает bounded trace
  correlation identifiers, когда tracing включён. Команда не формирует URLs
  конкретного tracing UI; при `NoOpTracing` / tracing-disabled окружении она
  сохраняет стабильный нейтральный fallback (`trace_ids: []`,
  `trace_identifiers_available: False`).

### Clock provenance for retained stage snapshots

`bioetl_stage_lag_seconds` is elapsed run time at the terminal flow projection,
assigned to a stage only when its backlog is positive. It is not the age of the
oldest input record and does not keep increasing while retained in Pushgateway.
Ingestion backlog is `max(records_fetched - records_bronze, 0)`; output backlog
is `max(records_silver - records_gold - records_gold_excluded_by_contract, 0)`.

`bioetl_stage_snapshot_observed_timestamp_seconds` records the application clock
of that same projection, with only `pipeline`, `run_type`, and bounded `stage`
labels. Zero is an invalid-clock sentinel. Rehydrating a report must not create
this clock from report completion, file modification or reader startup time.
Older retained groups without the metric remain unverified. `push_time_seconds`
for the exact `job=bioetl` / pipeline / run type identifies publication to the
gateway; a newer backfill publication cannot date an incremental snapshot.
Neither clock establishes the provider's input-record event time or the producing
run identity. Use the supported run-report and ledger detail surfaces when that
evidence exists; do not add run IDs to metric labels.

Despite its historical name, `bioetl_data_freshness_seconds` contains a Unix
run-start processing anchor emitted by successful DQ evaluation. The processing
anchor age and its existing 24h/72h alert bounds do not certify provider event
freshness, completion time, complete entity coverage or current run liveness.
Do not associate this entity-level anchor with another run type's retained stage
snapshot. Grafana's Stage Snapshot Clocks distinguishes these clocks and keeps
missing, invalid and future timestamps UNKNOWN.

#### Observability verification QA

Используйте `report-observability-metric-inventory` как canonical QA surface
для metric drift:

- `direct_live_metrics`: metric families, которые runtime вызывает напрямую
  через canonical metrics API.
- `helper_backed_live_metrics`: metric families, которые проходят через helper
  или wrapper path, но всё ещё реально live.
- `registry_only_metrics`: runtime-registered metric families без
  обнаруженного runtime emission path.
- `dead_metrics`: строгий поднабор `registry_only_metrics`, для которого в repo
  не осталось ни runtime, ни docs, ни rules evidence.
- recording-rule operator metrics декларируются отдельно через
  `configs/quality/observability_metric_declarations.yaml`, поэтому не должны
  появляться в `documented_without_registry` / `rules_without_registry`.
- `documented_without_runtime` / `ruled_without_runtime`: published operator
  surfaces, которые всё ещё ссылаются на registered family без live runtime
  emission path.

### Архитектура Observability

```
┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│   Application    │    │  Infrastructure  │    │    External      │
│   (Pipeline)     │    │   (Adapters)     │    │   (Prometheus)   │
├──────────────────┤    ├──────────────────┤    ├──────────────────┤
│ PipelineObserver │───▶│ PrometheusMetrics│───▶│ :8000/metrics    │
│ BatchMetrics     │    │ UnifiedLogger    │    │ Grafana          │
│ DQ Service       │    │ OpenTelemetry    │    │ AlertManager     │
└──────────────────┘    └──────────────────┘    └──────────────────┘
```

______________________________________________________________________

## Конфигурация

### Переменные окружения

| Переменная                              | Описание                       | По умолчанию |
| --------------------------------------- | ------------------------------ | ------------ |
| `BIOETL_OBSERVABILITY__METRICS_ENABLED` | Включить Prometheus метрики    | `true`       |
| `BIOETL_METRICS_PORT`                   | Порт для Prometheus endpoint   | `8000`       |
| `BIOETL_OBSERVABILITY__TRACING_ENABLED` | Включить OpenTelemetry tracing | `false`      |

### Включение/отключение

```bash
# Включить метрики (по умолчанию)
export BIOETL_OBSERVABILITY__METRICS_ENABLED=true
export BIOETL_METRICS_PORT=8000

# Tracing остаётся opt-in
export BIOETL_OBSERVABILITY__TRACING_ENABLED=true

# Отключить метрики
export BIOETL_OBSERVABILITY__METRICS_ENABLED=false
```

> **Note:** Prometheus metrics включены по settings default, но OpenTelemetry tracing
> в текущем runtime выключен по умолчанию и активируется только явным
> `BIOETL_OBSERVABILITY__TRACING_ENABLED=true`.
>
> Для short-lived pipeline runs BioETL теперь дополнительно делает best-effort
> публикацию текущего registry в локальный Pushgateway (`localhost:9091` по
> умолчанию). Это снижает риск потери post-run метрик между scrape-циклами
> Prometheus. Grouping labels ограничены `pipeline` и `run_type`; runtime
> использует replace-style `push_to_gateway`, а cleanup выполняется через
> `delete_metrics_from_gateway` / `delete_from_gateway`. `run_id`,
> `record_id`, `payload_hash`, raw paths/URLs и другие forensic anchors
> остаются в manifest/ledger/CLI/explorer surfaces.

Полный process registry публикуется отдельными заменяемыми снимками для
каждой пары `pipeline` / `run_type`. Метрики только с `pipeline` (например,
ledger) имеют одну отдельную группу, чтобы не дублироваться при публикации
workflow. Метрики с label `workflow` используют job
`bioetl_workflow_<workflow>`; обычный pipeline run не заменяет эту группу.
Названия workflow берутся из конфигурации; Run ID в job/grouping не добавляется.
Повторный `incremental` поэтому сохраняет опубликованные серии `backfill`.
Проверка integrity сохранённых manifest/ledger публикуется в отдельный job
`bioetl_control_plane`: её сканирование других типов запуска не заменяет
их runtime-снимки.
Pushgateway сохраняет последние снимки: наличие серии само по себе не доказывает
свежесть запуска, для этого проверяются реальные timestamps и артефакты.
Для итогового verdict возраст gateway-публикации является справочным.
Отсутствующий, нулевой или будущий `push_time_seconds` даёт `UNKNOWN`;
старый корректный timestamp не отменяет последнее наблюдение. Отдельные
`pipeline` / `run_type` и workflow не обновляют свежесть друг друга. Исторические
таблицы выбранного Run ID сохраняют собственные оценки evidence.

Contract-evidence sidecar записывается после получения lock из контекста запуска,
содержащего manifest и контрактные anchors. Контекст обработки записей этих
полей не содержит. `resume_requested` и lock owner берутся из реального запуска;
неприменимость lock явно фиксируется. Отсутствующие sidecars старых запусков
не восстанавливаются выдуманными значениями.

Overview связывает общий статус многопайплайнового workflow с его pipeline
через `bioetl_workflow_pipeline_expected`, поскольку его `pipeline_context`
равен `unknown`. Без опубликованного результата workflow статус остаётся
`UNKNOWN`; успешный самостоятельный pipeline не подменяет результат workflow.
>
> Адрес задаётся через `BIOETL_PUSHGATEWAY_URL`: для процесса на хосте
> `http://localhost:9091`, в общей Docker-сети — `http://pushgateway:9091`.
> Workflow публикует полный registry в `finally` после успеха, ошибки или
> отмены; это включает многопайплайновый workflow. Нулевые исходы операций
> manifest/ledger измеряются в процессе, а отсутствие raw ledger-серии
> повышает `bioetl_control_plane_telemetry_missing_5m` даже при наличии
> других метрик pipeline.

______________________________________________________________________

## Prometheus Metrics

### Правила расширения MetricsPort (Implementation MUST)

- **НЕ создавать** новый порт `domain/ports/metrics.py`.
- Расширять существующий контракт `MetricsPort` только в
  `src/bioetl/domain/ports/observability/__init__.py`
  и профильных модулях `src/bioetl/domain/ports/observability/*.py`.
- В текущем проекте используется единый подход: **generic metrics API**.
  Новые метрики добавляются через стандартные методы
  `observe_histogram()` / `increment_counter()` / `set_gauge()` с
  нормализованными строковыми именами.
- Для каждой новой метрики обязательно:
  1. определить объект метрики в
     `src/bioetl/infrastructure/observability/_metrics_defs_*.py`,
  1. зарегистрировать её в `HISTOGRAMS` / `COUNTERS` / `GAUGES` в
     `src/bioetl/infrastructure/observability/prometheus_metrics.py`.

> Если в будущем потребуется typed API, helper-методы добавляются в
> `MetricsPort` во facade `observability/__init__.py` и синхронно
> реализуются в Prometheus и NoOp реализациях без дублирования интерфейсов.

### Доступ к метрикам

После запуска пайплайна метрики доступны на HTTP endpoint:

```bash
# Запуск пайплайна
bioetl run --pipeline chembl_activity

# В другом терминале
curl http://localhost:8000/metrics | grep bioetl_
```

> Примечание: в Prometheus имена метрик в BioETL используют snake_case
> (`bioetl_*`), а не kebab-case.

### Каталог метрик

#### Pipeline Metrics (MUST)

| Метрика                            | Тип       | Labels                            | Описание                |
| ---------------------------------- | --------- | --------------------------------- | ----------------------- |
| `bioetl_pipeline_duration_seconds` | Histogram | pipeline, stage, status, run_type | Длительность выполнения |
| `bioetl_records_processed_total`   | Counter   | pipeline, stage, run_type         | Обработанные записи     |
| `bioetl_record_flow_records_total` | Counter   | pipeline, run_type, flow_stage    | Bounded flow-проекция fetched/bronze/silver/gold/filtered_out/quarantined |
| `bioetl_record_flow_invariants_total` | Counter | pipeline, run_type, invariant, status | Terminal invariants для `fetched_equals_bronze`, `bronze_partitioned`, `silver_gold_monotonic` |
| `bioetl_stage_records_total`       | Counter   | pipeline, run_type, stage, outcome | Canonical stage-model projection для input/ingestion/transform/validation/storage/output plus record-accounting outcomes (`bronze/records`, `silver/valid|quarantined|skipped|filtered_out|deduplicated`, `gold/written|quarantined|skipped|excluded_by_contract|deduplicated`) |
| `bioetl_stage_backlog_records`     | Gauge     | pipeline, run_type, stage         | Текущий bounded backlog по canonical stage |
| `bioetl_stage_lag_seconds`         | Gauge     | pipeline, run_type, stage         | Текущий bounded lag для unresolved stage backlog |
| `bioetl_batch_lifecycle_events_total` | Counter | pipeline, run_type, event, stage, status | Bounded batch lifecycle events for `created` / `written` / `failed` |
| `bioetl_batch_lifecycle_records_total` | Counter | pipeline, run_type, event, stage, status | Record counts projected through the same bounded batch lifecycle labels |
| `bioetl_workflow_pipeline_verdict_status` | Recording rule | pipeline, run_type | Workflow dashboard pipeline verdict: `0=OK`, `1=WARN`, `2=CRIT`; failed-run increments fail closed over later success |
| `bioetl_errors_total`              | Counter   | pipeline, stage, error_code       | Количество ошибок       |
| `bioetl_batch_size_records`        | Histogram | pipeline, stage                   | Размер батчей           |
| `bioetl_pipeline_runs_total`       | Counter   | pipeline, run_type, status        | Количество запусков     |

`BatchStatus` remains a domain aggregate invariant, not a runtime metric source:
runtime observability must use `bioetl_batch_lifecycle_events_total` and
`bioetl_batch_lifecycle_records_total` until the write path explicitly adopts
the aggregate transitions.

#### Processed Records Reconciliation Rules

Dashboard `Processed Records` panels use recording rules derived from
`bioetl_stage_records_total`, not `$__range` throughput counters:

| Rule family | Labels | Назначение |
| --- | --- | --- |
| `bioetl_processed_records_*_current` | `pipeline,run_type` | Current 15m Bronze/Silver/Gold accounting rows and deltas. |
| `bioetl_processed_records_reconciliation_status` | `pipeline,run_type` | `0=UNKNOWN`, `1=OK`, `2=DEGRADED`, `3=FAILING` reconciliation status. Missing accounting series remain UNKNOWN/no-data, not OK. |

These rules MUST NOT add `run_id`, manifest IDs, payload hashes, raw file paths,
or raw error messages as Prometheus labels.

#### Data Quality Metrics

| Метрика                               | Тип       | Labels                                   | Описание                                                                                  |
| ------------------------------------- | --------- | ---------------------------------------- | ----------------------------------------------------------------------------------------- |
| `bioetl_dq_records_quarantined_total` | Counter   | pipeline, error_type, run_type           | Карантинные записи                                                                        |
| `bioetl_dq_check_duration_ms`         | Histogram | pipeline                                 | Длительность DQ проверок                                                                  |
| `bioetl_dq_validation_failures_total` | Counter   | pipeline, stage, severity                | Превышения DQ порогов; `severity` использует bounded vocabulary `soft_fail` / `hard_fail` |
| `bioetl_dq_validation_score`          | Gauge     | pipeline, entity                         | Оценка валидности (0.0-1.0)                                                               |
| `bioetl_dq_dispositions_total`        | Counter   | pipeline, stage, disposition, terminal_status | Bounded DQ disposition outcomes with terminal correlation for `pass` / `quarantine` / `hard_fail` paths |
| `bioetl_dq_anomaly_detected`          | Counter   | pipeline, metric, severity, anomaly_type | Обнаруженные аномалии                                                                     |
| `bioetl_data_freshness_seconds`       | Gauge     | pipeline, entity                         | Unix timestamp последнего successful ingestion; lag вычисляется как `time() - metric`     |
| `bioetl_dq_baseline_updated`          | Counter   | pipeline, metric                         | Обновления baseline                                                                       |
| `bioetl_dq_baseline_samples`          | Gauge     | pipeline, metric                         | Семплы в baseline                                                                         |

### Publication vocabulary drift

- `bioetl_publication_raw_vocab_unknown_total` tracks provider-native
  publication vocabulary values that were intentionally preserved because they
  are outside the reviewed raw registry in
  `configs/vocab/publication_controlled.yaml`.
- Labels are intentionally bounded to `pipeline`, `provider`, `field`, and
  `handling`. Raw lexemes are never emitted as metric labels.
- Current bounded providers/fields are:
  - `crossref.publication_type`
  - `openalex.publication_type`
  - `openalex.type_crossref`
  - `pubmed.publication_types`
  - `pubmed.publication_status`
  - `semanticscholar.publication_types`
- Triage path for a non-zero series:
  1. confirm the spike in `/metrics` or Prometheus;
  1. compare the affected provider/field against
     `configs/vocab/publication_controlled.yaml`;
  1. inspect tracked fixture inventories via
     `tests/integration/config/test_publication_controlled_vocab_parity.py` and
     `tests/integration/config/test_publication_nested_vocabulary_inventory.py`;
  1. if the provider introduced a legitimate new token, update the reviewed
     registry and keep `preserve_unknown: true` for forward compatibility.

### Silver filter rejects: operator semantics

- Для high-level operator summary используйте Prometheus/Grafana signal
  `bioetl_records_processed_total{stage="filtered_out"}`.
- Для coarse quarantine family signal используется bounded label metric
  `quarantine_records_total{reason="filtered_out_silver"}`.
- Этот label intentionally coarse и не должен расширяться raw free-text причинами,
  `message`, или неограниченными значениями полей.
- Exact reason analytics по `reason_code`, `rule_type`, `field`, `operator`
  должны идти через quarantine-derived aggregation или CLI, а не через
  Prometheus labels.
- Для operator-grade bounded dashboard summary используется отдельная metric family
  `bioetl_silver_filter_rejections_total{pipeline,run_type,reason_code,rule_type,field}`.
  Эта метрика не использует `message` и нормализует labels к reviewable bounded
  vocabulary; неизвестные значения схлопываются в `other`.
- `bioetl_record_flow_records_total` даёт bounded flow-projection для
  `fetched`, `bronze`, `silver`, `gold`, `filtered_out`, `quarantined`.
  Это observability projection, а не замена control-plane или quarantine source of truth.
- `bioetl_record_flow_invariants_total` публикует bounded terminal outcomes
  для conservation-law style checks поверх flow projection. Это runtime signal
  для alerts/rules, а не forensic source of truth.
- `bioetl_stage_records_total`, `bioetl_stage_backlog_records`,
  `bioetl_stage_lag_seconds` формируют canonical stage-model surface для
  `input`, `ingestion`, `transform`, `validation`, `storage`, `output`.
- Record-level drilldown для Silver rejects остаётся задачей quarantine CLI:
  `bioetl quarantine stats --pipeline <name> --error-code FILTERED_OUT_SILVER`
  и `bioetl quarantine inspect --pipeline <name> --error-code FILTERED_OUT_SILVER`.

#### Circuit Breaker Metrics

| Метрика                                | Тип     | Labels  | Описание                                  |
| -------------------------------------- | ------- | ------- | ----------------------------------------- |
| `bioetl_circuit_breaker_state`         | Gauge   | adapter | Состояние (0=closed, 1=half-open, 2=open) |
| `bioetl_circuit_breaker_trips_total`   | Counter | adapter | Количество срабатываний                   |
| `bioetl_circuit_breaker_success_total` | Counter | adapter | Успешные вызовы                           |
| `bioetl_circuit_breaker_failure_total` | Counter | adapter | Неуспешные вызовы                         |

#### Pipeline Lifecycle Metrics

| Метрика                         | Тип       | Labels                     | Описание                   |
| ------------------------------- | --------- | -------------------------- | -------------------------- |
| `bioetl_pipeline_runs_total`    | Counter   | pipeline, run_type, status | Количество запусков        |
| `bioetl_phase_duration_seconds` | Histogram | pipeline, phase, status    | Длительность фаз lifecycle |

#### Control Plane & Traceability Metrics

| Метрика                                        | Тип       | Labels                                   | Описание                                                                                                  |
| ---------------------------------------------- | --------- | ---------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `bioetl_control_plane_manifest_writes_total`   | Counter   | pipeline, run_type, status               | Попытки записи immutable run manifest                                                                     |
| `bioetl_control_plane_ledger_appends_total`    | Counter   | pipeline, event_type, status             | Попытки append в run ledger                                                                               |
| `bioetl_control_plane_terminal_events_total`   | Counter   | pipeline, terminal_status                | Terminal run outcomes, mirrored from persisted run-ledger entries for `success` / `failed` / `shutdown`  |
| `bioetl_manifest_ledger_integrity_ratio`       | Gauge     | pipeline, run_type, integrity_type       | Доли `consistent` / `inconsistent` среди manifest, для которых ledger ожидается; при нулевом denominator healthy-ряд не публикуется |
| `bioetl_replay_reconstructability_events_total` | Counter  | pipeline, replay_capability, strict_requirement, status | Bounded replay reconstructability decisions emitted during manifest assembly                               |
| `bioetl_replay_duplicate_overwrite_risk_total` | Counter   | pipeline, run_type, risk_type            | Принятые replay manifest с bounded `duplicate` / `overwrite` риском; после durable accept обе серии инициализируются через `inc(0)` |
| `bioetl_checkpoint_compatibility_events_total` | Counter   | pipeline, disposition                    | Исходы compatibility policy при resume                                                                    |
| `bioetl_checkpoint_load_events_total`          | Counter   | pipeline, status                         | Bounded runtime/composite checkpoint load decisions during resume paths                                   |
| `bioetl_checkpoint_operator_operations_total`  | Counter   | operation, status                        | Bounded checkpoint admin actions for `list` / `get` / `delete` workflows                                  |
| `bioetl_checkpoint_operator_duration_seconds`  | Histogram | operation, status                        | Latency of checkpoint admin/operator workflows                                                            |
| `bioetl_checkpoint_save_events_total`          | Counter   | pipeline, operation, status              | Исходы checkpoint save paths (`periodic`, `exception`, `shutdown`, `manual`, composite stage transitions) |
| `bioetl_checkpoint_save_duration_seconds`      | Histogram | pipeline, operation, status              | Длительность checkpoint save operations                                                                   |
| `bioetl_lineage_fragments_emitted_total`       | Counter   | pipeline, layer, status                  | Попытки публикации lineage fragments                                                                      |
| `bioetl_lineage_refs_missing_total`            | Counter   | pipeline, layer, ref_type                | Missing upstream lineage references during persistence                                                    |
| `bioetl_composite_source_selection_total`      | Counter   | pipeline, decision_type, selected_source | Low-cardinality composite source-selection decisions during composite persistence                         |
| `bioetl_output_artifact_publication_events_total` | Counter | pipeline, stage, status                | Bounded output artifact publication outcomes for medallion metadata sidecars                             |
| `bioetl_control_plane_reads_total`             | Counter   | store, operation, status                 | Срез успехов/промахов/провалов manifest/ledger/lineage lookup-путей                                       |
| `bioetl_metrics_publication_events_total`      | Counter   | pipeline, run_type, target, status       | Best-effort metrics publication attempts for endpoint / Pushgateway and their bounded outcomes             |
| `bioetl_observability_runtime_status`          | Gauge     | pipeline, component, mode                | Active runtime mode for `logger`, `metrics`, `tracing`, `audit`, and `dq_monitor` components              |
| `bioetl_composite_phase_records_total`         | Counter   | pipeline, phase, outcome                 | Bounded composite-phase record counters for `seed`, `dependencies`, `enrichment`, `merge`                 |
| `bioetl_composite_phase_errors_total`          | Counter   | pipeline, phase, error_kind              | Bounded composite-phase error counters (`failed`, `timeout`, `record_error`)                              |
| `bioetl_composite_phase_loss_total`            | Counter   | pipeline, phase, loss_kind               | Bounded composite-phase loss counters (`unwritten`, `not_found`, `partially_enriched`, `quarantined`)     |
| `bioetl_composite_phase_retries_total`         | Counter   | pipeline, phase, retry_kind              | Bounded composite-phase retry/resume counters                                                              |

> Guardrail: для control-plane/traceability метрик нельзя использовать
> `run_id`, `manifest_id`, paths и другие high-cardinality идентификаторы как
> Prometheus labels. Детализация по конкретному запуску выполняется через
> `bioetl run-manifest show ...`, а не через labels.
>
> `selected_source` для `bioetl_composite_source_selection_total` остаётся
> допустимым label, потому что это bounded provider/source vocabulary, а не
> per-run или per-record идентификатор.

`bioetl_manifest_ledger_integrity_ratio` обновляется bounded full-catalog
reconciliation на startup/periodic refresh, а не при каждом append и не во
время Prometheus scrape. Consistent означает: ledger непуст, первый и
единственный `manifest_created` идёт первым, все entries совпадают с
`manifest_id` / `run_id`, а run-id index возвращает тот же append order.
Manifest с явным `run_ledger_enabled=false` исключаются; для legacy manifest
без флага действует default `true`.

Дополнительный контрольный экран `bioetl-control-plane-v1.json` собирает
агрегированные панели по manifest write failures, ledger append failures,
checkpoint compatibility и read failures. Основной операторский alert для
чтений — `BioETLControlPlaneReadFailureRate` — перебрасывает в
`docs/05-operations/runbooks/observability-checklist.md`, если доля провалов
чтений по store/operation превышает 5% за 30 минут.

#### Transformer Metrics

| Метрика                             | Тип       | Labels                            | Описание                   |
| ----------------------------------- | --------- | --------------------------------- | -------------------------- |
| `bioetl_transform_duration_seconds` | Histogram | provider, entity_type             | Длительность трансформации |
| `bioetl_transform_errors_total`     | Counter   | provider, entity_type, error_type | Ошибки трансформации       |

#### Storage Metrics

| Метрика                                   | Тип       | Labels           | Описание                                                                                                                          |
| ----------------------------------------- | --------- | ---------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `bioetl_vacuum_files_removed_total`       | Counter   | table, layer     | Удалённые файлы                                                                                                                   |
| `bioetl_bronze_write_duration_seconds`    | Histogram | provider, entity | Длительность записи Bronze                                                                                                        |
| `bioetl_bronze_records_written_total`     | Counter   | provider, entity | Записи в Bronze                                                                                                                   |
| `bioetl_bronze_bytes_written_total`       | Counter   | provider, entity | Байты в Bronze                                                                                                                    |
| `bioetl_policy_violations_total`          | Counter   | layer, mode      | Нарушения политик                                                                                                                 |
| `bioetl_silver_validation_failures_total` | Counter   | table, pipeline  | Canonical Silver Pandera validation failures; increments on failed Silver schema validation outcome before `SchemaViolationError` |

#### Audit Traceability Metrics

| Метрика                               | Тип       | Labels                   | Описание                                    |
| ------------------------------------- | --------- | ------------------------ | ------------------------------------------- |
| `bioetl_audit_write_events_total`     | Counter   | layer, operation, status | Outcomes file-backed audit write operations |
| `bioetl_audit_write_duration_seconds` | Histogram | layer, operation, status | Latency of audit write operations           |
| `bioetl_audit_query_events_total`     | Counter   | layer_filter, status     | Outcomes audit inspection/query workflows   |
| `bioetl_audit_query_duration_seconds` | Histogram | layer_filter, status     | Latency of audit inspection/query workflows |

Guardrail:

- audit metrics remain low-cardinality;
- `run_id`, `table_name`, filesystem paths, and record identifiers must not be
  exposed as Prometheus labels for audit families;
- record-level drilldown stays in audit files and CLI inspection paths rather
  than metric labels.

#### Input Filter Metrics

| Метрика                                   | Тип     | Labels                | Описание            |
| ----------------------------------------- | ------- | --------------------- | ------------------- |
| `bioetl_filter_ids_loaded_total`          | Counter | pipeline, source_kind | Загруженные ID      |
| `bioetl_filter_ids_duplicates_total`      | Counter | pipeline, source_kind | Дубликаты ID        |
| `bioetl_filter_combinations_loaded_total` | Counter | pipeline, source_kind | Комбинации фильтров |

`source_kind` в этих family должен использовать bounded vocabulary
(`csv_single_column`, `csv_multi_column`, `direct_ids`, `direct_multi_ids`, `other`).
Raw paths остаются в логах/manifest surfaces, а не в Prometheus labels.
shape — normalized basename token (`activity_ids.csv`), неизвестные или
неразборчивые значения схлопываются в `unknown`.

#### Health Check Metrics

| Метрика                                | Тип       | Labels              | Описание                                                  |
| -------------------------------------- | --------- | ------------------- | --------------------------------------------------------- |
| `bioetl_health_check_status`           | Gauge     | component           | Статус (0=unknown, 1=healthy, 2=degraded)                 |
| `bioetl_pipeline_health_check_passed`  | Gauge     | pipeline, component | Статус компонента                                         |
| `bioetl_provider_health_status`        | Gauge     | provider            | Статус провайдера                                         |
| `bioetl_health_check_duration_seconds` | Histogram | pipeline            | Длительность health check                                 |
| `bioetl_health_check_latency_seconds`  | Histogram | provider            | Латентность health check                                  |
| `bioetl_health_check_success_total`    | Counter   | provider            | Health checks со статусом `HEALTHY`                       |
| `bioetl_health_check_degraded_total`   | Counter   | provider            | Health checks со статусом `DEGRADED`                      |
| `bioetl_health_check_failures_total`   | Counter   | provider            | Health checks со статусом `UNHEALTHY` или probe-exception |

#### Preflight Metrics

| Метрика                           | Тип   | Labels   | Описание                        |
| --------------------------------- | ----- | -------- | ------------------------------- |
| `bioetl_infrastructure_validated` | Gauge | pipeline | Статус валидации инфраструктуры |

#### Adapter / HTTP Metrics

| Метрика                                    | Тип       | Labels                       | Описание                   |
| ------------------------------------------ | --------- | ---------------------------- | -------------------------- |
| `bioetl_adapter_request_duration_seconds`  | Histogram | provider, endpoint           | Длительность API-запросов  |
| `bioetl_adapter_requests_total`            | Counter   | provider, endpoint, status   | Количество API-запросов    |
| `bioetl_adapter_batch_size`                | Histogram | provider, endpoint           | Размер ответов             |
| `bioetl_adapter_dropped_duplicates_total`  | Counter   | provider, entity_type        | Дупликаты отброшенные      |
| `bioetl_http_request_duration_seconds`     | Histogram | provider, method, status     | Длительность HTTP-запросов |
| `bioetl_http_retries_total`                | Counter   | provider, method             | HTTP retry-попытки         |
| `bioetl_http_request_errors_total`         | Counter   | provider, method, error_type | Ошибки HTTP                |
| `bioetl_data_source_retries_total`         | Counter   | provider, operation          | Retry data source          |
| `bioetl_data_source_retry_exhausted_total` | Counter   | provider, operation          | Retry исчерпан             |

#### Rate Limiter Metrics

| Метрика                                | Тип       | Labels   | Описание         |
| -------------------------------------- | --------- | -------- | ---------------- |
| `bioetl_rate_limiter_tokens_available` | Gauge     | provider | Доступные токены |
| `bioetl_rate_limiter_wait_seconds`     | Histogram | provider | Время ожидания   |

#### Shutdown Metrics

| Метрика                     | Тип     | Labels | Описание            |
| --------------------------- | ------- | ------ | ------------------- |
| `bioetl_shutdown_initiated` | Counter | reason | Инициация shutdown  |
| `bioetl_shutdown_completed` | Counter | reason | Завершение shutdown |

### Примеры PromQL запросов

```promql
# Rate обработки записей за 5 минут
rate(bioetl_records_processed_total{pipeline="chembl_activity"}[5m])

# 95-й перцентиль длительности пайплайна
histogram_quantile(
  0.95,
  sum by (le, pipeline, stage) (
    rate(bioetl_pipeline_duration_seconds_bucket[5m])
  )
)

# Количество ошибок за час
increase(bioetl_errors_total[1h])

# Текущее состояние Circuit Breaker
bioetl_circuit_breaker_state{adapter="chembl"}

# Процент карантинных записей по pipeline
sum by (pipeline) (rate(bioetl_dq_records_quarantined_total[5m])) /
clamp_min(sum by (pipeline) (rate(bioetl_records_processed_total[5m])), 1) * 100
```

______________________________________________________________________

## Structured Logging

### Log Schema

Все логи следуют единой схеме с обязательными полями:

| Поле       | Обязательно | Описание                                  |
| ---------- | ----------- | ----------------------------------------- |
| `timestamp` | MUST   | ISO timestamp                                        |
| `level`     | MUST   | Log level (DEBUG, INFO, WARNING, ERROR)              |
| `run_id`    | MUST   | UUID correlation ID                                  |
| `pipeline`  | MUST   | Имя пайплайна                                        |
| `stage`     | SHOULD | `preflight`, `execution`, `postrun`, `cleanup`, etc. |
| `event`     | MUST   | Описание события                                     |

### Пример лога

```json
{
  "timestamp": "2026-01-26T10:30:45.123456Z",
  "level": "INFO",
  "run_id": "550e8400-e29b-41d4-a716-446655440000",
  "pipeline": "chembl_activity",
  "stage": "preflight",
  "event": "Fetching records",
  "offset": 0,
  "limit": 100,
  "batch_size": 100
}
```

### Уровни логирования

| Уровень   | Использование                                   |
| --------- | ----------------------------------------------- |
| `DEBUG`   | Детальная информация для troubleshooting        |
| `INFO`    | Нормальные операции (default)                   |
| `WARNING` | Предупреждения (DQ soft threshold, rate limits) |
| `ERROR`   | Ошибки, требующие внимания                      |

### Настройка уровня

```bash
bioetl run --pipeline chembl_activity --debug
```

______________________________________________________________________

## OpenTelemetry Tracing

### Включение

```bash
export BIOETL_OBSERVABILITY__TRACING_ENABLED=true
```

### Span Hierarchy

```
pipeline-execution
├── batch-0
│   ├── fetch-records
│   ├── transform
│   ├── write-bronze
│   ├── write-silver
│   └── write-gold
├── batch-1
│   └── ...
└── finalize
    ├── vacuum
    └── checkpoint
```

### Span Attributes

| Span                 | Attributes                              |
| -------------------- | --------------------------------------- |
| `pipeline-execution` | pipeline, run_id, entity_type, run_type |
| `batch-{n}`          | batch_id, record_count, start_index     |
| `write-{layer}`      | batch_id, record_count                  |
| `transform`          | silver_count, gold_count                |

### Экспорт трассировки

По умолчанию используется OTLP exporter. Для локальной разработки доступен ConsoleExporter:

```bash
# Production (OTLP)
export OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4317

# Optional BYO Tempo/collector over plaintext gRPC (not part of default shipping stack)
export OTEL_EXPORTER_OTLP_ENDPOINT=localhost:4317
# OTEL_EXPORTER_OTLP_INSECURE=true выставляется автоматически,
# если endpoint указывает на localhost collector/Tempo и override не задан.
# Note: Grafana Tempo Explore handoffs are removed from shipped dashboards (2026-07-23).

# Development (Console)
# Настраивается автоматически при отсутствии OTLP endpoint
```

______________________________________________________________________

## Health Checks

### Health Server

При выполнении пайплайна автоматически запускается HTTP health server:

```bash
# Pipeline health/metrics server (default host/port per CLI; Docker main uses :8000)
bioetl run --pipeline chembl_activity

# Кастомный порт
bioetl run --pipeline chembl_activity --health-port 9090

# Отключить
bioetl run --pipeline chembl_activity --no-health-server
```

### Endpoints

| Endpoint                | Описание           | Response                     |
| ----------------------- | ------------------ | ---------------------------- |
| `GET /health`           | Общий статус       | `{"status": "healthy"}`      |
| `GET /health/live`      | Liveness probe     | `{"status": "alive"}`        |
| `GET /health/ready`     | Readiness probe    | `{"status": "ready"}`        |
| `GET /health/providers` | Статус провайдеров | `{"chembl": "healthy", ...}` |

### Standalone Health Server

Для отдельного мониторинга без запуска пайплайна:

```bash
bioetl health server --host 0.0.0.0 --port 8000
```

Grafana identity panels (opt-in monitoring) use datasource **BioETL Ops HTTP**
against this server. Loki/Tempo/Quarantine Explorer are not part of the shipping
stack — see
`docs/05-operations/runbooks/monitoring-surface-reduction-2026-07-23.md`.

### CLI Health Check

```bash
# Проверить все провайдеры
bioetl health check

# Проверить конкретные провайдеры
bioetl health check --provider chembl --provider pubchem

# JSON output
bioetl health check --json
```

______________________________________________________________________

## Alerting

### Рекомендуемые пороги

| Метрика                                    | Условие                                                | Severity |
| ------------------------------------------ | ------------------------------------------------------ | -------- |
| `bioetl_circuit_breaker_state == 2`        | > 5 min                                                | Critical |
| `bioetl_errors_total` rate                 | > 10/min                                               | Warning  |
| `bioetl_dq_records_quarantined_total` rate | > 5% and \<=20% of processed, with >=20 bronze records | Warning  |
| `bioetl_dq_records_quarantined_total` rate | > 20% of processed, with >=20 bronze records           | Critical |
| `bioetl_pipeline_duration_seconds`         | > 95th percentile + 50%                                | Warning  |
| `bioetl_health_check_status == 0`          | > 1 min                                                | Critical |
| `time() - bioetl_data_freshness_seconds`   | > 24h and \<=72h                                       | Warning  |
| `time() - bioetl_data_freshness_seconds`   | > 72h                                                  | Critical |
| `bioetl_data_source_retry_exhausted_total` | 1-2 exhaustions in 1h                                  | Warning  |
| `bioetl_data_source_retry_exhausted_total` | >=3 exhaustions in 1h                                  | Critical |

Smoke baseline для этих границ закреплён в
`tests/integration/test_prometheus_rules_config.py`, чтобы warning/critical окна
не начинали перекрываться при последующих правках rule pack.

### Пример Alertmanager правил

```yaml
groups:
  - name: bioetl
    rules:
      - alert: CircuitBreakerOpen
        expr: bioetl_circuit_breaker_state == 2
        for: 5m
        labels:
          severity: critical
        annotations:
          summary: "Circuit breaker open for {{ $labels.adapter }}"

      - alert: HighErrorRate
        expr: |
          sum by (pipeline) (rate(bioetl_errors_total[5m]))
          /
          clamp_min(
            sum by (pipeline) (rate(bioetl_records_processed_total[5m])),
            1
          ) > 0.05
        for: 5m
        labels:
          severity: warning
        annotations:
          summary: "High error rate for {{ $labels.pipeline }}"

      - alert: HighQuarantineRate
        expr: |
          sum by (pipeline) (rate(bioetl_dq_records_quarantined_total[5m])) /
          clamp_min(sum by (pipeline) (rate(bioetl_records_processed_total[5m])), 1) > 0.05
        for: 10m
        labels:
          severity: warning
        annotations:
          summary: "High quarantine rate for {{ $labels.pipeline }}"
```

______________________________________________________________________

## Grafana Dashboard

### Рекомендуемый Dashboard UID

При создании дашбордов используйте: `bioetl_pipeline-metrics`

### Основные панели

1. **Pipeline Overview**

   - Количество запусков по статусу
   - Длительность выполнения (histogram)
   - Обработанные записи (counter)

1. **Data Quality**

   - Карантинные записи
   - DQ validation score
   - Anomaly detection

1. **Circuit Breaker**

   - Состояние по провайдерам
   - Количество срабатываний
   - Success/Failure rate

1. **Performance**

   - Batch size distribution
   - Write duration by layer
   - VACUUM duration

### DQ lifecycle metrics

- `bioetl_dq_context_build_failures_total` tracks failures while building dataframe context for DQ reports.
- `bioetl_dq_report_skipped_total` tracks layer-specific DQ report skips with bounded reasons.
- `bioetl_dq_report_generated_total` tracks successfully generated Bronze/Silver/Gold DQ reports.

Use these counters together with `2. Runtime` when DQ reports appear to be missing:
they let you distinguish between context-build failures, expected skips, and
successful report generation without relying only on warning logs.

### Trace coverage metric

- `bioetl_traced_runs_total` tracks pipeline runs that started with a real tracing implementation.

Use this counter together with `2. Pipeline Diagnostics` and your **optional**
BYO tracing backend (OTLP collector / Tempo — not shipped in default monitoring):

- `Trace-enabled Runs (24h) = 0` means empty trace storage is expected for the selected pipeline/run_type window.
- `Trace-enabled Runs (24h) > 0` plus empty storage usually means a broken tracing/export path rather than an intentionally untraced run.

### Checkpoint recovery tracing

- `checkpoint_save` spans are emitted by both ordinary and composite checkpoint
  save paths when tracing is enabled.
- Bounded checkpoint tracing attributes are intentionally shared across these
  paths:
  - bioetl.pipeline
  - `bioetl.checkpoint.operation`
  - `bioetl.checkpoint.scope`
  - `bioetl.checkpoint.status`
- `bioetl.checkpoint.operation` remains bounded to the published save families
  such as `periodic`, `exception`, `shutdown`, `manual`, and composite stage
  transitions that persist composite checkpoint state.
- Use `checkpoint_save` spans together with
  `bioetl_checkpoint_save_events_total` and
  `bioetl_checkpoint_save_duration_seconds` when debugging resume and graceful
  shutdown behavior.

### Control-plane read metrics

- `bioetl_control_plane_reads_total` tracks manifest, ledger, and lineage lookup outcomes.
- `bioetl_control_plane_read_duration_seconds` tracks latency for the same read/list operations.

Bounded labels are used intentionally:

- `store`: `manifest`, `ledger`, `lineage`
- `operation`: lookup/list operation class such as `get`, `get_by_run_id`, `list_entries`
- `status`: `success`, `miss`, `failed`

Use these metrics to answer a different question than write counters:
did control-plane state fail to persist, or was it persisted successfully but
could not be read back during investigation and follow-up processing?

______________________________________________________________________

## NoOp режим

При отключении observability используются NoOp реализации:

| Компонент   | NoOp реализация                  |
| ----------- | -------------------------------- |
| MetricsPort | `NoOpMetrics` — все методы no-op |
| TracingPort | `NoOpTracing` — фиктивный tracer |
| LoggerPort  | `UnifiedLogger` — всегда активен |

> **Note:** Логирование всегда включено. Отключить можно только метрики и трассировку.

______________________________________________________________________

## Troubleshooting

### Метрики не отображаются

1. Проверить что метрики включены:

   ```bash
   echo $BIOETL_OBSERVABILITY__METRICS_ENABLED  # should be "true"
   ```

1. Проверить endpoint:

   ```bash
   # Host publish of the main health server is for readiness/ops HTTP.
   # Health `/metrics` exposes the process registry. After a CLI run on the
   # same host, bronze/errors samples MUST be visible on
   # `GET http://127.0.0.1:8000/metrics`. Canonical Prometheus scrape is
   # `job=bioetl` → `bioetl:8000/metrics` on the monitoring Docker network
   # (see `grafana/prometheus.yml`). CLI pipeline metrics also push to
   # Pushgateway (`:9091`) when configured; Pushgateway remains the backup.
   curl http://localhost:8000/metrics | head -20
   curl -s http://127.0.0.1:9090/api/v1/query?query=up{job=\"bioetl\"}
   ```

1. Проверить порт не занят:

   ```bash
   lsof -i :8000
   ```

### Health check падает

1. Проверить connectivity к провайдеру:

   ```bash
   bioetl health check --provider chembl
   ```

1. Проверить логи на ошибки:

   ```bash
   grep -i error reports/logs/bioetl.log
   ```

### Tracing не работает

1. Проверить что tracing включён:

   ```bash
   echo $BIOETL_OBSERVABILITY__TRACING_ENABLED  # should be "true"
   ```

1. Для `bioetl workflow run ...` включить workflow step tracing явно, если
   нужен OTLP export (in-process / external collector). Grafana Tempo Explore
   handoff **removed** from shipping dashboards (2026-07-23):

   ```bash
   bioetl workflow run chembl_assay --tracing --limit 1000
   ```

1. Проверить OTLP endpoint:

   ```bash
   echo $OTEL_EXPORTER_OTLP_ENDPOINT
   ```

______________________________________________________________________

## См. также

- [Observability Metrics Contract](../04-reference/contracts/observability.md) — полный каталог метрик
- [Observability Architecture](../02-architecture/observability-layers.md) — архитектура observability
- [Observability Checklist](../05-operations/runbooks/observability-checklist.md) — чек-лист для адаптеров
- [ADR-017: Observability Architecture](../02-architecture/decisions/ADR-017-observability-architecture.md)
- [ADR-019: Observability Port Enforcement](../02-architecture/decisions/ADR-019-observability-port-enforcement.md)

Provider diagnostics persist the measured health observation and publish CURRENT gauges
in a provider-owned Pushgateway group. `bioetl diagnostics health --provider chembl`
refreshes this evidence without fabricating request traffic or incrementing probe
counters during rehydration. Provider CURRENT uses the latest observation timestamp
without an age expiry. Overview joins provider status through the explicit
workflow pipeline/provider membership; missing membership remains UNKNOWN.

The provider verdict and explanation validate timestamps, without age expiry.
Missing, zero or future timestamps remain UNKNOWN. Repeated scrapes do not renew
the observation.
When several exporters report a provider, the newest timestamp wins; conflicting
observations with the same timestamp use the worse health result. A provider with
no evidence at all remains absent rather than receiving a fabricated zero.

| Evidence | Producer and operating cadence | Behaviour when publication stops |
| --- | --- | --- |
| Provider CURRENT | Real provider health probe on the operator schedule | Last valid observation remains; probe failure stays visible |
| Pipeline/workflow CURRENT | The actual ETL run and its final publication; cadence follows the data acquisition schedule | Last observed status remains while evidence is present; missing evidence stays UNKNOWN |
| Selected-run Trust | Manifest, lineage and retention evidence for the exact selected run | Evaluate retained evidence independently of the age of CURRENT metrics |

The workflow operator owns the acquisition schedule and the monitoring operator
owns provider probes. Configure overlap protection and record failed probe attempts
when selecting a persistent schedule. Age alone no longer produces UNKNOWN between runs. Checkpoint age remains
informational, but a missing checkpoint still blocks readiness. Use selected-run
evidence to inspect completed batches. No scheduler is installed.

Run provider probes from the writable producer environment. The read-only Ops
container serves persisted health evidence and cannot persist a CLI probe into its
read-only data mount. A successful scrape does not replace a provider probe.

Selected-run retention re-reads its bounded artifact set for every request. It does
not reuse a verdict solely by manifest ID: snapshots can be corrupted or removed,
and the retention cutoff changes with time. Keep the existing forensic endpoint
deadline; measure cold and repeated requests separately when diagnosing latency.

Local archive verification defaults to `reports/local/gf14-archive/verified`
(container: `/app/reports/local/gf14-archive/verified`). Override with
`BIOETL_ARCHIVE_ROOT`; no `.env` edit is required. A missing pack stays UNKNOWN.
Successful `bioetl run` / workflow pipeline steps create a pack unless
`--no-control-plane-archive`. Manual packs remain available via
`python -m scripts.ops archive-control-plane --data-root <data> --archive-root <archive> --manifest <manifest.json>`;
use `--verify-only` to recheck. An existing pack is never
overwritten, and the producer never removes source files. Interrupted packs remain
unverified and require inspection. Each pack contains the selected lifecycle
inventory, manifest identity, hashes, archive copies and restored copies. Ops
rechecks inventory, identity, both copies and the retained source on every read.
Missing evidence stays UNKNOWN; corruption or identity/inventory mismatch is ERROR.
This proves a local restore, not off-host durability or replay safety.

After archiving, successful runs publish a new selected-run assessment. Workflow
finalization repeats this step after recording the workflow observation. The
candidate report and its revision history are archived and verified before the
current report is replaced; previous revisions remain available. Other failing
domains retain their verdicts. `assessment_at` records the later evaluation time
without changing the original completion time.

For a historical enriched `chembl_target` run, pass
`--reference-configs-root <saved-run-settings>/configs` when creating its pack.
The archive command verifies the manifested IUPHAR release and retains its files
under the run's control directory. Subsequent verification reads those retained
files. A missing or mismatched reference prevents archive verification.

To reassess an existing run without rerunning ETL, add
`--report-root reports/run-reports --refresh-assessment` to the manual archive
command above. This option cannot be combined with `--verify-only`. A verified
archive alone does not update a previously saved assessment. Historical run
status and current telemetry health remain separate.

The Archive row distinguishes `N/A: policy` from `Archive verified`. N/A requires
the run's original referenced `archive_policy.required=false`; it contributes OK
to applicability but does not attest copies. Do not rewrite old manifests to add
this policy. A real archive can provide current copy evidence for a historical
manifest without changing its original contents or overriding other Trust errors.

For a live panel audit, pass the selected `--read-latency-quantile` (0.5, 0.95 or
0.99; default 0.95). Audit timestamps use UTC. A rejected query (HTTP 400/422)
blocks acceptance even for an optional panel; datasource unavailability is a
separate outcome. Review empty results individually before declaring panel health.

### Finding a complete run without replacing history

Trust includes a collapsed **Inspect Complete Run Discovery** row. Select one
pipeline and run type, then expand it to search the same workflow scope. The
search considers manifests from newest to oldest by creation time; a candidate
must have processing `success` and aggregate Trust `OK` across manifest,
lineage and retention checks. A successful ETL status alone does not qualify.

`GET /ops/control-plane/latest-complete-run` accepts the dashboard workflow,
pipeline, run_type and selected run_id. The selected historical ID is retained
separately from candidate_run_id. Search evaluates at most 20 candidates within
a 9-second cooperative scan budget and the existing 12-second HTTP deadline.
`INCOMPLETE` means the search limit was reached; `NOT FOUND` means the matching
catalog was exhausted. Backend failures remain errors. Neither state supplies
a candidate link or asserts replay safety.

The full `/ops/control-plane/filter-options` catalog has a separate 20-second
HTTP deadline: it reads all historical identities rather than a bounded candidate
prefix. It shares the four-operation limiter and 250 ms queue deadline with other
forensic endpoints. Exceeding either limit still returns explicit 504/503 errors.
Manifest/ledger construction overlaps report discovery; report identity data is
reused only within that request. Every later request reads the artifacts again.
The catalog does not truncate history or substitute a stale cached response.

Open a candidate in a new tab to preserve the historical view. The link keeps
workflow, pipeline, run type, time range and timezone; the candidate may therefore
show `OUT OF RANGE`. Use its existing range-to-run action when needed. This search
does not repair historical evidence, renew CURRENT telemetry or authorize replay.

Checkpoint CURRENT telemetry is restored on health-server startup from the latest
local checkpoint evidence, including immutable history retained after successful
resume-pointer cleanup. The original saved-at timestamp is preserved regardless
of age. Restoration requires a matching pipeline and checksum, and a finite,
positive timestamp that is not in the future; file modification time is never
substituted. Missing or invalid evidence remains UNKNOWN/INCOMPLETE.

Trust event charts use `$__rate_interval` for counter increments. Optional outcome
panels show NO OBSERVATIONS when their selected series has no samples; this is not
a measured zero. After an actual control-plane read, checkpoint load/save, or replay
reconstructability observation, the Prometheus adapter initializes bounded alternative
outcomes to zero without resetting existing counts. This does not backfill historical
runs or initialize components that have never emitted an observation.
