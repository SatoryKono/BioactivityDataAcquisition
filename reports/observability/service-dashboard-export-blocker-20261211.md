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

* №6 и №7 — активные. В этом PR моделей нет: live-экспорт недоступен. Строку `file_inventory` не добавлять, пока файла нет на диске (`missing on disk`).
* После сверки экспорт кладётся в `grafana/dashboards/<basename>.json`. В файл пишется объект `dashboard`, не конверт `{dashboard, meta}`. В `grafana/provisioning/dashboards/bioetl.yaml` добавляется отдельный file-провайдер на каждый файл: `options.path` равен `/var/lib/grafana/dashboards/<basename>.json`, как у №1–5.
* Строку `file_inventory` для этих canonical-файлов не добавлять. Профиль `canonical` без строки считается `provisioned`. Сочетание `profile: service` и `status: provisioned` чекер запрещает.
* Каталог `grafana/service-dashboards/` bootstrap не копирует. `snapshot_dashboard_models` берёт только `dashboards`, `dashboards-adaptive` и `dashboards-prometheus-only`. Провайдер вне этих каталогов не проходит `validate_dashboard_model_paths`.
* №6 `refresh` не задавать до сценария автообновления (обосновано в #14114).
* Владелец — `@bioetl-observability`.
* №8 `rpfmFFz7z` остаётся архивным `service` / `not_provisioned` (решение #14112, 11.12.2026), без провайдера.

## Следующий шаг для разблокировки

На хосте с запущенным `bioetl-monitoring`:

```powershell
# 1. Старт мониторинга, если стек ещё не поднят (нужен Docker).
docker compose -f docker-compose.monitoring.yml up -d prometheus grafana

# 2. Пароль только из текущей сессии. Файл .env сам не подхватывается.
if (-not $env:GRAFANA_PASSWORD) { throw "Задайте GRAFANA_PASSWORD в текущей сессии." }
$pair = "admin:$env:GRAFANA_PASSWORD"
$hdr = @{Authorization="Basic $([Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($pair)))"}
$utf8 = New-Object System.Text.UTF8Encoding $false

# 3. Выгрузка модели dashboard в canonical-каталог.
foreach ($item in @(
    @{Uid="isFoa0z7k"; File="grafana/dashboards/grafana-metrics.json"},
    @{Uid="UDdpyzz7z"; File="grafana/dashboards/prometheus-2-0-stats.json"}
)) {
    $resp = Invoke-RestMethod "http://localhost:3000/api/dashboards/uid/$($item.Uid)" -Headers $hdr
    $json = ($resp.dashboard | ConvertTo-Json -Depth 100) + "`n"
    [System.IO.File]::WriteAllText((Join-Path (Get-Location) $item.File), $json, $utf8)
}

# 4. Два file-провайдера в grafana/provisioning/dashboards/bioetl.yaml.
#    Поля как у BioETL-bioetl-incident-v1: orgId 1, folder Details,
#    folderUid bioetl-details, type file, disableDeletion true,
#    updateIntervalSeconds 30, allowUiUpdates false.
#    options.path:
#      /var/lib/grafana/dashboards/grafana-metrics.json
#      /var/lib/grafana/dashboards/prometheus-2-0-stats.json
#    Строку file_inventory не добавлять.

# 5. Пересчёт производных артефактов, иначе adaptive CI увидит content drift
#    и canonical_sha256.
python -m scripts.ops.observability.grafana.render_nav_bus --adaptive-profile
python -m scripts.engineering.qa report-dashboard-scenes-parity --json-out grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.json --md-out grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.md
python -m scripts.engineering.qa report-dashboard-inventory --check --json --all-profiles

# 6. Уже запущенный Grafana не перечитывает провайдеры от up -d.
#    Лог bootstrap: provisioned dashboard profile <DASHBOARD_PROFILE>
docker compose -f docker-compose.monitoring.yml restart grafana

# 7. Сверка: panels count, version, sha256 vs live-срез #14114.
#    Refresh №6 оставить пустым.
```

`up -d` не перезапускает уже работающий контейнер Grafana. Bind-mount показывает файлы на диске сразу, а каталог провайдеров обновляет bootstrap при старте контейнера. После правок нужен `restart grafana`.
