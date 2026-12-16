const fs = require("node:fs/promises");
const {join} = require("node:path");
const {performance} = require("node:perf_hooks");
const {chromium} = require("playwright");
const {
  collectPanelTerminalStates,
  createAuthenticatedApiContext,
  pngEvidence,
} = require("./rerender_grafana_screenshots.cjs");

const viewport = {width: 1366, height: 768};
const panelDeadlineMs = 30000;
const targets = [
  ["bioetl-run-explorer-v1", "1-run-explorer", 3010, "table"],
  ["bioetl-control-plane-v1", "2-replay-readiness", 9422, "stat"],
  ["bioetl-overview-v2", "3-run-overview", 9603, "stat"],
  ["bioetl-dq-v2", "4-data-quality", 9403, "table"],
  ["bioetl-incident-v1", "5-incident-workspace", 2010, "table"],
  ["isFoa0z7k", "grafana-metrics", 40, "stat"],
  ["UDdpyzz7z", "prometheus-2-0-stats", 40, "table"],
  ["rpfmFFz7z", "prometheus-stats-legacy", 5, "stat"],
];
const recordableStates = new Set(["healthy", "valid-empty", "not-applicable", "telemetry-absent"]);

function requestDescriptor(request, uid) {
  const path = new URL(request.url()).pathname;
  if (request.resourceType() === "document" && path.startsWith("/d/" + uid + "/")) {
    return {stage: "document"};
  }
  if (path.endsWith("/dashboards/" + uid + "/dto")) return {stage: "dashboard_model"};
  if (path.endsWith("/api/ds/query")) {
    const queries = request.postDataJSON()?.queries || [];
    const endpoints = [...new Set(queries.flatMap(query =>
      typeof query.url === "string" ? query.url.match(/\/ops\/[a-z0-9/-]+/ig) || [] : [],
    ))];
    const isVariable = endpoints.some(endpoint => /\/(filter-options|(?:run-)?catalog-status)$/.test(endpoint));
    return {stage: isVariable ? "variables" : "panel_data", endpoints};
  }
  if (/\/label\/[^/]+\/values$/.test(path)) return {stage: "variables"};
  return null;
}

function observeTraffic(page, uid) {
  const requests = new Map();
  const settling = [];
  function start(request) {
    const descriptor = requestDescriptor(request, uid);
    if (descriptor) {
      requests.set(request, {
        ...descriptor,
        observedAt: new Date().toISOString(),
        startMs: performance.now(),
      });
    }
  }
  async function finish(request) {
    const item = requests.get(request);
    if (!item) return;
    const response = await request.response();
    const timing = request.timing();
    item.elapsedMs = Math.round(performance.now() - item.startMs);
    item.browserPreSendMs = timing.requestStart < 0 ? null : Math.round(timing.requestStart);
    item.ttfbMs = timing.responseStart < 0 || timing.requestStart < 0
      ? null : Math.round(timing.responseStart - timing.requestStart);
    item.httpStatus = response?.status() ?? null;
    if (["variables", "panel_data"].includes(item.stage) && response) {
      const body = await response.json().catch(() => null);
      const results = Object.values(body?.results || {});
      item.resultErrors = results.filter(result => result.error || result.status >= 400).length;
      item.nonemptyFrames = results.flatMap(result => result.frames || []).filter(
        frame => frame.data?.values?.some(column => Array.isArray(column) && column.length > 0),
      ).length;
      item.source5xx = results.filter(result =>
        /\b(?:HTTP|status(?: code)?)[\s:]{1,8}5\d{2}\b/i.test(result.error || ""),
      ).length;
      item.backendCapacityErrors = results.filter(result =>
        /capacity_exhausted|source queue|queue is full/i.test(result.error || ""),
      ).length;
    }
  }
  function completed(request) {
    settling.push(finish(request));
  }
  function failed(request) {
    const item = requests.get(request);
    if (item) {
      item.elapsedMs = Math.round(performance.now() - item.startMs);
      item.failure = request.failure()?.errorText || "network failure";
    }
  }
  page.on("request", start);
  page.on("requestfinished", completed);
  page.on("requestfailed", failed);
  return async () => {
    page.off("request", start);
    page.off("requestfinished", completed);
    page.off("requestfailed", failed);
    await Promise.allSettled(settling);
    return Array.from(requests.values(), ({startMs, ...item}) => item);
  };
}

