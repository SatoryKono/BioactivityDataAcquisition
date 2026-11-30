______________________________________________________________________

Version: 1.2.0
Status: active
Class: internal-published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Last verified: '2026-11-18'

______________________________________________________________________

# Практический индекс skills

Рабочий выбор — только skills из `.codex/skills/`. Старые имена и личный
knowledge-набор сюда не входят. Карта retired names:
[SKILLS-CATALOG.md](SKILLS-CATALOG.md).

## Примеры выбора

| Запрос | Первый шаг |
| --- | --- |
| «Исправь отчёт по результатам запуска», если непонятно, какой отчёт и что считать исправлением | `grilling` уточняет границы. Если согласованное изменение требует этапов, их определяет `py-plan-bot`. |
| «Тест BioETL падает после обновления конфигурации» | `py-debug-bot` локализует причину. Для изменения собственно теста применяется `py-test-bot`. |
| «Агент BioETL выбирает неправильный инструмент» | `agent-debugging` проверяет траекторию и маршрутизацию инструментов. |
| «Измени YAML действующего pipeline» или «Добавь pipeline для нового провайдера» | `py-config-bot` для существующего pipeline, `new-pipeline` для нового. |
| «Панель Grafana показывает неверные данные» или «Измени условие алерта» | `observability-dashboard` для панели и её запроса, `observability-prometheus` для правила. |
| «Дай вердикт по архитектурному долгу» или «Запусти проверки границ слоёв» | `py-audit-bot` для вердикта, `verify-architecture` для выполнения проверок. |

Согласованный запрос продолжает выполняться по подтверждённым границам.
Режим чтения допускается во время уточнения.

## Live skills

| Skill | Первый выбор |
| --- | --- |
| `grilling` | Уточнить новый запрос и подтвердить его границы перед реализацией |
| `py-plan-bot` | Задача шире одного файла и правки ещё рано начинать |
| `py-debug-bot` | Падает тест, CI или runtime, причина не локализована |
| `py-test-bot` | Нужно написать, починить или разобрать flake/coverage |
| `verify-architecture` | После смены слоёв, импортов или DI |
| `py-config-bot` | Меняются `configs/**`, схемы или контракт pipeline |
| `py-doc-bot` | Нужно синхронизировать docs или runtime mirrors |
| `vcr-record` | Запись или санитизация HTTP-кассет |
| `py-audit-bot` | Нужен вердикт аудита, а не сразу патч |
| `new-pipeline` | Новый provider/entity pipeline |
| `observability-dashboard` | Grafana dashboard, панели, drilldown |
| `observability-prometheus` | Alert или recording rule |
| `research-workflow` | Нужны evidence, decisions или specs |
| `technical-designer-mermaid` | Нужна диаграмма Mermaid |
| `agent-debugging` | Сбой траектории агента, а не продуктовый exception |

## Retired names

Не вызывать. Актуальная подстановка — в
[SKILLS-CATALOG.md](SKILLS-CATALOG.md).
