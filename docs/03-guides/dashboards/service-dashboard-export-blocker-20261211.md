# Service Dashboard Export Blocker — 2026-12-11

**Статус:** `blocked — external`
**Issues:** #14114 (№6 Grafana metrics `isFoa0z7k`, №7 Prometheus 2.0 Stats `UDdpyzz7z`)
**Срез:** Audit Actual 10.12.2026

## Попытка выгрузки live-моделей

```powershell
Invoke-RestMethod http://localhost:3000/api/health
# → Unable to connect to the remote server

Invoke-RestMethod http://localhost:3000/api/search?query=% -Headers @{Authorization="Basic YWRtaW46..."}
# → Unable to connect to the remote server

docker ps
# → permission denied while trying to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine

docker compose -f docker-compose.monitoring.yml ps
# → permission denied
```

**Вывод:** `bioetl-monitoring` стек не запущен в этой среде (sandbox `muse-sbx-r1` без доступа к Docker/Grafana). Live-модели `isFoa0z7k` (v5, 47 panels, refresh пустой) и `UDdpyzz7z` (v4, refresh 1m) недоступны для выгрузки.

## Решение по #14114 (зафиксировано в `dashboard-inventory.yaml`)

* №6 и №7 — активные, подлежат provisioning в Git (JSON в `grafana/dashboards/` + провайдер в `grafana/provisioning/dashboards/bioetl.yaml` как у №1–5) **после** сверки экспортов.
* №6 `refresh` не задавать до появления сценария автообновления (обосновано в #14114).
* Владелец — `@bioetl-observability`.
* №8 `rpfmFFz7z` — архивный `not_provisioned` (решение #14112, 11.12.2026), описание дополнено.

## Следующий шаг для разблокировки

На хосте с запущенным `bioetl-monitoring` (Fedor):

```powershell
# 1. Старт мониторинга (опционально, требует Docker)
docker compose -f docker-compose.monitoring.yml up -d prometheus grafana

# 2. Выгрузка (с креды из .env)
$pair = "admin:$env:GRAFANA_PASSWORD"
$hdr = @{Authorization="Basic $([Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($pair)))"}
Invoke-RestMethod http://localhost:3000/api/dashboards/uid/isFoa0z7k -Headers $hdr | ConvertTo-Json -Depth 100 | Set-Content grafana/service-dashboards/grafana-metrics.json -Encoding utf8
Invoke-RestMethod http://localhost:3000/api/dashboards/uid/UDdpyzz7z -Headers $hdr | ConvertTo-Json -Depth 100 | Set-Content grafana/service-dashboards/prometheus-2-0-stats.json -Encoding utf8

# 3. Провизнинг — добавить 2 провайдера в grafana/provisioning/dashboards/bioetl.yaml
# 4. Сверка: panels count, version, sha256 vs live-срез #14114
```

После успешной выгрузки `file_inventory` переводится в `provisioned` (или `service`→`provisioned` при переносе в `grafana/dashboards/`), `report-dashboard-inventory --check` должен быть зелёным.