async function openView(page, [uid, slug, id, type], phase, params, out) {
  const sealTraffic = observeTraffic(page, uid);
  const startedAt = new Date().toISOString();
  const started = performance.now();
  const url = "/d/" + uid + "/" + slug + "?" + params;
  let state;
  let error;
  let domMs;
  try {
    await page.goto(url, {waitUntil: "domcontentloaded", timeout: panelDeadlineMs});
    domMs = Math.round(performance.now() - started);
    while (performance.now() - started < panelDeadlineMs) {
      [state] = await collectPanelTerminalStates(page, {uid, requiredPanels: [{id, title: "", type}]});
      if (!["blank", "loading"].includes(state.classification)) break;
      await page.waitForTimeout(250);
    }
  } catch (error_) {
    error = error_.name;
  }
  const elapsedMs = Math.round(performance.now() - started);
  const traffic = await sealTraffic();
  const classification = state?.classification || "unobserved";
  const terminal = state && !["blank", "loading"].includes(classification);
  const result = {
    uid, panelId: id, phase, startedAt, domMs, panelMs: terminal ? elapsedMs : null, elapsedMs,
    classification, reason: state?.reason, visibleValue: state?.bodyText?.slice(0, 180), error,
    correctDashboardUrl: new URL(page.url()).pathname.startsWith("/d/" + uid + "/"),
    http5xx: traffic.filter(item => item.httpStatus >= 500).length,
    networkTimeouts: traffic.filter(item => /timeout|timed_out/i.test(item.failure || "")).length,
    pendingAtCutoff: traffic.filter(item => !Object.hasOwn(item, "elapsedMs")).length,
    traffic,
  };
  const renderedData = traffic.some(item => item.stage === "panel_data" && item.nonemptyFrames > 0);
  result.panelResponseWithData = renderedData;
  const settledTraffic = traffic.every(item =>
    Object.hasOwn(item, "elapsedMs") && !item.failure && item.httpStatus < 400 && !item.resultErrors,
  );
  if (recordableStates.has(classification) && renderedData && settledTraffic && result.correctDashboardUrl) {
    const buffer = await page.screenshot({timeout: 8000}).catch(() => null);
    if (buffer) {
      const image = pngEvidence(buffer);
      if (image.width === viewport.width && image.height === viewport.height) {
        const filename = uid + "-" + phase + ".png";
        await fs.writeFile(join(out, filename), buffer);
        result.screenshot = {...image, filename};
      }
    }
  }
  return result;
}

async function main() {
  const baseURL = process.env.GRAFANA_BASE_URL || "http://127.0.0.1:3000";
  const from = process.env.GRAFANA_TIMING_FROM;
  const to = process.env.GRAFANA_TIMING_TO;
  const runId = process.env.GRAFANA_TIMING_RUN_ID;
  const pipeline = process.env.GRAFANA_TIMING_PIPELINE;
  if (!from || !to || !Number.isSafeInteger(Number(from)) || !Number.isSafeInteger(Number(to))
      || Number(from) >= Number(to) || !runId || !pipeline) {
    throw new Error("Set GRAFANA_TIMING_FROM and TO as absolute epoch milliseconds, RUN_ID and PIPELINE.");
  }
  const admission = await createAuthenticatedApiContext();
  const health = await admission.get("/api/health");
  if (!health.ok()) throw new Error("Grafana health failed before the sequential pass.");
  const version = (await health.json()).version;
  const storageState = await admission.storageState();
  await admission.dispose();
  const browser = await chromium.launch({headless: true, channel: process.env.GRAFANA_TIMING_BROWSER || "chrome"});
  const out = join("reports", "local", "grafana-render-timing", Date.now().toString());
  await fs.mkdir(out, {recursive: true});
  const params = new URLSearchParams({from, to, theme: "dark"});
  const scoped = new URLSearchParams(params);
  for (const [key, value] of Object.entries({workflow: "$__all", pipeline, run_type: "$__all", run_id: runId})) {
    scoped.set("var-" + key, value);
  }
  const report = {startedAt: new Date().toISOString(), version, browser: browser.version(), viewport,
    panelDeadlineMs, absoluteRange: {from, to}, runId, pipeline, views: []};
  try {
    for (const target of targets) {
      const [uid] = target;
      const context = await browser.newContext({baseURL, viewport, storageState});
      try {
        const page = await context.newPage();
        const urlParams = uid.startsWith("bioetl-") ? scoped : params;
        for (const phase of ["cold", "repeat"]) {
          const result = await openView(page, target, phase, urlParams, out);
          report.views.push(result);
          await fs.writeFile(join(out, "timing.json"), JSON.stringify(report, null, 2) + "\n");
          console.log(uid, phase, result.classification, result.elapsedMs, "ms", result.http5xx, "HTTP 5xx");
        }
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
  console.log(join(out, "timing.json"));
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
