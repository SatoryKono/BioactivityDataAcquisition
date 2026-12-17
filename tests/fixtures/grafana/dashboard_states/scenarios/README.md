# Dashboard state scenarios (rev.04 V06)

Control responses for selection, retry and failure states. They live next to
the content-contract fixtures under `dashboard_states/` but use a separate
contract (`dashboard_state_scenario_v1`) so they never feed production
renders or provisioned dashboards.

## Rules

- Fixture-only. Do not mount, provision or proxy these files from a working
  Grafana build.
- Do not substitute DEMO or Offline labels into shipped dashboards.
- Content-contract cases in `../INDEX.json` stay unchanged; scenarios here are
  additive for #14493.
- Rollback is delete of this directory plus `../clock.json` only.

## Clock

Pinned control clock: `../clock.json` (17 Dec 2026 02:05 UTC+03:00, en-US,
catalog 01:57, saved 16 Dec 21:43).

## Frames

Scenarios map to offline visual frames 09 and 20–24 from
`tests/fixtures/grafana/rev04/` for reproduction, not live acceptance.
