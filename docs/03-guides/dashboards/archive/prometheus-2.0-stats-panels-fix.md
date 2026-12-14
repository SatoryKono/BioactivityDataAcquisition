# Prometheus 2.0 Stats Panels Fix

Audit 13.12.2026, dashboard 7 (UDdpyzz7z).

## 14244 - Rule Group and Query Durations

- Panel 35: `rate(prometheus_rule_group_duration_seconds_sum[5m]) / rate(prometheus_rule_group_duration_seconds_count[5m])`
- Panel 38: `rate(prometheus_engine_query_duration_seconds_sum[5m]) / rate(prometheus_engine_query_duration_seconds_count[5m])`

## 14243 - Config Reloads

- Panel 32: `changes(prometheus_config_last_reload_successful_timestamp_seconds[1h])` without 1796815537.

## 14242 - Scrape Targets

- Panel 40: `up` and `prometheus_target_scrapes_*`.

Dashboard not provisioned per R1-16, fix via docs.
