# Приёмка расширенного графа памяти после PR #13768

4 декабря 2026 года в отдельном чистом рабочем дереве проверен коммит `main` `eb8a6251543fb75f411bd984ff26b849da371c26`, дерево Git `99eb31a8f6b3daa5dae77869d1535147f170b728`. Метаданные снимка совпали с результатами `git rev-parse HEAD` и `git rev-parse 'HEAD^{tree}'`.

## Воспроизведение

В окружении проекта на указанном коммите выполнены команды из корня checkout. Переменная `stage` указывает на отдельный каталог внутри дерева.

```sh
stage=.cache/rf-13774
python -m memory.graph.build_expanded --root . --output "$stage/expanded.json"
python -m memory.graph.build_expanded --root . --output "$stage/expanded.json" --check
python -m memory.tooling.refresh_all --root . --output-root "$stage/indexed" \
  --skip-rag --skip-timeline --include-graph-relations \
  --expanded-graph-path "$stage/expanded.json" --json
```

Сборка и повторная сверка завершились с кодом 0. Снимок содержит 50 349 рёбер. Штатный импортёр вернул `ok=true` и сформировал 25 097 записей о связях файлов, 25 108 о связях модулей и 1 786 о связях сущностей.

## Контрольные запросы

Каждая строка таблицы проверена с `python -m memory.query`. Индексы прочитаны из `$stage/indexed/graph/indexes` через `--index-path`; для всех запросов использовались `--limit 1000 --json`.

| Команда и направление | Индекс | Подтверждённый результат |
| --- | --- | --- |
| `refs src/bioetl/composition/bootstrap/cli/__init__.py --direction outbound` | `file_relations.json` | Целевой файл `src/bioetl/infrastructure/adr/fs_adr_service.py` |
| `module-refs bioetl.composition.bootstrap.cli --direction outbound` | `module_relations.json` | Целевой модуль `bioetl.infrastructure.adr.fs_adr_service` |
| `entity-refs pipeline:chembl_activity --direction outbound --relation defined_by` | `entity_relations.json` | Конфигурация `configs/entities/chembl/activity.yaml` |
| `entity-refs artifact:silver/chembl/activity --direction inbound` | `entity_relations.json` | Для источника `pipeline:chembl_activity` найдены обе связи `writes_to` и `emits_artifact` |

Область приёмки по #13774 охватывает генератор, импорт и чтение индексов на указанной ревизии. Рабочие снимок и индексы хранятся отдельно от протокола.
