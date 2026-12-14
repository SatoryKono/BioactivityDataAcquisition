# Prometheus 2.0 Stats Dashboard Panels Fix (R1-11 to R1-14)

Audit 13.12.2026, dashboard 7 (UDdpyzz7z) version 4.

## Panel 35 - Rule Group Duration
- **Before:** `rate(prometheus_rule_group_duration_seconds_sum{job="prometheus"}[5m])`
- **After:** `rate(prometheus_rule_group_duration_seconds_sum{job="prometheus"}[5m]) / rate(prometheus_rule_group_duration_seconds_count{job="prometheus"}[5m])`
- **Unit:** `s` (average duration)
- **Panel 38 - Engine Query Duration**
- **Before:** `rate(prometheus_engine_query_duration_seconds_sum{job="prometheus"}[5m])`
- **After:** `rate(prometheus_engine_query_duration_seconds_sum{job="prometheus"}[5m]) / rate(prometheus_engine_query_duration_seconds_count{job="prometheus"}[5m])`
- **Note:** Panel 36 (GC activity) unchanged - `rate(_sum)` is correct for activity.

## Panel 32 - Config Reloads
- **Before:** `changes(prometheus_config_last_reload_successful_timestamp_seconds{job="prometheus"}[1h])` with nested `changes()` and constant `1796815537.6714857`
- **After:** `changes(prometheus_config_last_reload_successful_timestamp_seconds{job="prometheus"}[1h])`
- **Check:** No other hardcoded epoch constants in dashboard 7.

## Panel 40 - Scrape Targets
- **Before:** `Scrape targets by job, based on the scrape duration from prometheus_target_interval_length_seconds{job="prometheus"}.`
- **After:** `Scrape targets by job, based on up and prometheus_target_scrapes_* metrics.`
- **Queries:** `sum by (job) (up{job="prometheus"})` and 5× `rate(prometheus_target_scrapes_*[5m])`, no interval_length_seconds.

Live dashboard requires manual update via Grafana API (not provisioned per R1-16).
