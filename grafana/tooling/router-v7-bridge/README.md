# Grafana Router 7 bridge candidate

This package supplies the compatibility bridge for the private host tracked in
#11888 and #11889. Read the host and managed manifests together. Each new
combination requires an independent qualification.

`CompatRouter` connects legacy v5 history to public Router 7 contexts.
`CompatRoute` preserves legacy Route rendering and supplies a matching Router 7
route context. Public Router 7 exports are re-exported; removed private Router 6
APIs are deliberately not recreated with placeholders. Additional SDK consumers
must be checked before using this as a replacement for the v6 compat package.

`InternalLink` accepts internal route destinations and resolves mixed separators
before constructing the link. The ordinary `Link` export preserves Router 7
support for intentional external URLs.

Run `npm ci --ignore-scripts`, `npm test`, `npm run typecheck`, `npm run build`, and `npm audit --json`
in this directory.
The tests cover shared history, route parameters, exact matching, listener cleanup,
internal navigation, and hydration constructor injection. Passing these checks
does not establish Grafana host compatibility or close either security issue.

The npm alias `react-router-v7` points to the actual upstream `react-router`
7.18.4 artifact; its upstream package name and version remain visible in the lock.
The separate `react-router-dom-v5` alias preserves legacy history contexts without a v5/v7 peer dependency conflict.

Before production adoption, build the SDK and host with the candidate, verify all
imported APIs, test actual plugin navigation on an isolated host, and satisfy
exact-SHA CI and source-bound acceptance. Preserve manifests, lockfiles, image
digest, and data backups for rollback. Neither advisory suppression nor reduced
security thresholds is part of this candidate.

To check the static compat imports in an unmodified Grafana 13.2.3 checkout,
run `node verify-host-apis.mjs --source <checkout> --output <receipt.json>`.
The receipt binds the inspected files to their SHA-256 hashes. It checks named
value imports and flags default/namespace imports for review. It does not prove
host compilation, third-party plugin compatibility, or runtime acceptance.

The Grafana integration patch targets unmodified upstream v13.2.3. Apply it with
`git -c core.autocrlf=false apply --check grafana-v13.2.3.patch`, then apply it
without `--check` inside that upstream checkout. Run `yarn install --immutable`
and the production build with Node 24. The patch also changes the plugin loader
shared router export and removes Router 6 from the upstream lock.

Generate the private dependency artifact with
`npm pack --ignore-scripts --pack-destination .`. Plugin manifests consume the
resulting archive as their compat dependency. The upstream Router 7 artifact
remains unchanged; the archive contains this implemented bridge, not renamed
Router 6 code. Rebuild the archive and lockfiles together after bridge changes.
The host and plugin candidates must pass runtime acceptance before rollout.

## Compatibility decisions for 2026-12-28

Use the release manifest and verify the files served over HTTP. A matching
plugin version alone does not establish that the browser loaded the tested
bundle. Keep the last qualified pair of images, provisioning inputs and
plugin archives together for rollback.

