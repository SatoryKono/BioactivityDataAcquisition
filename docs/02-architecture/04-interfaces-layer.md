______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-10-27'

______________________________________________________________________

# Слой Interfaces (Интерфейсы)

**Расположение:** `src/bioetl/interfaces/`

## 1. Назначение

Слой `Interfaces` — это точка входа в приложение. Он отвечает за приём команд от пользователя (или других систем) и запуск соответствующей бизнес-логики.

Этот слой использует **Composition Root** (слой `Composition`) для сборки зависимостей и получения готовых к работе объектов.

**Ключевые характеристики:**

- **Точка входа:** Содержит driving adapters, которые запускаются напрямую или принимают внешние сигналы (CLI, HTTP health probes, retained orchestration seams).
- **Адаптация ввода/вывода:** Преобразует внешние запросы (например, аргументы командной строки) в вызовы методов слоя `Application`.
- **Минимальная логика:** Не содержит логики сборки или бизнес-логики.

## 2. Ключевые Компоненты

### 2.1. `cli/` — Интерфейс Командной Строки

**Расположение:** `src/bioetl/interfaces/cli/`

Реализует CLI для взаимодействия с пользователем. Использует библиотеку **Click** для определения команд.

**Доступные top-level команды CLI (20 групп/команд, сверено с `bioetl.interfaces.cli.main:cli` на 2026-12-09):**

| Команда         | Модуль             | Описание                                                                            |
| --------------- | ------------------ | ----------------------------------------------------------------------------------- |
| `run`           | `run.py`           | Public CLI seam; canonical orchestration lives directly in `run.py` via `domains/run/*` helpers |
| `run-all`       | `run_all.py`       | Public CLI seam; canonical implementation lives in `domains/run_all/command.py`     |
| `run-composite` | `run_composite.py` | Public CLI seam; canonical implementation lives in `domains/composite/command.py`   |
| `run-manifest`  | `run_manifest.py`  | Inspect immutable manifest payloads and append-only ledger history                  |
| `export`        | `export.py`        | Экспорт данных из Gold                                                              |
| `quarantine`    | `quarantine.py`    | Public CLI seam; canonical implementation lives in `domains/quarantine/command.py`  |
| `health`        | `health.py`        | Public CLI seam; canonical implementation lives in `domains/health/command.py`      |
| `config`        | `config.py`        | Просмотр и валидация конфигураций                                                   |
| `checkpoint`    | `checkpoint.py`    | Управление checkpoint-ами                                                           |
| `dq`            | `config_dq.py`     | Команды конфигурации data quality                                                   |
| `diagnostics`   | `diagnostics.py`   | Unified operator diagnostics across metrics, health, checkpoints, manifests, and quarantine |
| `lineage`       | `lineage.py`       | Inspect pipeline lineage                                                            |
| `lock`          | `lock.py`          | Управление блокировками                                                             |
| `maintenance`   | `maintenance.py`   | Public CLI seam; canonical implementation lives in `domains/maintenance/command.py` |
| `adr`           | `adr.py`           | Управление ADR (Architecture Decisions)                                             |
| `debug`         | `debug.py`         | Диагностические утилиты                                                             |
| `replay-assay`     | `domains/composite/` | Offline exact replay для composite `assay` и верификация Silver/Gold (ADR-062) |
| `replay-composite` | `domains/composite/` | Offline exact replay для composite-пайплайнов и верификация Silver/Gold (ADR-062) |
| `report`           | `report.py`          | Inspection отчётов pipeline/workflow run-ов                                    |
| `workflow`         | `workflow.py`        | Декларативные workflow-команды                                                 |

*(Операции `archive`, `bronze-cleanup`, `cleanup-preview`, `vacuum`, `vacuum-all`, `control-plane-lifecycle` и `plan` являются подкомандами группы `maintenance`.)*

**Вспомогательные реализации:**

Команды `report` получают один `RunReportStorePort` на вызов CLI-группы.
HTTP bootstrap передаёт свой экземпляр серверу; readiness, списки отчётов,
selected-run assessment и selector catalog используют этот порт повторно.
Самостоятельные вызовы reader-функций сохраняют локальный fallback через
composition factory; глобального singleton report store нет.

