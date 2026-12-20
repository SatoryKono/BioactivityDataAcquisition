# Приёмка Grafana header unification v3 по дашбордам поименно (#14879)

- Дата: 20.12.2026
- База проверки: main `114f0ba506d6fd81818bde5c24a1e78916890e2a`
- Эпик: #14698; реализация #14699–#14703 закрыта, интегрированная приёмка #14704 закрыта по инструментам, живая проверка в эпике — CANNOT_VERIFY.
- Метод: статические модели дашбордов в main (Native + Adaptive), панель навигации 1000, геометрия шапки по спецификации #14699, видимые подписи навигации.

## Поименная таблица

| Дашборд | Профиль | Файл | SHA-256 (16) | Шапка (x,y,w,h) | Навигация | Вердикт статики |
|---|---|---|---|---|---|---|
| Run Explorer | Native | grafana/dashboards/bioetl-run-explorer-v1.json | 72632adf5a15c5fa | 1000 (0,0,14,4); 1 (14,0,10,4) | Runs/Overview/Replay/Quality/Incidents/Retry, без числовых префиксов, aria-current | PASS |
| Run Explorer | Adaptive | grafana/dashboards-adaptive/bioetl-run-explorer-v1.json | 9b19799731f10db0 | 1000 (0,0,14,4); 1 (14,0,10,4) | та же | PASS |
| Replay Readiness | Native | grafana/dashboards/bioetl-control-plane-v1.json | 13ff7cea6dcd5b41 | 9422 (0,0,14,4); 1000 (0,4,14,3); 9400 (14,0,10,7) | та же | PASS |
| Replay Readiness | Adaptive | grafana/dashboards-adaptive/bioetl-control-plane-v1.json | 891c0102e465e042 | 9422 (0,0,14,4); 1000 (0,4,14,3); 9400 (14,0,10,7) | та же | PASS |
| Run Overview | Native | grafana/dashboards/bioetl-overview-v2.json | ae31f515f4335bb2 | 9603 (0,0,14,4); 1000 (0,4,14,3); 9604 (14,0,10,7) | та же | PASS |
| Run Overview | Adaptive | grafana/dashboards-adaptive/bioetl-overview-v2.json | 218d55cf1994c9a2 | 9603 (0,0,14,4); 1000 (0,4,14,3); 9604 (14,0,10,7) | та же | PASS |
| Data Quality | Native | grafana/dashboards/bioetl-dq-v2.json | fd1582cdc1a0349f | 9400 (0,0,14,4); 1000 (0,4,14,3); 9402 (14,0,10,7); панели 9452 нет | та же | PASS |
| Data Quality | Adaptive | grafana/dashboards-adaptive/bioetl-dq-v2.json | 3315daa4bc42aecb | 9400 (0,0,14,4); 1000 (0,4,14,3); 9402 (14,0,10,7); панели 9452 нет | та же | PASS |
| Incident Workspace | Native | grafana/dashboards/bioetl-incident-v1.json | 88f7e130534bb20e | 9401 (0,0,14,4); 1000 (0,4,14,3); 9400 (14,0,10,7) | та же | PASS |
| Incident Workspace | Adaptive | grafana/dashboards-adaptive/bioetl-incident-v1.json | bf9b3c8ed094a1f7 | 9401 (0,0,14,4); 1000 (0,4,14,3); 9400 (14,0,10,7) | та же | PASS |

UID дашбордов сохранены: bioetl-run-explorer-v1, bioetl-control-plane-v1, bioetl-overview-v2, bioetl-dq-v2, bioetl-incident-v1.

## Остаток (приёмка не полная)

Живая Grafana не принята: по эпику #14698 — CANNOT_VERIFY, 0 из 320 сочетаний для развёрнутых профилей v3; на доступной Grafana 13.2.3 все пять дашбордов используют старую навигацию, панель 1000 по API 24×2 вместо v3-геометрии выше, хэши опубликованных модулей отличаются от проверенной версии. Точное место остатка: развёрнутый стенд Grafana (не модели в main), полная матрица #14704 — профили с плагинами, динамические состояния, доступность, замеры.

По п.348 PR не открывается: приёмка не полная, остаток назван выше. Файл зафиксирован в ветке manual/14879-grafana-acceptance до живой приёмки.