| Component | Delivery under test | Decision and next check |
| --- | --- | --- |
| Grafana | 13.2.3 with the Router bridge | Keep SQL expressions disabled as described below. The next host candidate is [13.4.1](https://github.com/grafana/grafana/releases/tag/v13.4.1). It needs a port of the host patch, rebuilt plugins and two immutable image references from the authorized publisher. |
| React Router | 7.18.4 with the private 0.3.0 adapter | Compare [7.18.8](https://github.com/remix-run/react-router/releases/tag/react-router@7.18.8) on the existing host before changing Grafana. Retest shared history, browser Back, direct panel URLs and URL variables in both profiles. [Router 8](https://reactrouter.com/changelog) requires a separate migration. |
| Infinity | 3.8.0 | Hold the existing pin. [4.1.9](https://github.com/grafana/grafana-infinity-datasource/blob/v4.1.9/CHANGELOG.md) checks redirects against the allowed hosts and base URL. The isolated JSONata catalog returned 20 rows with the same 40 field names and types on each version. The early browser sample did not establish that rows were visible. Compare the fields on a fixed input and verify the rendered cells before promotion. |
| Image Renderer | Digest `c0c920e6974b` | Retain the digest. [5.12.15](https://github.com/grafana/grafana-image-renderer/releases/tag/v5.12.15) returned the same PNG as the baseline, but the first rollback capture showed just the panel title. Qualify latency and content under comparable host pressure before switching. |
| Selector Shell | 1.1.16, Adaptive only | Check [the generated profile](../../dashboards-adaptive/profile.json) against the compiled module and the served bytes. Verify the registered panel type, selected Run ID, cancellation of stale responses and exact-run verdict. Restore Native if the bundle fails. |
| CompactChrome | 1.0.0 on Grafana 13.2.3 | Check the [manifest](../../plugins/bioetl-compactchrome-app/plugin.json), loaded module, Controls, keyboard focus and return to standard chrome. Roll back with the host and matching assets. |
| Scenes | 0.1.3 source package | Keep the [pilot](../../plugins/bioetl-scenes-app/package.json) separate from provisioned dashboards. Check the generated parity ledger and run browser tests before claiming functional parity. |

Change one dependency at a time on isolated volumes. Record the image digest,
source commit, plugin hashes and UTC interval for each run. Repeat these checks
after restoring the previous version.

1. Compare all seven full models with the selected profile. Check catalog
   responses and JSONata frame field names, types, row counts and values at
   the same Run ID. Verify an unavailable source produces an explicit error.
   If Infinity cannot be installed, check all five static notices and their
   bootstrap reason, then restore the backed-up plugin and the full profile.
2. Request a 1366 × 768 PNG of Grafana Metrics panel 4. Compare the actual
   value and target label with the Prometheus sample. Reject a blank or
   loading frame even on HTTP 200. Record cold and warm latency, renderer
   memory, CPU and host pressure. Check the failure response with only the
   test renderer stopped.
3. Check the seven dashboard routes in both themes. Compare loaded requests
   with the [query budgets](../../../docs/03-guides/dashboards/contracts/performance-budgets.yaml)
   and browser timings with the render contract. Stop promotion on any
   missing data, failed navigation, mismatched file or unverified rollback.

## SQL expressions on the managed host

The managed 13.2.3 host requires a mitigation for
[Grafana CVE-2026-142621](https://grafana.com/security/security-advisories/cve-2026-142621/).
Keep `GF_FEATURE_TOGGLES_sqlExpressions=false` in the monitoring service.
The [13.2.3 settings loader](https://github.com/grafana/grafana/blob/v13.2.3/pkg/setting/setting_feature_toggles.go)
preserves the flag name after the environment prefix. Keep its exact case.

When qualifying a host, verify the effective flag in the admin settings
and the frontend feature list for Native and Adaptive after restart.
Compare with the approved release receipt, check the loaded plugins and
open all seven dashboards. Do not send SQL as a security test. Preserve
the mitigation on rollback. Keep it in place until a patched managed
build has passed these checks and the owner approves a use for SQL.
A replacement host still needs a separately verified bridge, artifact
provenance and release authorization.

## Qualifying a changed image delivery

The Router bridge workflow defaults to `declared_delivery`: it retains complete
plugin-file, source-map, host-rootfs and managed-image parity against the shipped
pins. Source revalidation is valid only when the rebuilt delivery is unchanged.
Do not replace old image hashes with output from changed dependencies.

For changed output, an authorized image publisher must first supply separately
published immutable host and managed candidate digests from the committed source.
Dispatch the same workflow at that source with `qualification_target=candidate`,
`candidate_host_image` and `candidate_managed_image`. Both references must use the
owned `satorykono/bioetl-grafana-router7-canvas@sha256:` namespace and differ.
Candidate mode preserves dependency audits, type/lint/behavior tests and the
independent rebuild. It verifies every transferred plugin file, including maps,
complete image configuration/rootfs and trusted base/parent layers. The managed
recipe is a generated copy with only its parent rebound; tracked delivery pins
are not changed by qualification. Image exports use trusted host tools, without
executing binaries supplied by candidate images.

Only successful original candidate CI artifacts may feed
`python -m scripts.ops promote-router-host-release`. Keep the original plugin and
image-receipt artifacts before their seven-day retention expires. Promotion
materializes coupled pins and preserves release history; it does not qualify
default delivery, browser acceptance or runtime admission. Repeat the default
delivery workflow at the resulting head before any authorized rollout. Candidate
qualification neither publishes images nor deploys services. The promotion
command, including `--check`, performs API/Docker operations and writes evidence;
it is not a read-only diagnostic.

## Produce an unqualified image pair before candidate verification

The existing Router 7 bridge candidate workflow also accepts
`qualification_target=produce_candidate`. This mode requires a full
`producer_source_sha` equal to the dispatched ref's `GITHUB_SHA` and checkout
HEAD. Leave both candidate image inputs empty. Use a reviewed, published PR
ref containing this mode; a local preparation commit is not a runnable ref.

All existing dependency, type, lint, behavior and build gates still apply.
The producer builds the local host and managed images from one source tree
and exports their config IDs, build metadata, Docker archives, complete
source-built context and package input hashes in the separate
`router-v7-unqualified-build-products` artifact. It does not push images,
change delivery pins, run image qualification, or grant runtime acceptance.
The receipt state is `BUILT_UNQUALIFIED`; it is not an image parity receipt.

An independently authorized publisher must preserve the original artifact
identity, validate/load both archives and bind actual registry digests to
their config IDs before publication. Then run the existing `candidate` mode
on the same source to compare the published pair against fresh builds.
Only the owning promotion flow may update delivery evidence after successful
qualification. Default `declared_delivery` verification remains unchanged.

Keep original artifacts before retention expires. A failed producer run or
missing/incomplete artifact is not successful image production. Local mock
tests validate boundaries, not real Docker build/load or registry parity.

Source binding checks the workflow, `scripts.ops` facade and shared CLI
dispatcher as well as plugin sources, package/lock files, webpack and bridge
tooling. Only the two plugins' generated `dist/**` trees are excluded from
source diff, untracked-input checks and source tree hashes. Their complete
built files remain captured and hashed separately in the build artifacts.

Absent or empty qualification inputs (including ordinary PR event contexts)
select strict `declared_delivery` checks. Only explicit `candidate` or
`produce_candidate` inputs select their respective special paths. Workflow
conditions and Python input normalization follow the same rule. Unknown
modes fail unconditional input validation before any build or image I/O.

Build metadata is preserved byte for byte. Identity checks prefer an explicit
`containerimage.config.digest`. If absent, the Docker driver's legacy
`containerimage.digest` is accepted only when it equals the independently
inspected built image config ID (or that ID in the authenticated parity
receipt). An explicit conflicting config ID is always rejected; a differing
manifest digest never substitutes for the built config ID.