Support-only helpers are not published as top-level command seams. Import
`domains/health/*` and `domains/quarantine/*` owner modules directly from inside
the CLI package tests and command implementations.

**Примеры использования:**

```bash
# Запуск пайплайна с лимитом
python -m bioetl run --pipeline chembl_activity --limit 100

# Запуск композитного пайплайна (ADR-026)
python -m bioetl run-composite --composite publication

# Проверка здоровья провайдеров
python -m bioetl health --provider chembl
```

`interfaces/cli/main.py` регистрирует `run`, `run-all`, `run-composite`,
`run-manifest` и остальные command groups. Для запуска исполнения он делегирует
в composition runtime bootstrap (`bootstrap_pipeline_runner`,
`bootstrap_composite_runner`), а для inspection-only control-plane операций
использует `get_run_manifest_service()` через composition service API.

### 2.2. `http/` — HTTP Health Server

**Расположение:** `src/bioetl/interfaces/http/`

Содержит HTTP health server с entrypoint `health_server.py` и mixin-based decomposition:
`health_server_http_mixin.py`, `health_server_routing_mixin.py`,
`health_server_state_mixin.py`, `types.py`.
HTTP endpoint families и владельцы данных:

| Family | Назначение и владелец |
| --- | --- |
| `/health`, `/healthz`, `/health/live`, `/health/ready`, `/health/providers` | Состояние процесса, liveness/readiness collaborators, локальных artifact roots и health-probe провайдеров |
| `/metrics` | Prometheus exposition через observability collaborators |
| `/ops/quarantine/` | Read-only inspection quarantine через injected quarantine port |
| `/ops/control-plane/` | Manifest, ledger, checkpoint и replay diagnostics через control-plane ports |
| `/ops/observability/` | Processed records и pipeline/workflow run reports; local report storage и observability collaborators |
| `/ops/observability/selected-run-status` | Отдельный маршрут selected-run assessment (ADR-061): persisted deterministic assessment `selected-run-v1/v2` |

Route dispatch задаёт `health_server_routing_mixin.py`; observability routes
детализирует `_health_server_observability_routing.py`. Это локальный GET API,
работающий с правами OS user; GET-only не является multi-tenant авторизацией.
В основном compose published port привязан к localhost. Удалённый Quarantine
Explorer UI не следует путать с сохранённым `/ops/quarantine/` API.

### 2.3. Оркестрация CLI без placeholder-пакета

Отдельный package seam `src/bioetl/interfaces/orchestration/` удалён как stale
placeholder surface. Runtime orchestration CLI теперь проходит напрямую через
публичные command-модули `interfaces/cli/commands/run.py`,
`interfaces/cli/commands/run_all.py` и `interfaces/cli/commands/run_composite.py`,
а shutdown логика остаётся в `application/core/lifecycle/shutdown.py`.

______________________________________________________________________

Для подробной информации о том, как собираются компоненты системы, см. [Слой Composition](05-composition-layer.md).

## 3. Принципы Работы

- **Максимальная простота:** Этот слой должен быть как можно более "глупым". Его задача — делегировать работу другим слоям, а не выполнять её самому.
- **Единственная ответственность:** Единственная ответственность этого слоя — запуск приложения и управление его жизненным циклом на самом верхнем уровне.
- **Без прямого Infrastructure coupling:** `interfaces` может импортировать `domain`, `application` и `composition`, но не должен напрямую импортировать `infrastructure`; конкретные adapters и storage implementations подключаются только через Composition layer. Machine-readable SSOT этой границы — см. §3.1.
- **CLI-local process lifecycle:** CLI façades must not own subprocess/HTTP I/O. Current case: `src/bioetl/interfaces/cli/commands/domains/health/observability_backend_runtime.py` remains the CLI entry; `src/bioetl/composition/observability_backend.py` wires the infrastructure adapters `observability_backend_process.py` and `observability_backend_probes.py`; application `observability_backend_startup.py` orchestrates injected start/probe/wait seams.

### 3.1. CLI architecture policy SSOT (`interfaces → infrastructure`)

Нормативная матрица импортов: [ADR-005](decisions/ADR-005-composition-layer-separation.md)
и [RULES.md §1.1.1](../00-project/RULES.md). Для contributors и architecture
gates действует один machine-readable источник:

| Роль | Путь | Назначение |
| --- | --- | --- |
| **SSOT (contract)** | [`.importlinter`](../../.importlinter) contract `interfaces-no-direct-infrastructure` | Запрет прямых `bioetl.interfaces → bioetl.infrastructure`; косвенные импорты через composition разрешены |
| **Loader / schema** | [`tests/architecture/_cli_architecture_policy.py`](../../tests/architecture/_cli_architecture_policy.py) | Единственный loader контракта; consumers: `test_cli_architecture_policy.py`, `test_interfaces_no_infrastructure.py`, `test_layer_dependencies.py` |

**Не путать с политикой:**
[`configs/quality/architecture/composition_ownership_map.yaml`](../../configs/quality/architecture/composition_ownership_map.yaml)
— M5 composition ownership map; это **не** CLI architecture policy и loader
её не читает.

**Запрещено:** второй файл политики
`configs/quality/architecture/cli_architecture_policy.yaml` (отсутствие
проверяет `test_loader_does_not_use_a_second_cli_policy_file`). Не добавлять
параллельный YAML/JSON как «второй SSOT».

Операторский CLI reference (`docs/04-reference/cli.md`, команды/флаги) —
отдельная поверхность; этот указатель закрывает только architecture boundary.

______________________________________________________________________

## 4. Связанные Материалы

### Навигация по Слоям

| ← Предыдущий                                       | Текущий        | Следующий →                                  |
| -------------------------------------------------- | -------------- | -------------------------------------------- |
| [Infrastructure Layer](03-infrastructure-layer.md) | **Interfaces** | [Composition Layer](05-composition-layer.md) |

### Связанные Диаграммы

| Диаграмма               | Файл                                                                                         | Описание                              |
| ----------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------- |
| Five Layer Architecture | [01-high-level.mermaid](diagrams/foundation/01-high-level.mmd)                               | Полная архитектура с Interfaces слоем |
| Layers Interaction      | [05-layers-interaction.mermaid](diagrams/foundation/05-layers-interaction.mmd)               | Взаимодействие слоёв                  |
| Graceful Shutdown       | [05-pipeline-lifecycle-states.mermaid](diagrams/foundation/05-pipeline-lifecycle-states.mmd) | Sequence diagram graceful shutdown    |

### Связанные ADR

| ADR                                                               | Тема                                |
| ----------------------------------------------------------------- | ----------------------------------- |
| [ADR-005](decisions/ADR-005-composition-layer-separation.md)      | Import matrix; CLI architecture SSOT |
| [ADR-015](decisions/ADR-015-pipeline-services-lifecycle.md)       | Pipeline Services Lifecycle         |
| [ADR-026](decisions/ADR-026-composite-pipeline-pattern.md)        | Composite Pipeline — расширения CLI |
| [ADR-044](decisions/ADR-044-run-manifest-ledger-control-plane.md) | Control-plane inspection CLI        |

### Смежные Разделы Документации

- [Composition Layer](05-composition-layer.md) — runtime bootstrap (`bootstrap_pipeline_runner`, `bootstrap_composite_runner`), фабрики
- [CLI Reference](../04-reference/cli.md) — полная документация CLI команд (не architecture SSOT)
- [ADR-005](decisions/ADR-005-composition-layer-separation.md) — активная матрица импортов; `interfaces` использует `composition` и не импортирует `infrastructure` напрямую
- [RULES.md §1 "Архитектура и Слои"](../00-project/RULES.md) — high-level layering rules и ссылки на активные ADR
- §3.1 выше — contributor pointer: `.importlinter` + `_cli_architecture_policy.py`
