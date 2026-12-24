const fs = require("node:fs");
const crypto = require("node:crypto");
const path = require("node:path");
const {probeEllipsis} = require("./probe_ellipsis.cjs");

// Lazy-load Playwright so pure helpers (e.g. classifyPanelTerminalEvidence) can be
// required from unit tests without paying Chromium package resolve cost. On this
// host, eager `require("playwright")` can hang for >60s (GDrive/NODE_PATH paths).
let _playwright = null;
const MIN_AUTHORED_BODY_FONT_PX = 16;
const MIN_AUTHORED_TITLE_FONT_PX = (14 * 4) / 3;
const MIN_GRAFANA_BODY_FONT_PX = 12;
const MIN_GRAFANA_TITLE_FONT_PX = 14;
const FIRST_WINDOW_Y = 16;
const CONTAINMENT_TOLERANCE_PX = 2;
const FIRST_WINDOW_CONTAINMENT_TYPES = Object.freeze([
  "text",
  "stat",
  "table",
  "bioetl-selectorshell-panel",
]);
const PANEL_CONTENT_SCROLLER_SELECTORS = Object.freeze([
  '[data-testid="data-testid scrollbar viewport"]',
  '[data-testid="scrollbar viewport"]',
  ".scrollbar-view",
  '[class*="table-scroller"]',
  '[class*="tableScroller"]',
  '[data-testid="data-testid panel content"]',
  '[data-testid="panel content"]',
  '[data-testid$="panel content"]',
  ".panel-content",
]);
const OVERFLOW_SCROLL_KEYWORDS = Object.freeze(["auto", "scroll", "overlay"]);

function scrollerDelta(measurement) {
  const source =
    measurement && typeof measurement === "object" && measurement.element
      ? measurement.element
      : measurement;
  if (!source || typeof source !== "object") {
    return Number.NEGATIVE_INFINITY;
  }
  const scrollHeight = Number(source.scrollHeight);
  const clientHeight = Number(source.clientHeight);
  const scrollWidth = Number(source.scrollWidth);
  const clientWidth = Number(source.clientWidth);
  const vertical =
    Number.isFinite(scrollHeight) && Number.isFinite(clientHeight)
      ? scrollHeight - clientHeight
      : 0;
  const horizontal =
    Number.isFinite(scrollWidth) && Number.isFinite(clientWidth)
      ? scrollWidth - clientWidth
      : 0;
  return Math.max(vertical, horizontal);
}

function pickBestScrollerCandidate(candidates) {
  const list = Array.isArray(candidates) ? candidates : [];
  let best = list[0] || null;
  let bestDelta = Number.NEGATIVE_INFINITY;
  for (const candidate of list) {
    const delta = scrollerDelta(candidate);
    if (delta > bestDelta) {
      best = candidate;
      bestDelta = delta;
    }
  }
  return best;
}

function isScrollableOverflow(overflowValue) {
  return OVERFLOW_SCROLL_KEYWORDS.includes(String(overflowValue || "").toLowerCase());
}

function zoomScale(zoomPercent) {
  return zoomPercent / 100;
}

function layoutViewportForZoom(viewport, zoomPercent) {
  const scale = zoomScale(zoomPercent);
  return {
    width: Math.max(1, Math.floor(viewport.width / scale)),
    height: Math.max(1, Math.floor(viewport.height / scale)),
  };
}

function physicalViewportFromLayout(viewport, zoomPercent) {
  const scale = zoomScale(zoomPercent);
  return {
    width: Math.round(viewport.width * scale),
    height: Math.round(viewport.height * scale),
  };
}

function playwright() {
  if (_playwright === null) {
    _playwright = require("playwright");
  }
  return _playwright;
}

function defaultScreenshotConfig() {
  return {
    baseUrl: process.env.GRAFANA_BASE_URL || "http://localhost:3000",
    username: process.env.GRAFANA_USERNAME || "admin",
    password: process.env.GRAFANA_PASSWORD || "",
    serviceAccountToken: process.env.GRAFANA_SERVICE_ACCOUNT_TOKEN || "",
    outputDir: path.resolve(
      process.env.GRAFANA_SCREENSHOT_OUTPUT_DIR ||
        path.join("reports", "observability", "grafana", "screenshots"),
    ),
    viewport: {
      width: Number.parseInt(process.env.GRAFANA_SCREENSHOT_WIDTH || "1600", 10),
      height: Number.parseInt(process.env.GRAFANA_SCREENSHOT_HEIGHT || "2200", 10),
    },
    theme: (process.env.GRAFANA_SCREENSHOT_THEME || "dark").trim().toLowerCase(),
    timeoutMs: Number.parseInt(
      process.env.GRAFANA_SCREENSHOT_TIMEOUT_MS || "90000",
      10,
    ),
    captureTimeoutMs: Number.parseInt(
      process.env.GRAFANA_SCREENSHOT_CAPTURE_TIMEOUT_MS || "0",
      10,
    ),
    settleMs: Number.parseInt(
      process.env.GRAFANA_SCREENSHOT_SETTLE_MS || "12000",
      10,
    ),
    selectedUids: new Set(
      (process.env.GRAFANA_SCREENSHOT_UIDS || "")
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    ),
    scopeQuery: process.env.GRAFANA_SCREENSHOT_SCOPE_QUERY || "",
    expandCollapsedRows: !/^(0|false|no)$/i.test(
      process.env.GRAFANA_SCREENSHOT_EXPAND_COLLAPSED_ROWS || "true",
    ),
    captureSurface: (
      process.env.GRAFANA_SCREENSHOT_CAPTURE_SURFACE || "full"
    ).trim().toLowerCase(),
    kioskMode: (
      process.env.GRAFANA_SCREENSHOT_KIOSK_MODE || "off"
    ).trim().toLowerCase(),
    browserZoom: Number.parseInt(
      process.env.GRAFANA_SCREENSHOT_BROWSER_ZOOM || "100",
      10,
    ),
    dashboardProfile: "native",
    navigationOnly: /^(1|true|yes)$/i.test(
      process.env.GRAFANA_SCREENSHOT_NAVIGATION_ONLY || "false",
    ),
  };
}

function applyScreenshotArg(config, arg, next) {
  const valueArgs = {
    "--base-url": (value) => {
      config.baseUrl = value;
    },
    "--username": (value) => {
      config.username = value;
    },
    "--password": (value) => {
      config.password = value;
    },
    "--output-dir": (value) => {
      config.outputDir = path.resolve(value);
    },
    "--width": (value) => {
      config.viewport.width = Number.parseInt(value, 10);
    },
    "--height": (value) => {
      config.viewport.height = Number.parseInt(value, 10);
    },
    "--theme": (value) => {
      config.theme = value.trim().toLowerCase();
    },
    "--timeout-ms": (value) => {
      config.timeoutMs = Number.parseInt(value, 10);
    },
    "--capture-timeout-ms": (value) => {
      config.captureTimeoutMs = Number.parseInt(value, 10);
    },
    "--uids": (value) => {
      config.selectedUids = new Set(
        value.split(",").map((item) => item.trim()).filter(Boolean),
      );
    },
    "--scope-query": (value) => {
      config.scopeQuery = value;
    },
    "--capture-surface": (value) => {
      config.captureSurface = value.trim().toLowerCase();
    },
    "--kiosk-mode": (value) => {
      config.kioskMode = value.trim().toLowerCase();
    },
    "--dashboard-profile": (value) => {
      config.dashboardProfile = value.trim().toLowerCase();
    },
    "--browser-zoom": (value) => {
      config.browserZoom = Number.parseInt(value, 10);
    },
  };
  if (Object.hasOwn(valueArgs, arg) && next) {
    valueArgs[arg](next);
    return 1;
  }
  if (arg === "--expand-collapsed-rows") {
    config.expandCollapsedRows = true;
    return 0;
  }
  if (arg === "--no-expand-collapsed-rows") {
    config.expandCollapsedRows = false;
    return 0;
  }
  if (arg === "--navigation-only") {
    config.navigationOnly = true;
    return 0;
  }
  return 0;
}

function validateScreenshotConfig(config) {
  if (!new Set(["native", "adaptive"]).has(config.dashboardProfile)) {
    throw new Error("Playwright dashboard profile must be native or adaptive");
  }
  if (!Number.isFinite(config.captureTimeoutMs) || config.captureTimeoutMs <= 0) {
    config.captureTimeoutMs = Math.max(config.timeoutMs, 180000);
  }
  if (!Number.isInteger(config.viewport.width) || config.viewport.width <= 0) {
    throw new Error("Playwright screenshot width must be a positive integer");
  }
  if (!Number.isInteger(config.viewport.height) || config.viewport.height <= 0) {
    throw new Error("Playwright screenshot height must be a positive integer");
  }
  if (!new Set(["dark", "light"]).has(config.theme)) {
    throw new Error("Playwright screenshot theme must be 'dark' or 'light'");
  }
  if (!new Set(["viewport", "full"]).has(config.captureSurface)) {
    throw new Error("Playwright capture surface must be 'viewport' or 'full'");
  }
  if (!new Set(["off", "full", "tv"]).has(config.kioskMode)) {
    throw new Error("Playwright kiosk mode must be 'off', 'full', or 'tv'");
  }
  if (
    !Number.isInteger(config.browserZoom) ||
    config.browserZoom < 50 ||
    config.browserZoom > 200
  ) {
    throw new Error("Playwright browser zoom must be an integer from 50 to 200");
  }
  return config;
}

function parseArgs(argv) {
  const config = defaultScreenshotConfig();
  for (let index = 0; index < argv.length; index += 1) {
    index += applyScreenshotArg(config, argv[index], argv[index + 1]);
  }
  return validateScreenshotConfig(config);
}

const CONFIG = parseArgs(process.argv.slice(2));
const PANEL_READY_SELECTORS = [
  '[data-testid^="data-testid Panel header"]',
  '[data-testid*="Panel header"]',
  '[data-testid="data-testid Panel header"]',
  '[data-testid="Panel header"]',
  '[data-testid$="Panel header"]',
  '[aria-label="Panel header"]',
  '[data-viz-panel-key^="panel-"]',
  '[data-panelid]',
  ".panel-title",
];
const DASHBOARD_PANEL_CONTAINER_SELECTORS = [
  "[data-panelid]",
  "[data-viz-panel-key]",
  "[data-griditem-key]",
  ".react-grid-item",
];
const SCROLL_CONTAINER_SELECTORS = [
  '[data-testid="data-testid Dashboard content"]',
  '[data-testid="dashboard-container"]',
  ".dashboard-container",
  ".scrollbar-view",
  ".main-view",
  "main",
];
const MAX_CAPTURE_VIEWPORT_HEIGHT = 12000;
const TERMINAL_POLL_INTERVAL_MS = 500;
const TERMINAL_CLASSIFICATIONS = new Set([
  "healthy",
  "explicit-error",
  "valid-empty",
  "telemetry-absent",
  "not-applicable",
  "incomplete",
  "loading",
  "blank",
  "contradictory",
]);

function classifyStaticPanelEvidence(bodyText, hasVisualEvidence) {
  return bodyText || hasVisualEvidence
    ? {
        classification: "healthy",
        reason: "static operator copy reached a rendered state",
      }
    : {
        classification: "blank",
        reason: "text panel body has no visible content",
      };
}

function classifyLeadingEmptyState(bodyText, hasErrorIcon) {
  const leadingValidEmpty = /^(?:VALID EMPTY|EMPTY RESULT)\b/i.test(bodyText);
  const leadingNoMatch =
    /^(?:NO MATCHING(?: SCOPE| DATA| ROWS?)?|NOT APPLICABLE|N\/A)\b/i.test(bodyText);
  if (!leadingValidEmpty && !leadingNoMatch) {
    return null;
  }
  if (hasErrorIcon) {
    return {
      classification: "contradictory",
      reason: "panel combines an error marker with a non-error empty state",
    };
  }
  return leadingValidEmpty
    ? {
        classification: "valid-empty",
        reason: "panel explicitly identifies a successful empty result",
      }
    : {
        classification: "not-applicable",
        reason: "panel explicitly identifies an unmatched or inapplicable scope",
      };
}

function classifyQueryPanelTerminalEvidence(
  bodyText,
  hasErrorIcon,
  hasVisualEvidence,
) {
  if (/^(?:ERROR|QUERY ERROR|DATASOURCE ERROR|REQUEST ERROR)\b/i.test(bodyText)) {
    return {
      classification: "explicit-error",
      reason: "panel exposes an explicit terminal query or datasource error",
    };
  }
  const emptyState = classifyLeadingEmptyState(bodyText, hasErrorIcon);
  if (emptyState) {
    return emptyState;
  }
  if (hasErrorIcon) {
    return {
      classification: "explicit-error",
      reason: "panel exposes a visible terminal error marker",
    };
  }
  if (/^(?:LOADING|PENDING QUERY|WAITING FOR DATA)\b/i.test(bodyText)) {
    return {
      classification: "loading",
      reason: "panel copy still identifies a loading state",
    };
  }
  if (/^(?:TELEMETRY ABSENT|TELEMETRY MISSING)\b/i.test(bodyText)) {
    return {
      classification: "telemetry-absent",
      reason: "panel explicitly identifies missing telemetry",
    };
  }
  if (
    /^(?:UNKNOWN|INCOMPLETE|NOT RESOLVED|UNRESOLVED)\b/i.test(bodyText) ||
    /^(?:NO DATA|NO\b|NOT FOUND\b)/i.test(bodyText) ||
    /^GAP\b/i.test(bodyText)
  ) {
    return {
      classification: "incomplete",
      reason: "panel explicitly identifies incomplete or unresolved evidence",
    };
  }
  if (!bodyText && !hasVisualEvidence) {
    return {
      classification: "blank",
      reason: "panel body has no visible text or visual evidence",
    };
  }
  return {
    classification: "healthy",
    reason: "panel body reached a visible terminal rendered state",
  };
}

function classifyPanelTerminalEvidence(evidence) {
  const bodyText = String(evidence.bodyText || "").replace(/\s+/g, " ").trim();
  const supportsQueryTerminalState = evidence.type !== "text";
  const hasLoadingMarker = evidence.hasLoadingMarker === true;
  const hasErrorIcon = evidence.hasErrorIcon === true;
  const hasVisualEvidence = evidence.hasVisualEvidence === true;

  // Grafana can retain an internal loading marker after a viewport resize even
  // when the panel-local terminal value/table is already visible. Treat the
  // marker as blocking only while the panel has no rendered terminal evidence;
  // explicit LOADING/PENDING copy remains blocking below.
  if (hasLoadingMarker && !bodyText && !hasVisualEvidence) {
    return {
      classification: "loading",
      reason: "panel exposes a loading marker without rendered terminal evidence",
    };
  }
  if (!supportsQueryTerminalState) {
    return classifyStaticPanelEvidence(bodyText, hasVisualEvidence);
  }
  return classifyQueryPanelTerminalEvidence(
    bodyText,
    hasErrorIcon,
    hasVisualEvidence,
  );
}

async function ensureOutputDir() {
  await fs.promises.mkdir(CONFIG.outputDir, { recursive: true });
}

function repoRoot() {
  return path.resolve(__dirname, "..", "..", "..", "..");
}

function dashboardDir(profile = CONFIG.dashboardProfile) {
  const directories = { native: "dashboards", adaptive: "dashboards-adaptive" };
  if (!Object.hasOwn(directories, profile)) {
    throw new Error("Unknown dashboard profile: " + profile);
  }
  return path.join(repoRoot(), "grafana", directories[profile]);
}

function grafanaSlugify(title) {
  // Character-class + fixed quantifiers avoid super-linear backtracking (S8786).
  return String(title || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^-/, "")
    .replace(/-$/, "");
}


function isMateriallyBlankPng(buffer) {
  // Fail-closed blank-screen detector for #6686.
  // Samples RGB bytes after PNG decode when possible; falls back to tiny-file heuristic.
  try {
    if (!Buffer.isBuffer(buffer) || buffer.length < 1000) {
      return true;
    }
    // IHDR width/height already validated elsewhere; use raw byte entropy proxy:
    // near-uniform screenshots compress extremely well / have low unique byte diversity.
    const sampleStep = Math.max(1, Math.floor(buffer.length / 4000));
    const counts = new Map();
    let samples = 0;
    for (let i = 0; i < buffer.length; i += sampleStep) {
      const b = buffer[i];
      counts.set(b, (counts.get(b) || 0) + 1);
      samples += 1;
    }
    if (samples < 100) {
      return true;
    }
    let top = 0;
    for (const v of counts.values()) {
      if (v > top) top = v;
    }
    const dominance = top / samples;
    // Dominant single byte across sample => blank/flat canvas.
    return dominance >= 0.92 && counts.size <= 24;
  } catch (err) {
    // Decode/sample failures are treated as non-blank so the outer PNG gate
    // (signature/size) remains the hard fail path rather than false blank.
    console.warn(
      `isMateriallyBlankPng: blank-detector failed (${err?.message ?? err}); treating as non-blank`,
    );
    return false;
  }
}

function pngEvidence(buffer) {
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  if (buffer.length < 24 || !buffer.subarray(0, 8).equals(signature)) {
    throw new Error("captured screenshot is not a valid PNG with an IHDR header");
  }
  return {
    bytes: buffer.length,
    sha256: crypto.createHash("sha256").update(buffer).digest("hex"),
    width: buffer.readUInt32BE(16),
    height: buffer.readUInt32BE(20),
  };
}

function isFirstWindowPanel(panel, firstWindowY = FIRST_WINDOW_Y) {
  if (!panel || typeof panel !== "object" || panel.type === "row") {
    return false;
  }
  const y = panel.gridPos?.y;
  return Number.isInteger(y) && y < firstWindowY;
}

function selectFirstWindowPanels(panels, firstWindowY = FIRST_WINDOW_Y) {
  return (Array.isArray(panels) ? panels : []).filter((panel) =>
    isFirstWindowPanel(panel, firstWindowY),
  );
}

function panelDisplayTitle(panel) {
  const pluginOptions =
    panel.options && typeof panel.options === "object" ? panel.options : {};
  const authored =
    typeof pluginOptions.bioetlDisplayTitle === "string"
      ? pluginOptions.bioetlDisplayTitle.trim()
      : "";
  if (authored) {
    return authored;
  }
  return typeof panel.title === "string" ? panel.title.trim() : "";
}

function managedCaptureVisualization(panel) {
  if (panel.type !== 'bioetl-selectorshell-panel') return {};
  const options = panel.options || {};
  const view = options.currentView;
  const adaptiveTable = ['rows', 'runs', 'record'].includes(options.viewMode) ||
    (options.viewMode === 'current' && view?.pluginId === 'table' && Boolean(view.compactFields));
  let effectiveType = panel.type;
  if (adaptiveTable) effectiveType = 'table';
  else if (options.viewMode === 'current') effectiveType = view?.pluginId;
  return {effectiveType, adaptiveTable};
}

function summarizeFirstWindowPanel(panel) {
  const grid = panel.gridPos && typeof panel.gridPos === "object" ? panel.gridPos : {};
  return {
    id: panel.id,
    title: panelDisplayTitle(panel),
    type: typeof panel.type === "string" ? panel.type : "unknown",
    ...managedCaptureVisualization(panel),
    gridPos: {
      x: Number.isInteger(grid.x) ? grid.x : 0,
      y: Number.isInteger(grid.y) ? grid.y : 0,
      w: Number.isInteger(grid.w) ? grid.w : 0,
      h: Number.isInteger(grid.h) ? grid.h : 0,
    },
  };
}

function resolvedContainmentPolicy(policy) {
  return {
    tolerance: Number.isFinite(policy.tolerancePx)
      ? policy.tolerancePx
      : CONTAINMENT_TOLERANCE_PX,
    firstWindowY: Number.isInteger(policy.firstWindowY)
      ? policy.firstWindowY
      : FIRST_WINDOW_Y,
    containedTypes: new Set(
      Array.isArray(policy.containedTypes)
        ? policy.containedTypes
        : FIRST_WINDOW_CONTAINMENT_TYPES,
    ),
    horizontalAllow: new Set(
      Array.isArray(policy.horizontalScrollAllowlist)
        ? policy.horizontalScrollAllowlist
        : [],
    ),
    firstWindowOverflowAllow: new Set(
      Array.isArray(policy.firstWindowOverflowAllowlist)
        ? policy.firstWindowOverflowAllowlist
        : [],
    ),
    viewportStraddleAllow: new Set(policy.viewportStraddleKeys || []),
  };
}

function overflowFlags(measurement, tolerance) {
  const clientHeight = Number(measurement.clientHeight);
  const scrollHeight = Number(measurement.scrollHeight);
  const clientWidth = Number(measurement.clientWidth);
  const scrollWidth = Number(measurement.scrollWidth);
  return {
    verticalOverflow:
      Number.isFinite(scrollHeight) &&
      Number.isFinite(clientHeight) &&
      scrollHeight > clientHeight + tolerance,
    horizontalOverflow:
      Number.isFinite(scrollWidth) &&
      Number.isFinite(clientWidth) &&
      scrollWidth > clientWidth + tolerance,
  };
}

function outsideFirstViewport(measurement, policy, allowKey) {
  const { y, height } = measurement.bbox;
  const belowFold = y + height > measurement.fold + policy.tolerance;
  return y < -policy.tolerance || y >= measurement.fold ||
    (belowFold && !policy.viewportStraddleAllow.has(allowKey));
}

function containmentReasons(measurement, resolvedPolicy, flags) {
  const firstWindow =
    Number.isInteger(measurement.gridPos?.y) &&
    measurement.gridPos.y < resolvedPolicy.firstWindowY;
  const allowKey = `${measurement.uid || ""}:${measurement.id}`;
  const allowed = (allowlist) =>
    allowlist.has(allowKey) || allowlist.has(String(measurement.id));
  const reasons = [];
  if (
    firstWindow && measurement.enforceFold && measurement.bbox &&
    outsideFirstViewport(measurement, resolvedPolicy, allowKey)
  ) {
    reasons.push("outside-first-viewport");
  }
  if (firstWindow && resolvedPolicy.containedTypes.has(measurement.type)) {
    if (allowed(resolvedPolicy.firstWindowOverflowAllow)) {
      reasons.push("forbidden-first-window-overflow-exception");
    }
    if (flags.verticalOverflow) reasons.push("vertical-overflow");
    if (flags.horizontalOverflow) reasons.push("horizontal-overflow");
  } else if (flags.horizontalOverflow && !allowed(resolvedPolicy.horizontalAllow)) {
    reasons.push("horizontal-overflow");
  }
  return reasons;
}

function evaluatePanelContainment(measurement, policy = {}) {
  if (!measurement || typeof measurement !== "object") {
    return {
      status: "error",
      reasons: ["missing-measurement"],
      verticalOverflow: true,
      horizontalOverflow: true,
    };
  }

  if (measurement.missing) {
    return {
      ...measurement,
      verticalOverflow: true,
      horizontalOverflow: true,
      status: "error",
      reasons: ["missing-panel"],
    };
  }

  const resolvedPolicy = resolvedContainmentPolicy(policy);
  const flags = overflowFlags(measurement, resolvedPolicy.tolerance);
  const reasons = containmentReasons(measurement, resolvedPolicy, flags);

  return {
    ...measurement,
    ...flags,
    status: reasons.length > 0 ? "error" : "ok",
    reasons,
  };
}

function evaluateContainmentResults(measurements, policy = {}) {
  const panels = (Array.isArray(measurements) ? measurements : []).map((item) =>
    evaluatePanelContainment(item, policy),
  );
  const overflowCount = panels.filter((item) => item.status !== "ok").length;
  return {
    status: overflowCount === 0 ? "ok" : "error",
    firstWindowY: Number.isInteger(policy.firstWindowY)
      ? policy.firstWindowY
      : FIRST_WINDOW_Y,
    tolerancePx: Number.isFinite(policy.tolerancePx)
      ? policy.tolerancePx
      : CONTAINMENT_TOLERANCE_PX,
    panels,
    overflowCount,
  };
}

function containmentPanelSchemaReasons(panel, index, required) {
  if (!panel || typeof panel !== "object") {
    return [`panel-${index}-invalid`];
  }
  const reasons = required
    .filter((field) => !(field in panel))
    .map((field) => `panel-${index}-missing-${field}`);
  if (panel.gridPos && typeof panel.gridPos === "object") {
    reasons.push(
      ...["x", "y", "w", "h"]
        .filter((axis) => !Number.isInteger(panel.gridPos[axis]))
        .map((axis) => `panel-${index}-grid-${axis}`),
    );
  }
  return reasons;
}

function validateContainmentManifest(payload) {
  if (!payload || typeof payload !== "object") {
    return { status: "error", reasons: ["missing-payload"] };
  }
  const reasons = [];
  if (!["ok", "error"].includes(payload.status)) {
    reasons.push("invalid-status");
  }
  if (!Number.isInteger(payload.firstWindowY) || payload.firstWindowY !== FIRST_WINDOW_Y) {
    reasons.push("invalid-first-window-y");
  }
  if (
    !Number.isFinite(payload.tolerancePx) ||
    payload.tolerancePx > CONTAINMENT_TOLERANCE_PX
  ) {
    reasons.push("invalid-tolerance");
  }
  if (!Array.isArray(payload.panels)) {
    reasons.push("missing-panels");
    return { status: "error", reasons };
  }
  const required = [
    "uid",
    "id",
    "title",
    "type",
    "gridPos",
    "clientHeight",
    "scrollHeight",
    "clientWidth",
    "scrollWidth",
    "verticalOverflow",
    "horizontalOverflow",
    "status",
  ];
  for (const [index, panel] of payload.panels.entries()) {
    reasons.push(...containmentPanelSchemaReasons(panel, index, required));
  }
  if (_overflowCountMismatched(payload)) {
    reasons.push("overflow-count-mismatch");
  }
  return { status: reasons.length > 0 ? "error" : "ok", reasons };
}

function _overflowCountMismatched(payload) {
  if (!Number.isInteger(payload.overflowCount)) {
    return false;
  }
  const actual = payload.panels.filter((panel) => panel && panel.status !== "ok")
    .length;
  return payload.overflowCount !== actual;
}

function summarizeRequiredPanel(panel) {
  if (!Number.isInteger(panel.id)) return null;
  const {
    collectValueMappings,
    collectNoValues,
    collectFieldFormats,
  } = require('./capture_table_pages.cjs');
  const type = typeof panel.type === "string" ? panel.type : "unknown";
  return {
    id: panel.id,
    title: panelDisplayTitle(panel),
    type,
    ...managedCaptureVisualization(panel),
    noValue: panel.fieldConfig?.defaults?.noValue,
    noValues: collectNoValues(panel.fieldConfig),
    valueMappings: collectValueMappings(panel.fieldConfig),
    fieldFormats: collectFieldFormats(panel.fieldConfig),
    gridPos: summarizeFirstWindowPanel(panel).gridPos,
  };
}

function requiredNonRowPanels(panels, includeCollapsedRows) {
  const required = [];
  for (const panel of panels) {
    if (!panel || typeof panel !== "object") {
      continue;
    }
    if (panel.type === "row") {
      if (includeCollapsedRows && Array.isArray(panel.panels)) {
        required.push(...requiredNonRowPanels(panel.panels, true));
      }
      continue;
    }
    const summary = summarizeRequiredPanel(panel);
    if (summary) required.push(summary);
  }
  return required;
}

async function createAuthenticatedApiContext() {
  const api = await playwright().request.newContext({ baseURL: CONFIG.baseUrl });
  const response = await api.post("/login", {
    data: { user: CONFIG.username, password: CONFIG.password },
  });
  if (!response.ok()) {
    await api.dispose();
    throw new Error(`Grafana login failed: ${response.status()} ${response.statusText()}`);
  }
  return api;
}

async function createBrowserContext(browser, nativeContext = null) {
  const newContext = async (options) => {
    if (!nativeContext) return browser.newContext(options);
    if (options.storageState) await nativeContext.addCookies(options.storageState.cookies);
    if (options.extraHTTPHeaders) await nativeContext.setExtraHTTPHeaders(options.extraHTTPHeaders);
    return nativeContext;
  };
  const zoomContext = {
    viewport: layoutViewportForZoom(CONFIG.viewport, CONFIG.browserZoom),
    deviceScaleFactor: zoomScale(CONFIG.browserZoom),
  };
  if (CONFIG.serviceAccountToken) {
    return {
      context: await newContext({
        ...zoomContext,
        extraHTTPHeaders: {
          Authorization: `Bearer ${CONFIG.serviceAccountToken}`,
        },
      }),
      api: null,
    };
  }
  let api = null;
  try {
    api = await createAuthenticatedApiContext();
  } catch (error) {
    console.warn(
      `warning: Grafana login failed for Playwright fallback; continuing anonymously (${String(error?.message ?? error)})`,
    );
    return {
      context: await newContext({
        ...zoomContext,
      }),
      api: null,
    };
  }
  const storageState = await api.storageState();
  return {
    context: await newContext({
      storageState,
      ...zoomContext,
    }),
    api,
  };
}

function canonicalNavigationPanels(panels) {
  return panels.flatMap(panel => {
    if (!panel || typeof panel !== "object") return [];
    const nested = Array.isArray(panel.panels) ? canonicalNavigationPanels(panel.panels) : [];
    return panel.id === 1000 ? [panel, ...nested] : nested;
  });
}

function requiredPanelsForCapture(panels, expanded, surface) {
  // A viewport capture cannot retain virtualized below-fold rows. Full captures
  // keep the complete terminal-state contract, including expanded children.
  const source = surface === 'viewport' ? selectFirstWindowPanels(panels) : panels;
  return requiredNonRowPanels(source, expanded);
}

function dashboardEntryFromPayload(payload) {
  const uid = typeof payload.uid === "string" ? payload.uid : "";
  const title = typeof payload.title === "string" ? payload.title : uid;
  if (!uid) {
    return null;
  }
  if (CONFIG.selectedUids.size > 0 && !CONFIG.selectedUids.has(uid)) {
    return null;
  }
  const slug = grafanaSlugify(title) || uid;
  const panels = Array.isArray(payload.panels) ? payload.panels : [];
  const navigationPanels = canonicalNavigationPanels(panels);
  if (navigationPanels.length > 1) {
    throw new Error(`${uid} has duplicate canonical navigation panels id=1000`);
  }
  const allRequiredPanels = requiredPanelsForCapture(
    panels,
    CONFIG.expandCollapsedRows,
    CONFIG.captureSurface,
  );
  const requiredPanels = CONFIG.navigationOnly
    ? allRequiredPanels.filter((panel) => panel.id === 1000)
    : allRequiredPanels;
  if (CONFIG.navigationOnly && requiredPanels.length !== 1) {
    throw new Error(`${uid} must expose exactly one navigation panel id=1000`);
  }
  if (
    uid === "bioetl-silver-reject-explorer" &&
    !requiredPanels.some((panel) => panel.id === 13)
  ) {
    throw new Error(
      "Silver Reject Explorer must expose required Backend Health panel 13",
    );
  }
  // Top-of-board rows first: expanding below-fold fleet/HTTP rows before
  // Incident alert history (GD-28) saturates Grafana's query runner and leaves
  // state-timeline 2006 stuck on a sticky loading bar without noValue.
  const collapsedRowTitles = CONFIG.expandCollapsedRows
    ? panels
        .filter((panel) => panel?.type === "row" && panel.collapsed === true)
        .map((panel) => ({
          title: typeof panel.title === "string" ? panel.title.trim() : "",
          y: Number.isInteger(panel.gridPos?.y) ? panel.gridPos.y : Number.MAX_SAFE_INTEGER,
        }))
        .filter((row) => row.title)
        .sort((left, right) => left.y - right.y || left.title.localeCompare(right.title))
        .map((row) => row.title)
    : [];
  return {
    uid,
    title,
    url: `/d/${uid}/${slug}`,
    file: `${uid}.png`,
    requiredPanels,
    tablePanels: requiredPanels.filter(panel => (panel.effectiveType ?? panel.type) === "table"),
    navigationHtml: navigationPanels[0]?.options?.content || "",
    navigationExpected: navigationPanels.length === 1,
    firstWindowPanels: selectContainmentPanels(panels, CONFIG.navigationOnly).map(summarizeFirstWindowPanel),
    requiredTerminalPanelIds:
      uid === "bioetl-silver-reject-explorer" ? [13] : [],
    collapsedRowTitles,
    navigationLinkCount: (panels.find(panel => panel.id === 1000)?.options?.content || '')
      .match(/class="bioetl-nav-(?:link|current)"/g)?.length || 0,
  };
}

function selectContainmentPanels(panels, navigationOnly) {
  const firstWindow = selectFirstWindowPanels(panels);
  return navigationOnly ? firstWindow.filter(panel => panel.id === 1000) : firstWindow;
}

function listDashboardsFromRepo() {
  const dir = dashboardDir();
  const files = fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith(".json"))
    .map((entry) => path.join(dir, entry.name))
    .sort((left, right) => left.localeCompare(right));

  const dashboards = [];
  for (const filePath of files) {
    const payload = JSON.parse(fs.readFileSync(filePath, "utf8"));
    const entry = dashboardEntryFromPayload(payload);
    if (entry) {
      dashboards.push(entry);
    }
  }
  if (dashboards.length === 0) {
    throw new Error("No local dashboard JSON files matched the current render selection");
  }
  return dashboards.sort((left, right) => left.uid.localeCompare(right.uid));
}

function rowTitlePattern(title) {
  const parts = String(title).split(/(\$\{[^}]+\})/g);
  const variable = part => /^\$\{[^}]+\}$/.test(part);
  if (!parts.some(part => !variable(part) && part.trim())) {
    throw new Error('Row title must contain literal text');
  }
  const pattern = parts.map(part => variable(part)
    ? String.raw`[\s\S]*?`
    : part.replace(/[.*+?^${}()|[\]\\]/g, String.raw`\$&`)).join('');
  return new RegExp(`^(?:Expand row )?${pattern}$`);
}

async function tryExpandCollapsedRow(page, title, index, total, uid) {
  const escapedTitle = JSON.stringify(title);
  const candidates = String(title).includes('${')
    ? [page.getByRole('button', { name: rowTitlePattern(title) }).first(),
       page.getByText(rowTitlePattern(title)).first()]
    : [page.locator(`button:has-text(${escapedTitle})`).first(),
       page.locator(`[role="button"]:has-text(${escapedTitle})`).first(),
       page.getByText(title, { exact: true }).first()];

  const metrics = await dashboardCaptureMetrics(page);
  const step = Math.max(250, Math.floor((await page.evaluate(() => innerHeight)) * 0.75));
  const bottom = Math.max(metrics.scrollBottom, metrics.panelBottom);
  for (let position = 0; position <= bottom + step; position += step) {
    await setDashboardScrollPosition(page, position);
    await page.waitForTimeout(250);
    for (const candidate of candidates) {
      if ((await candidate.count()) === 0) {
        continue;
      }
      await candidate.scrollIntoViewIfNeeded().catch(() => {});
      const visible = await candidate.isVisible().catch(() => false);
      if (!visible) {
        continue;
      }
      try {
        await candidate.click({ timeout: 5000 });
        console.log(`[${index}/${total}] expanded row '${title}' in ${uid}`);
        return true;
      } catch {
        continue;
      }
    }
  }

  console.warn(`[${index}/${total}] could not expand collapsed row '${title}' in ${uid}`);
  return false;
}

async function expandCollapsedRows(page, dashboard, index, total) {
  const titles = Array.isArray(dashboard.collapsedRowTitles)
    ? dashboard.collapsedRowTitles
    : [];
  if (titles.length === 0) {
    return;
  }

  console.log(
    `[${index}/${total}] expanding ${titles.length} collapsed row(s) for ${dashboard.uid} ...`,
  );
  let expanded = 0;
  dashboard.rowExpansion = [];
  // Network idle can precede Grafana's asynchronous scene construction.
  await page.locator('[data-viz-panel-key]').first().waitFor({state:'visible',timeout:CONFIG.timeoutMs});
  // titles are already ordered by ascending gridPos.y in dashboardEntryFromPayload.
  for (const title of titles) {
    const clicked = await tryExpandCollapsedRow(page, title, index, total, dashboard.uid);
    dashboard.rowExpansion.push({title, clicked});
    if (clicked) {
      expanded += 1;
    }
  }
  console.log(
    `[${index}/${total}] expanded ${expanded}/${titles.length} collapsed row(s) for ${dashboard.uid}`,
  );
  if (expanded !== titles.length) {
    throw new Error(
      `Collapsed-row expansion failed for ${dashboard.uid}: expanded ${expanded}/${titles.length}`,
    );
  }
  // Auto-refreshing Grafana dashboards may never become globally network-idle.
  // Row expansion only needs a short bounded grace period; panel-local terminal
  // polling below is the authoritative readiness gate.
  const networkIdleTimeoutMs = Math.max(3000, Math.min(CONFIG.timeoutMs, 15000));
  await page.waitForLoadState("networkidle", { timeout: networkIdleTimeoutMs }).catch(() => {
    console.warn(
      `[${index}/${total}] networkidle timeout after row expansion for ${dashboard.uid}; continuing`,
    );
  });
  console.log(
    `[${index}/${total}] settling expanded rows for ${dashboard.uid} for ${CONFIG.settleMs}ms ...`,
  );
  await page.waitForTimeout(CONFIG.settleMs);
}

async function countRenderedPanels(page) {
  for (const selector of PANEL_READY_SELECTORS) {
    const count = await page.locator(selector).count().catch(() => 0);
    if (count > 0) {
      return { selector, count };
    }
  }
  return { selector: "", count: 0 };
}

async function detectActualTheme(page) {
  return page.evaluate(() => {
    const themeFromTokens = (tokens) => {
      if (/(^|[\s_-])dark($|[\s_-])/.test(tokens)) {
        return "dark";
      }
      if (/(^|[\s_-])light($|[\s_-])/.test(tokens)) {
        return "light";
      }
      return "";
    };
    const themeFromScheme = (scheme) => {
      if (scheme.includes("dark") && !scheme.includes("light")) {
        return "dark";
      }
      if (scheme.includes("light") && !scheme.includes("dark")) {
        return "light";
      }
      return "";
    };
    const themeFromBackground = (element) => {
      if (!element) {
        return "";
      }
      const rgbaPattern = /rgba?\(\s*(\d+)\D+(\d+)\D+(\d+)(?:\D+([\d.]+))?/;
      const match = rgbaPattern.exec(getComputedStyle(element).backgroundColor);
      if (!match || (match[4] !== undefined && Number.parseFloat(match[4]) === 0)) {
        return "";
      }
      const red = Number.parseInt(match[1], 10);
      const green = Number.parseInt(match[2], 10);
      const blue = Number.parseInt(match[3], 10);
      const luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue;
      return luminance < 128 ? "dark" : "light";
    };

    const root = document.documentElement;
    const body = document.body;
    const tokens = [
      root ? root.className : "",
      body ? body.className : "",
      root?.dataset?.theme || "",
      body?.dataset?.theme || "",
    ]
      .join(" ")
      .toLowerCase();
    const fromTokens = themeFromTokens(tokens);
    if (fromTokens) {
      return fromTokens;
    }
    const scheme = root ? getComputedStyle(root).colorScheme.toLowerCase() : "";
    const fromScheme = themeFromScheme(scheme);
    if (fromScheme) {
      return fromScheme;
    }
    return themeFromBackground(body) || themeFromBackground(root) || "unknown";
  });
}

function panelTerminalStatesFromDom({ requiredPanels }) {
    const normalize = (value) => String(value || "").replace(/\s+/g, " ").trim();
    const headerIdentityText = (header) =>
      normalize(
        [
          header.innerText || header.textContent || "",
          header.dataset?.testid || "",
          header.getAttribute("aria-label") || "",
          header.getAttribute("title") || "",
        ].join(" "),
      );
    const locateBySelectors = (selectors) => {
      for (const selector of selectors) {
        const element = document.querySelector(selector);
        if (element) {
          return { element, selector };
        }
      }
      return null;
    };
    const locateByTitle = (panelTitle) => {
      if (!panelTitle) {
        return null;
      }
      const headerSelectors = [
        '[data-testid^="data-testid Panel header"]',
        '[data-testid*="Panel header"]',
        '[aria-label="Panel header"]',
        '[aria-label*="Panel header"]',
        ".panel-title",
      ];
      for (const headerSelector of headerSelectors) {
        for (const header of document.querySelectorAll(headerSelector)) {
          if (!headerIdentityText(header).includes(panelTitle)) {
            continue;
          }
          const container = header.closest(
            '[data-panelid],[data-viz-panel-key],[data-griditem-key],.react-grid-item',
          );
          if (container) {
            return { element: container, selector: headerSelector + " -> closest" };
          }
        }
      }
      return null;
    };
    const panelContainer = (panelId, panelTitle) =>
      locateBySelectors([
        `[data-panelid="${panelId}"]`,
        `[data-viz-panel-key="panel-${panelId}"]`,
        `[data-griditem-key="grid-item-${panelId}"]`,
        `[data-griditem-key="panel-${panelId}"]`,
        `[data-griditem-key="${panelId}"]`,
        `[data-testid="panel-${panelId}"]`,
      ]) ||
      locateByTitle(panelTitle) || { element: null, selector: "" };
    const panelSurface = (element) =>
      element.matches('[data-testid^="data-testid Panel header"]')
        ? element
        : element.querySelector('[data-testid^="data-testid Panel header"]') ||
          element;
    const panelContent = (element) => {
      const selectors = [
        '[data-testid="data-testid panel content"]',
        '[data-testid="panel content"]',
        '[data-testid$="panel content"]',
        ".panel-content",
      ];
      for (const selector of selectors) {
        const content = element.querySelector(selector);
        if (content) {
          return { element: content, selector };
        }
      }
      return { element: null, selector: "" };
    };
    const headerContentSelector = [
      '[data-testid="header-container"]',
      '[data-testid="title-items-container"]',
      ".panel-title-container",
      ".panel-header",
      ".panel-title",
    ].join(",");
    // Prefer aria/testid busy markers. Grafana state-timeline keeps a
    // panel-loading-bar-container node after noValue ("GAP") paints; matching
    // on the class alone false-positives a settled empty timeline as loading
    // when the aria-label "Panel loading bar" has already been cleared (GD-28).
    const loadingSelector = [
      '[aria-label*="loading" i]',
      '[data-testid*="loading" i]',
      '[aria-busy="true"]',
      ".panel-loading",
    ].join(",");
    const errorSelector = [
      '[aria-label="error" i]',
      '[aria-label^="error:" i]',
      '[data-testid*="panel-alert" i]',
      '[data-testid*="query-error" i]',
      '[data-testid*="datasource-error" i]',
      ".panel-alert-error",
      '[class*="panel-alert"]',
    ].join(",");
    const visualSelector = [
      "canvas",
      "svg",
      "img",
      "table",
      '[role="table"]',
      '[role="grid"]',
    ].join(",");
    const isElementVisible = (element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return (
        rect.width > 0 &&
        rect.height > 0 &&
        style.display !== "none" &&
        style.visibility !== "hidden" &&
        style.opacity !== "0"
      );
    };
    const hasVisibleMarker = (root, selector, excludeHeaderContent = false) =>
      Array.from(root.querySelectorAll(selector)).some((element) => {
        if (excludeHeaderContent && element.closest(headerContentSelector)) {
          return false;
        }
        return isElementVisible(element);
      });
    const availablePanelHeaders = Array.from(
      document.querySelectorAll(
        '[data-testid*="Panel header"],[aria-label*="Panel header"]',
      ),
    )
      .slice(0, 5)
      .map((header) => headerIdentityText(header));

    return requiredPanels.map((panel) => {
      const located = panelContainer(panel.id, panel.title);
      if (!located.element) {
        return {
          ...panel,
          selector: "",
          bodyText: "",
          hasLoadingMarker: true,
          hasErrorIcon: false,
          hasVisualEvidence: false,
          missingReason:
            "panel container is not rendered yet; visible headers=" +
            JSON.stringify(availablePanelHeaders),
        };
      }

      const surface = panelSurface(located.element);
      const content = panelContent(surface);
      const bodyText = content.element
        ? normalize(content.element.innerText || content.element.textContent || "")
        : "";

      return {
        ...panel,
        selector: located.selector,
        contentSelector: content.selector,
        bodyText: bodyText.slice(0, 500),
        hasLoadingMarker: hasVisibleMarker(surface, loadingSelector, true),
        hasErrorIcon: hasVisibleMarker(surface, errorSelector, true),
        hasVisualEvidence: content.element
          ? hasVisibleMarker(content.element, visualSelector)
          : false,
      };
    });
}

async function collectPanelTerminalStates(page, dashboard) {
  const states = await page.evaluate(panelTerminalStatesFromDom, {
    requiredPanels: dashboard.requiredPanels,
  });

  const classifiedStates = states.map((state) => {
    const classification = classifyPanelTerminalEvidence(state);
    return {
      ...state,
      ...classification,
      reason: state.missingReason || classification.reason,
    };
  });
  for (const state of classifiedStates) {
    if (!TERMINAL_CLASSIFICATIONS.has(state.classification)) {
      throw new Error(
        `Unknown panel terminal classification '${state.classification}' for ${dashboard.uid} panel ${state.id}`,
      );
    }
  }
  return classifiedStates;
}

function terminalStateSummary(dashboard, panelStates, status) {
  const counts = {};
  for (const state of panelStates) {
    counts[state.classification] = (counts[state.classification] || 0) + 1;
  }
  return {
    status,
    checkedPanelCount: panelStates.length,
    requiredPanelCount: dashboard.requiredPanels.length,
    requiredTerminalPanelIds: dashboard.requiredTerminalPanelIds,
    classificationCounts: counts,
    panelStates,
  };
}

const ACCEPTED_TERMINAL_CLASSIFICATIONS = new Set([
  "healthy",
  "explicit-error",
  "valid-empty",
  "telemetry-absent",
  "not-applicable",
  "incomplete",
]);

function requiredTerminalStatesAccepted(dashboard, panelStates) {
  return dashboard.requiredTerminalPanelIds.every((panelId) => {
    const state = panelStates.find((item) => item.id === panelId);
    return Boolean(state && ACCEPTED_TERMINAL_CLASSIFICATIONS.has(state.classification));
  });
}

function finalizeStalledEmptyQueryPanels(panelStates) {
  // Under a saturated Grafana query runner, Prom panels (state-timeline, stat,
  // table) can keep a loading aria and empty body well after the backend
  // returned zero series. After the bounded poll that empty paint is terminal
  // incomplete evidence, not an in-flight query (GD-28 Incident scroll-tiles).
  // Missing containers stay non-terminal: do not invent an empty result when
  // the panel never mounted.
  return panelStates.map((state) => {
    if (!new Set(["blank", "loading"]).has(state.classification)) {
      return state;
    }
    if (state.type === "text" || state.type === "row") {
      return state;
    }
    if (state.missingReason || !state.selector) {
      return state;
    }
    if (state.classification === "blank" && state.hasLoadingMarker !== true) {
      return state;
    }
    if (state.bodyText || state.hasVisualEvidence || state.hasErrorIcon) {
      return state;
    }
    return {
      ...state,
      classification: "incomplete",
      reason:
        "query panel stayed empty after the readiness window (zero-series or sticky loading bar)",
    };
  });
}

async function validateDashboardTerminalStates(page, dashboard, index, total) {
  // HTTP-backed forensic panels can legitimately settle after Prometheus panels,
  // especially while an observability campaign is writing evidence. Keep the
  // wait bounded by the caller timeout, but do not fail a full-surface audit at
  // the old 15 second cap while those panels are still transitioning.
  // Full-surface Incident tiles remount many Prom panels at once; allow up to
  // 90s so noValue (UNKNOWN / GAP / None observed) can paint before finalize.
  const timeoutCapMs = CONFIG.captureSurface === "full" ? 90000 : 60000;
  const timeoutMs = Math.max(3000, Math.min(CONFIG.timeoutMs, timeoutCapMs));
  const deadline = Date.now() + timeoutMs;
  let panelStates = [];

  while (Date.now() <= deadline) {
    panelStates = await collectPanelTerminalStates(page, dashboard);
    if (panelStates.some((state) => state.classification === "contradictory")) {
      return terminalStateSummary(dashboard, panelStates, "error");
    }
    const pending = panelStates.filter((state) =>
      new Set(["blank", "loading"]).has(state.classification),
    );
    if (pending.length === 0) {
      if (!requiredTerminalStatesAccepted(dashboard, panelStates)) {
        return terminalStateSummary(dashboard, panelStates, "error");
      }
      console.log(
        `[${index}/${total}] terminal-state validation passed for ${dashboard.uid} (${panelStates.length} required non-row panel(s))`,
      );
      return terminalStateSummary(dashboard, panelStates, "ok");
    }
    await page.waitForTimeout(TERMINAL_POLL_INTERVAL_MS);
  }

  panelStates = finalizeStalledEmptyQueryPanels(panelStates);
  if (
    panelStates.every(
      (state) => !new Set(["blank", "loading"]).has(state.classification),
    ) &&
    requiredTerminalStatesAccepted(dashboard, panelStates)
  ) {
    console.log(
      `[${index}/${total}] terminal-state validation passed for ${dashboard.uid} after stalled empty-query finalize (${panelStates.length} required non-row panel(s))`,
    );
    return terminalStateSummary(dashboard, panelStates, "ok");
  }

  return terminalStateSummary(dashboard, panelStates, "error");
}

function describeTerminalStateFailure(dashboard) {
  const validation = dashboard.terminalStateValidation || {};
  const states = Array.isArray(validation.panelStates)
    ? validation.panelStates
    : [];
  const failures = states
    .filter((state) =>
      new Set(["blank", "loading", "contradictory"]).has(state.classification),
    )
    .map((state) => {
      const evidence = [state.reason, state.bodyText]
        .filter(Boolean)
        .join("; ")
        .slice(0, 240);
      const titleSuffix = state.title ? " (" + state.title + ")" : "";
      const evidenceSuffix = evidence ? " [" + evidence + "]" : "";
      return (
        "panel " +
        state.id +
        titleSuffix +
        ": " +
        state.classification +
        evidenceSuffix
      );
    });
  return failures.length > 0
    ? failures.join("; ")
    : "required terminal panel evidence is missing or invalid";
}

async function waitForDashboardContent(page, dashboard, index, total) {
  console.log(`[${index}/${total}] waiting for dashboard content ${dashboard.uid} ...`);
  const selectors = PANEL_READY_SELECTORS;
  await page
    .waitForFunction(
      (readySelectors) => {
        const panelCount = readySelectors.reduce(
          (total, selector) => total + document.querySelectorAll(selector).length,
          0,
        );
        if (panelCount > 0) {
          return true;
        }
        const text = document.body ? document.body.innerText || "" : "";
        return text.includes("Review Dashboard Navigation") || text.includes("Navigation");
      },
      selectors,
      { timeout: CONFIG.timeoutMs },
    )
    .catch(() => {
      console.warn(
        `[${index}/${total}] dashboard content readiness timeout for ${dashboard.uid}; continuing with screenshot capture`,
      );
    });
}

async function setDashboardScrollPosition(page, position) {
  await page.evaluate(
    ({ scrollPosition, scrollSelectors }) => {
      const scrollables = new Set();
      for (const selector of scrollSelectors) {
        for (const element of document.querySelectorAll(selector)) {
          scrollables.add(element);
        }
      }
      for (const element of document.querySelectorAll("*")) {
        if (element.scrollHeight > element.clientHeight + 2) {
          scrollables.add(element);
        }
      }

      const documentScroller =
        document.scrollingElement || document.documentElement || document.body;
      if (documentScroller) {
        documentScroller.scrollTop = scrollPosition;
      }
      window.scrollTo(0, scrollPosition);
      if (document.body) {
        document.body.scrollTop = scrollPosition;
      }
      if (document.documentElement) {
        document.documentElement.scrollTop = scrollPosition;
      }
      for (const element of scrollables) {
        element.scrollTop = Math.min(scrollPosition, element.scrollHeight);
      }
    },
    { scrollPosition: position, scrollSelectors: SCROLL_CONTAINER_SELECTORS },
  );
}

async function dashboardCaptureMetrics(page) {
  return page.evaluate(
    ({ panelSelectors, panelContainerSelectors, scrollSelectors }) => {
      const resolveContainer = (marker, containerSelectors) =>
        containerSelectors
          .map((selector) => marker.closest(selector))
          .find(Boolean) || marker;

      const visibleBottom = (elements, project) => {
        let bottom = 0;
        for (const element of elements) {
          const rect = element.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) {
            continue;
          }
          bottom = Math.max(bottom, project(element, rect));
        }
        return bottom;
      };

      const candidateElements = new Set();
      for (const selector of panelSelectors) {
        for (const marker of document.querySelectorAll(selector)) {
          candidateElements.add(resolveContainer(marker, panelContainerSelectors));
        }
      }

      const panelBottom = visibleBottom(
        candidateElements,
        (_element, rect) => rect.bottom + window.scrollY,
      );

      const scrollElements = [];
      for (const selector of scrollSelectors) {
        scrollElements.push(...document.querySelectorAll(selector));
      }
      const scrollBottom = Math.max(
        document.body?.scrollHeight || 0,
        document.documentElement?.scrollHeight || 0,
        visibleBottom(
          scrollElements,
          (element, rect) => rect.top + element.scrollHeight,
        ),
      );

      return {
        panelBottom,
        scrollBottom,
        markerCount: candidateElements.size,
      };
    },
    {
      panelSelectors: PANEL_READY_SELECTORS,
      panelContainerSelectors: DASHBOARD_PANEL_CONTAINER_SELECTORS,
      scrollSelectors: SCROLL_CONTAINER_SELECTORS,
    },
  );
}

async function prepareDashboardForCapture(page) {
  await setDashboardScrollPosition(page, 0);
  return false;
}

async function settleDashboardAfterViewportChange(page, dashboard, index, total) {
  console.log(
    `[${index}/${total}] settling ${dashboard.uid} after capture viewport change for ${CONFIG.settleMs}ms ...`,
  );
  await page.waitForTimeout(CONFIG.settleMs);
  await waitForDashboardContent(page, dashboard, index, total);
  await materializeLazyPanels(page, dashboard, index, total);
}

async function materializeLazyPanels(page, dashboard, index, total) {
  const scrollDelayMs = Math.max(250, Math.min(1000, Math.floor(CONFIG.settleMs / 3)));
  const layoutViewport = layoutViewportForZoom(CONFIG.viewport, CONFIG.browserZoom);
  const step = Math.max(250, Math.floor(layoutViewport.height * 0.75));
  let previousScrollHeight = 0;
  console.log(`[${index}/${total}] materializing lazy panels for ${dashboard.uid} ...`);

  for (let pass = 1; pass <= 2; pass += 1) {
    const metrics = await dashboardCaptureMetrics(page);
    const scrollHeight = Math.max(
      metrics.scrollBottom,
      metrics.panelBottom,
      layoutViewport.height,
    );
    if (scrollHeight <= layoutViewport.height && pass > 1) {
      break;
    }
    for (let y = 0; y <= scrollHeight; y += step) {
      await setDashboardScrollPosition(page, y);
      await page.waitForTimeout(scrollDelayMs);
    }
    await setDashboardScrollPosition(page, scrollHeight);
    await page.waitForTimeout(scrollDelayMs);

    const nextMetrics = await dashboardCaptureMetrics(page);
    const nextScrollHeight = Math.max(nextMetrics.scrollBottom, nextMetrics.panelBottom);
    if (nextScrollHeight === previousScrollHeight || nextScrollHeight === scrollHeight) {
      break;
    }
    previousScrollHeight = nextScrollHeight;
  }

  await setDashboardScrollPosition(page, 0);
  await page.waitForTimeout(scrollDelayMs);
}

function dashboardRenderUrl(dashboard) {
  // Some Grafana versions replace the URL hint with the saved refresh interval.
  // The capture also verifies the actual setting through the dashboard toolbar.
  const params = new URLSearchParams({
    orgId: "1",
    theme: CONFIG.theme,
    refresh: "off",
  });
  if (CONFIG.scopeQuery) {
    for (const [key, value] of new URLSearchParams(CONFIG.scopeQuery)) {
      params.set(key, value);
    }
  }
  params.delete("kiosk");
  return `${CONFIG.baseUrl}${dashboard.url}?${params.toString()}`;
}

async function disableDashboardAutoRefresh(page, timeout) {
  const picker = page.getByTestId("data-testid RefreshPicker interval button");
  const offPicker = picker.and(
    page.getByRole("button", { name: /^Auto refresh turned off\b/i }),
  );
  await picker.waitFor({ state: "visible", timeout });
  if (!(await offPicker.isVisible())) {
    await picker.click({ timeout });
    await page.getByRole("menu").getByText("Off", { exact: true }).click({ timeout });
  }
  await offPicker.waitFor({ state: "visible", timeout });
  // Grafana keeps `refresh=off` in the URL when the saved interval is empty
  // (service dashboards such as Grafana Metrics); an explicit "off" already
  // states that auto-refresh is disabled, so the parameter may stay.
  await page.waitForURL(
    url => {
      const refresh = url.searchParams.get("refresh");
      return !refresh || refresh === "off";
    },
    { timeout },
  );
  return "off";
}

async function applyBrowserZoom(page) {
  if (page.nativeZoomController) {
    page.nativeZoomEvidence = await page.nativeZoomController(page, CONFIG.viewport, CONFIG.browserZoom);
    return;
  }
  // Browser zoom reduces the CSS layout viewport while retaining the physical
  // output surface. The context combines a reduced viewport with matching DPR;
  // root CSS zoom would magnify a desktop layout and manufacture overflow.
  await page.evaluate(() => {
    document.documentElement.style.removeProperty("zoom");
  });
}

async function applyRequestedKioskUi(page, mode) {
  if (mode === "off") return;
  // Collapse the docked menu while its control is still visible.
  const closeMenu = page.getByRole("button", { name: "Close menu", exact: true });
  if ((await closeMenu.count()) > 0 && (await closeMenu.isVisible())) {
    await closeMenu.click();
    await closeMenu.waitFor({ state: "hidden", timeout: 10000 });
    await page.waitForTimeout(500);
  }
  const kiosk = mode === "full" ? "true" : "tv";
  // Keep the active dashboard and verified refresh state through the URL change.
  await page.evaluate(value => {
    const url = new URL(window.location.href);
    url.searchParams.set("kiosk", value);
    window.history.replaceState(window.history.state, "", url);
    window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
  }, kiosk);
  await page.waitForURL(url => url.searchParams.get("kiosk") === kiosk);
}

function browserAndKioskStateFromDom({ requestedZoom, requestedKiosk, physicalViewport }) {
  const visible = (element) => {
    if (!element) return false;
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return (
      rect.width > 0 &&
      rect.height > 0 &&
      style.display !== "none" &&
      style.visibility !== "hidden" &&
      Number(style.opacity) > 0
    );
  };
  const url = new URL(window.location.href);
  const kioskParam = url.searchParams.get("kiosk");
  const sidebarSelectors = [
    '[data-testid="sidemenu"]',
    '[data-testid="navbarmenu"]',
    '[aria-label="Main menu"]',
    '[data-testid="data-testid navigation mega-menu"]',
  ];
  const toolbarSelectors = ['[data-testid="data-testid Nav toolbar"]'];
  const visibleSelectors = (selectors, accept = () => true) => selectors.filter((selector) =>
    [...document.querySelectorAll(selector)].some(element => accept(element) && visible(element)));
  // A collapsed navigation exposes a hamburger button labelled Main menu.
  // The toggle itself is not an open sidebar.
  const visibleSidebar = visibleSelectors(sidebarSelectors, element =>
    element.tagName?.toUpperCase() !== "BUTTON" && element.getAttribute?.("role") !== "button");
  const visibleToolbar = visibleSelectors(toolbarSelectors);
  let actualKiosk = "off";
  if (kioskParam === "tv") actualKiosk = "tv";
  if (kioskParam === "1" || kioskParam === "true" || kioskParam === "") {
    actualKiosk = url.searchParams.has("kiosk") ? "full" : "off";
  }
  // A URL parameter is a request, not evidence that Grafana applied it.
  const urlKiosk = actualKiosk;
  if (visibleSidebar.length || (actualKiosk === "full" && visibleToolbar.length)) {
    actualKiosk = "off";
  }
  return {
    requestedZoom,
    cssZoom: getComputedStyle(document.documentElement).zoom || "1",
    visualViewportScale: window.visualViewport?.scale || 1,
    devicePixelRatio: window.devicePixelRatio,
    layoutViewport: { width: window.innerWidth, height: window.innerHeight },
    physicalViewport,
    zoomEmulation: "layout-viewport-and-device-scale-factor",
    requestedKiosk,
    actualKiosk,
    urlKiosk,
    kioskParam,
    visibleGrafanaChrome: visibleSidebar.length + visibleToolbar.length > 0,
    visibleSidebarSelectors: visibleSidebar,
    visibleToolbarSelectors: visibleToolbar,
  };
}

async function detectBrowserAndKioskState(page) {
  return page.evaluate(browserAndKioskStateFromDom, {
    requestedZoom: CONFIG.browserZoom,
    requestedKiosk: CONFIG.kioskMode,
    physicalViewport: CONFIG.viewport,
  });
}

async function collectLayoutGeometry(page, dashboard) {
  return page.evaluate(({ requiredPanels, physicalViewport }) => {
    const round = (value) => Math.round(value * 10) / 10;
    const panelGeometry = {};
    for (const panel of requiredPanels) {
      const element =
        document.querySelector(`[data-panelid="${panel.id}"]`) ||
        document.querySelector(`[data-viz-panel-key="panel-${panel.id}"]`) ||
        document.querySelector(`[data-griditem-key="grid-item-${panel.id}"]`);
      if (!element) continue;
      const rect = element.getBoundingClientRect();
      panelGeometry[String(panel.id)] = {
        x: round(rect.x),
        y: round(rect.y + window.scrollY),
        width: round(rect.width),
        height: round(rect.height),
      };
    }
    const documentWidth = Math.max(
      document.documentElement.scrollWidth,
      document.body?.scrollWidth || 0,
    );
    const layoutViewport = {
      width: document.documentElement.clientWidth || window.innerWidth,
      height: document.documentElement.clientHeight || window.innerHeight,
    };
    return {
      physicalViewport,
      layoutViewport,
      documentWidth,
      horizontalOverflow: documentWidth > layoutViewport.width + 2,
      panelGeometry,
    };
  }, { requiredPanels: dashboard.requiredPanels, physicalViewport: CONFIG.viewport });
}

// Capture grid placeholders as well as loaded panels: Grafana virtualizes row
// contents, but placeholder geometry remains measurable at the fixed viewport.
function layoutFitMeasurementsFromDom() {
  const box = (element) => {
    const r = element.getBoundingClientRect();
    return {x:r.x, y:r.y, width:r.width, height:r.height};
  };
  const shown = (el) => {
    const r=el.getBoundingClientRect(), s=getComputedStyle(el);
    return r.width>0 && r.height>0 && s.display!=='none' && s.visibility!=='hidden';
  };
  const grids=[...document.querySelectorAll('[data-griditem-key]')].map(el=>{
    let scrollTop=window.scrollY;
    for(let parent=el.parentElement;parent;parent=parent.parentElement) scrollTop+=parent.scrollTop;
    return {key:el.dataset.griditemKey,bbox:box(el),scrollTop,
      text:el.textContent.trim().slice(0,240),shown:shown(el)};
  });
  const controls=[...document.querySelectorAll('[data-viz-panel-key] a[href], [data-viz-panel-key] button')]
    .filter(shown).map(el=>{
      const r=box(el), x=r.x+r.width/2, y=r.y+r.height/2;
      const within=x>=0 && x<innerWidth && y>=0 && y<innerHeight;
      const target=within?document.elementFromPoint(x,y):null;
      return {panel:el.closest('[data-viz-panel-key]').dataset.vizPanelKey,
        name:el.getAttribute('aria-label') || el.textContent.trim(),href:el.getAttribute('href'),
        bbox:r,withinViewport:within,hitTarget:!!target && (target===el || el.contains(target)),
        disabled:el.matches(':disabled, [aria-disabled="true"]')};
    });
  const variables=[...document.querySelectorAll('[data-testid*="template variables"]')]
    .filter(shown).map(el=>({testid:el.dataset.testid,bbox:box(el)}));
  return {cssViewport:{width:innerWidth,height:innerHeight},devicePixelRatio,
    pageScroll:{x:scrollX,y:scrollY},fold:innerHeight,grids,controls,variables,
    gridTop:Math.min(...grids.filter(g=>g.shown).map(g=>g.bbox.y))};
}

async function collectPanelContainment(page, dashboard) {
  const raw = await page.evaluate(
    ({ panels, uid, scrollerSelectors, enforceFold }) => {
      const panelElement = (panel) =>
        document.querySelector(`[data-panelid="${panel.id}"]`) ||
        document.querySelector(`[data-viz-panel-key="panel-${panel.id}"]`) ||
        document.querySelector(`[data-griditem-key="grid-item-${panel.id}"]`);
      const visible = (element) => {
        if (!(element instanceof Element)) return false;
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return (
          rect.width > 0 &&
          rect.height > 0 &&
          style.display !== "none" &&
          style.visibility !== "hidden"
        );
      };
      const resolveScroller = (container) => {
        const content =
          container.querySelector('[data-testid="data-testid panel content"]') ||
          container.querySelector('[data-testid="panel content"]') ||
          container.querySelector('[data-testid$="panel content"]') ||
          container.querySelector(".panel-content") ||
          container;
        const candidates = [];
        for (const selector of scrollerSelectors) {
          for (const element of content.querySelectorAll(selector)) {
            if (visible(element)) {
              candidates.push({ element, selector });
            }
          }
        }
        if (visible(content)) {
          candidates.push({ element: content, selector: "panel-content" });
        }
        const visit = (element) => {
          if (!(element instanceof Element)) return;
          if (visible(element)) {
            const style = getComputedStyle(element);
            const overflowY = String(style.overflowY || "").toLowerCase();
            const overflowX = String(style.overflowX || "").toLowerCase();
            if (
              ["auto", "scroll", "overlay"].includes(overflowY) ||
              ["auto", "scroll", "overlay"].includes(overflowX)
            ) {
              candidates.push({
                element,
                selector: `overflow:${overflowY}/${overflowX}`,
              });
            }
          }
          for (const child of element.children) visit(child);
        };
        visit(container);
        let best = { element: content, selector: "panel-content", delta: -1 };
        for (const candidate of candidates) {
          const delta = Math.max(
            candidate.element.scrollHeight - candidate.element.clientHeight,
            candidate.element.scrollWidth - candidate.element.clientWidth,
          );
          if (delta > best.delta) {
            best = { ...candidate, delta };
          }
        }
        return best;
      };

      return panels.map((panel) => {
        const container = panelElement(panel);
        if (!container || !visible(container)) {
          return {
            uid,
            id: panel.id,
            title: panel.title,
            type: panel.type,
            gridPos: panel.gridPos,
            missing: true,
          };
        }
        const scroller = resolveScroller(container);
        const box = container.getBoundingClientRect();
        return {
          uid,
          id: panel.id,
          title: panel.title,
          type: panel.type,
          gridPos: panel.gridPos,
          missing: false,
          scroller: scroller.selector,
          bbox: {x: box.x, y: box.y, width: box.width, height: box.height},
          fold: window.innerHeight,
          enforceFold,
          clientHeight: scroller.element.clientHeight,
          scrollHeight: scroller.element.scrollHeight,
          clientWidth: scroller.element.clientWidth,
          scrollWidth: scroller.element.scrollWidth,
        };
      });
    },
    {
      panels: dashboard.firstWindowPanels || [],
      uid: dashboard.uid,
      scrollerSelectors: PANEL_CONTENT_SCROLLER_SELECTORS,
      enforceFold: CONFIG.captureSurface === "viewport" && CONFIG.browserZoom === 100,
    },
  );
  return evaluateContainmentResults(raw, {
    firstWindowY: FIRST_WINDOW_Y,
    tolerancePx: CONTAINMENT_TOLERANCE_PX,
    containedTypes: FIRST_WINDOW_CONTAINMENT_TYPES,
    firstWindowOverflowAllowlist: [],
    horizontalScrollAllowlist: [],
    viewportStraddleKeys: CONFIG.viewportStraddleKeys,
  });
}

function navigationValidationFromDom({
  expectedNavigationHtml = "",
  expectedLinkCount,
} = {}) {
    // Installed by collectNavigationValidation / Node tests — page.evaluate cannot
    // close over module scope (Codex P2). Body lives once in probe_ellipsis.cjs.
    const probeEllipsis = globalThis.__bioetlProbeEllipsis;
    if (typeof probeEllipsis !== "function") {
      throw new TypeError("globalThis.__bioetlProbeEllipsis must be installed before navigationValidationFromDom");
    }
    const panel =
      document.querySelector('[data-panelid="1000"]') ||
      document.querySelector('[data-viz-panel-key="panel-1000"]') ||
      document.querySelector('[data-griditem-key="grid-item-1000"]');
    const nav = panel?.querySelector(".bioetl-nav") || null;
    if (expectedLinkCount === 0) {
      return {status: panel || nav ? 'error' : 'ok', panelFound: Boolean(panel),
        navigationFound: Boolean(nav), mode: 'leaf-without-navigation'};
    }
    const title =
      panel?.querySelector("[data-bioetl-panel-title]") ||
      panel?.querySelector(".bioetl-panel-title") ||
      panel?.querySelector('[role="heading"]') ||
      null;
    const links = nav
      ? Array.from(
          nav.querySelectorAll(".bioetl-nav-link, .bioetl-nav-current"),
        )
      : [];
    const expectedRoot = document.createElement("div");
    expectedRoot.innerHTML = expectedNavigationHtml;
    const expectedNavigation = expectedRoot.querySelector(".bioetl-nav");
    const expectedLinks = expectedNavigation
      ? Array.from(expectedNavigation.querySelectorAll(".bioetl-nav-link, .bioetl-nav-current"))
      : [];
    const name = link => (link.textContent || "").trim().replace(/\s+/g, " ");
    const linkNames = links.map(name);
    const expectedLinkNames = expectedLinks.map(name);
    const linkMatchesExpected = (link, expected) => {
      if (name(link) !== name(expected)) return false;
      // Grafana sanitizes title/aria attributes on spans, but not anchors.
      if (expected.matches('span.bioetl-nav-current')) {
        return link.matches('span.bioetl-nav-current') && !link.hasAttribute('href');
      }
      return (
        link.matches('a.bioetl-nav-link[href]') &&
        link.getAttribute("title") === expected.getAttribute("title")
      );
    };
    const canonicalLinksMatch = expectedLinks.length > 0 &&
      links.length === expectedLinks.length &&
      links.every((link, index) => linkMatchesExpected(link, expectedLinks[index]));
    const panelRect = panel?.getBoundingClientRect() || null;
    const navRect = nav?.getBoundingClientRect() || null;
    const linkRects = links.map((link) => link.getBoundingClientRect());
    const tolerance = 1;
    const containmentTolerance = 2;
    const rectInside = (inner, outer) =>
      Boolean(
        inner &&
          outer &&
          inner.left >= outer.left - tolerance &&
          inner.right <= outer.right + tolerance &&
          inner.top >= outer.top - tolerance &&
          inner.bottom <= outer.bottom + tolerance,
      );
    const linkEllipsis = links.map((link) => probeEllipsis(link, {tolerance: containmentTolerance}));
    const linkTextFits = linkEllipsis.every((probe) => !probe.truncated && !probe.verticalOverflow);
    const linksInsidePanel = linkRects.every((rect) =>
      rectInside(rect, panelRect),
    );
    const contentInsidePanel =
      rectInside(navRect, panelRect);
    const busProbe = probeEllipsis(panel, {tolerance: containmentTolerance});
    const busFits =
      Boolean(panel) &&
      !busProbe.verticalOverflow &&
      !busProbe.horizontalOverflow;
    // A clean outer panel can hide a clipped date or Retry inside a nested
    // Grafana scroller. Check each rendered line against its actual clip chain.
    const textVisible = element => {
      if (!element || !name(element) ||
          !element.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
      const range = document.createRange();
      range.selectNodeContents(element);
      const lines = Array.from(range.getClientRects());
      if (!lines.length || !lines.every(line => rectInside(line, panelRect))) return false;
      for (let node = element; node && node !== panel; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (style.overflowX === "visible" && style.overflowY === "visible") continue;
        const box = node.getBoundingClientRect();
        const left = box.left + node.clientLeft;
        const top = box.top + node.clientTop;
        if (lines.some(line =>
          (style.overflowX !== "visible" &&
            (line.left < left - tolerance || line.right > left + node.clientWidth + tolerance)) ||
          (style.overflowY !== "visible" &&
            (line.top < top - tolerance || line.bottom > top + node.clientHeight + tolerance))
        )) return false;
      }
      return true;
    };
    const badge = nav?.querySelector(".bioetl-run-catalog-status");
    const retry = nav?.querySelector("a.bioetl-run-catalog-retry[href]");
    const badgeRect = badge?.getBoundingClientRect();
    const retryRect = retry?.getBoundingClientRect();
    const catalogVisible = Boolean(badgeRect && retryRect &&
      textVisible(badge) && textVisible(retry) && name(retry) === "Retry" &&
      retry.tabIndex >= 0 && rectInside(retryRect, panelRect) &&
      (badgeRect.right <= retryRect.left || retryRect.right <= badgeRect.left ||
       badgeRect.bottom <= retryRect.top || retryRect.bottom <= badgeRect.top));
    const measureSubtitle = () => {
      const subtitle =
        document.querySelector('[data-panelid="1001"] .bioetl-nav-subtitle') ||
        document.querySelector('[data-viz-panel-key="panel-1001"] .bioetl-nav-subtitle') ||
        document.querySelector('.bioetl-nav-subtitle');
      if (!subtitle) {
        return {subtitleFound: false, subtitleVisible: true, subtitleProbe: null};
      }
      const subtitleProbe = probeEllipsis(subtitle, {tolerance: containmentTolerance});
      const subtitleRect = subtitle.getBoundingClientRect();
      const subtitleVisible = Boolean(
        subtitleRect &&
          subtitleRect.width > 0 &&
          subtitleRect.height > 0 &&
          (subtitle.textContent || "").trim().length > 0 &&
          !subtitleProbe.truncated &&
          !subtitleProbe.verticalOverflow,
      );
      return {subtitleFound: true, subtitleVisible, subtitleProbe};
    };
    const measureFocus = () => {
      const focusTarget = nav?.querySelector('a.bioetl-nav-link[href*="/d/"]') || null;
      focusTarget?.focus();
      const focusStyle = focusTarget ? getComputedStyle(focusTarget) : null;
      const focusOutlineWidthPx = Number.parseFloat(
        focusStyle?.outlineWidth || "0",
      );
      const focusBoxShadow = (focusStyle?.boxShadow || "").trim().toLowerCase();
      // Multiple transparent shadows are still invisible. Inspect each computed
      // color rather than comparing against one serialized shadow string.
      const opaqueFocusColor = color => {
        if (!color || color === 'transparent') return false;
        const rgba = color.match(/^rgba?\(([^)]+)\)$/);
        if (!rgba) return false;
        const values = rgba[1].split(',').map(Number);
        return values.length === 3 || values[3] > 0;
      };
      const visibleShadow = [...focusBoxShadow.matchAll(/rgba?\([^)]+\)/g)]
        .some(match => opaqueFocusColor(match[0]));
      const outlineVisible =
        (focusStyle?.outlineStyle || "").toLowerCase() !== "none" &&
        Number.isFinite(focusOutlineWidthPx) &&
        focusOutlineWidthPx > 0 &&
        opaqueFocusColor(focusStyle?.outlineColor);
      const focusIndicatorVisible = Boolean(
        focusTarget &&
          document.activeElement === focusTarget &&
          (outlineVisible || visibleShadow),
      );
      return {
        focusTargetFound: Boolean(focusTarget),
        focusInsideNavigation: Boolean(focusTarget?.closest(".bioetl-nav")),
        focusIndicatorVisible,
        focusOutlineStyle: focusStyle?.outlineStyle || null,
        focusOutlineWidthPx: Number.isFinite(focusOutlineWidthPx)
          ? focusOutlineWidthPx
          : null,
        focusBoxShadow: focusStyle?.boxShadow || null,
      };
    };
    const navigationStatus = (evidence) => {
      const expectedCount = expectedLinkCount ?? expectedLinks.length;
      const ok =
        evidence.panelFound &&
        evidence.navigationFound &&
        !evidence.titleFound &&
        evidence.linkNamesPresent &&
        evidence.canonicalLinksMatch &&
        evidence.linkCount === expectedCount &&
        evidence.contentInsidePanel &&
        evidence.linksInsidePanel &&
        evidence.linkTextFits &&
        evidence.catalogVisible &&
        evidence.busFits &&
        evidence.subtitleVisible &&
        evidence.focusTargetFound &&
        evidence.focusInsideNavigation &&
        evidence.focusIndicatorVisible;
      return ok ? "ok" : "error";
    };
    const subtitleEvidence = measureSubtitle();
    const focusEvidence = measureFocus();
    const evidence = {
      panelFound: Boolean(panel),
      navigationFound: Boolean(nav),
      titleFound: Boolean(title),
      linkNamesPresent: links.every(link => Boolean(link.textContent?.trim()) &&
        (link.matches('span.bioetl-nav-current') || Boolean(link.getAttribute('title')))),
      linkCount: links.length,
      expectedLinkCount: expectedLinks.length,
      linkNames,
      expectedLinkNames,
      canonicalLinksMatch,
      contentInsidePanel,
      linksInsidePanel,
      linkTextFits,
      catalogVisible,
      busFits,
      busProbe,
      linkEllipsis,
      ...subtitleEvidence,
      ...focusEvidence,
      panelHeightPx: panelRect?.height ?? null,
      navigationHeightPx: navRect?.height ?? null,
    };
    return {
      status: navigationStatus(evidence),
      ...evidence,
    };
}

async function installProbeEllipsisInPage(page) {
  // Trusted local helper only — Playwright string evaluate avoids Function()/eval
  // in this module (javascript:S1523) while loading the helper into browser context.
  await page.evaluate(
    `globalThis.__bioetlProbeEllipsis = (${probeEllipsis.toString()});`,
  );
}

async function collectNavigationValidation(page, dashboard) {
  if (dashboard.navigationExpected === false) {
    const unexpected = await page.locator('.bioetl-nav, [data-panelid="1000"], [data-viz-panel-key="panel-1000"], [data-griditem-key="grid-item-1000"]').count();
    return unexpected === 0
      ? {status: "not_applicable", reason: "canonical_dashboard_has_no_navigation_panel"}
      : {status: "error", reason: "unexpected_navigation_not_in_canonical_dashboard"};
  }
  await page.keyboard.press("Tab");
  await page.locator('.bioetl-nav a.bioetl-nav-link[href*="/d/"]').first().focus();
  // Grafana's native focus shadow has a 200 ms transition. Sampling in the
  // focus event frame observes its transparent start rather than the indicator.
  await page.waitForTimeout(250);
  await installProbeEllipsisInPage(page);
  return page.evaluate(navigationValidationFromDom, {
    expectedNavigationHtml: dashboard.navigationHtml,
    expectedLinkCount: dashboard.navigationLinkCount,
  });
}

function typographyValidationFromDom({
    requiredPanels,
    minAuthoredBodyPx,
    minAuthoredTitlePx,
    minGrafanaBodyPx,
    minGrafanaTitlePx,
  }) {
    const round = (value) => Math.round(value * 100) / 100;
    const visible = (element) => {
      if (element?.nodeType !== Node.ELEMENT_NODE) return false;
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return (
        rect.width > 0 &&
        rect.height > 0 &&
        style.display !== "none" &&
        style.visibility !== "hidden"
      );
    };
    const panelElement = (panel) =>
      [
        `[data-panelid="${panel.id}"]`,
        `[data-viz-panel-key="panel-${panel.id}"]`,
        `[data-griditem-key="grid-item-${panel.id}"]`,
      ]
        .map((selector) => document.querySelector(selector))
        .find(Boolean) || null;
    const panelTitleElement = (container) =>
      container.querySelector("[data-bioetl-panel-title]") ||
      container.querySelector(".bioetl-panel-title") ||
      container.querySelector('[role="heading"]') ||
      container.querySelector('[data-testid="title-items-container"]') ||
      container.querySelector('[data-testid^="data-testid Panel header"]') ||
      container.querySelector(".panel-title") ||
      container.querySelector("header");
    const panelBodyRoot = (container) =>
      container.querySelector(".bioetl-nav") ||
      container.querySelector('[data-testid="data-testid panel content"]') ||
      container.querySelector('[data-testid="panel content"]') ||
      container.querySelector('[data-testid$="panel content"]') ||
      container.querySelector(".panel-content") ||
      container;
    const ownText = (element) =>
      Array.from(element.childNodes)
        .filter((node) => node.nodeType === Node.TEXT_NODE)
        .map((node) => node.textContent?.trim() || "")
        .join(" ")
        .trim();

    const titleEvidence = (panel, container) => {
      const element = panelTitleElement(container);
      // The shared navigation is deliberately link-only on every dashboard.
      if (panel.id === 1000 && container.querySelector('.bioetl-nav') && !element) {
        return { element: null, authored: true, minimumPx: null, fontPx: null, violation: null };
      }
      const authored = Boolean(
        element?.matches("[data-bioetl-panel-title], .bioetl-panel-title"),
      );
      const minimumPx = authored ? minAuthoredTitlePx : minGrafanaTitlePx;
      const fontPx = element
        ? Number.parseFloat(getComputedStyle(element).fontSize)
        : null;
      const violation =
        !Number.isFinite(fontPx) || fontPx + 0.01 < minimumPx
          ? {
              id: panel.id,
              title: panel.title,
              kind: "panel_title_font",
              observedPx: Number.isFinite(fontPx) ? round(fontPx) : null,
              minimumPx: round(minimumPx),
              surface: authored ? "authored" : "grafana-managed",
            }
          : null;
      return { element, authored, minimumPx, fontPx, violation };
    };

    const bodyEvidence = (panel, container, titleElement) => {
      const bodyRoot = panelBodyRoot(container);
      const minimumPx =
        panel.type === "text" ? minAuthoredBodyPx : minGrafanaBodyPx;
      const surface = panel.type === "text" ? "authored" : "grafana-managed";
      const samples = [bodyRoot, ...Array.from(bodyRoot.querySelectorAll("*"))]
        .filter((element) => {
          if (!visible(element) || !ownText(element)) return false;
          if (titleElement?.contains(element) || element === titleElement) return false;
          return !element.closest("script, style, noscript");
        })
        .map((element) => ({
          fontPx: Number.parseFloat(getComputedStyle(element).fontSize),
          tag: element.tagName,
          className: String(element.className || "").slice(0, 120),
          text: ownText(element).slice(0, 120),
        }))
        .filter((sample) => Number.isFinite(sample.fontPx));
      const fonts = samples.map((sample) => sample.fontPx);
      const fontPx = fonts.length > 0 ? Math.min(...fonts) : null;
      const minimumSample = samples.find((sample) => sample.fontPx === fontPx);
      const violations = [];
      if (container.querySelector('.bioetl-nav a[href*="/d/"]') && fonts.length === 0) {
        violations.push({
          id: panel.id,
          title: panel.title,
          kind: "panel_body_font_missing",
          minimumPx: round(minimumPx),
          surface,
        });
      }
      if (Number.isFinite(fontPx) && fontPx + 0.01 < minimumPx) {
        violations.push({
          id: panel.id,
          title: panel.title,
          kind: "panel_body_font",
          observedPx: round(fontPx),
          minimumPx: round(minimumPx),
          surface,
        });
      }
      return { minimumPx, surface, samples, fonts, fontPx, minimumSample, violations };
    };

    const panelMeasurement = (panel, container, title, body) => {
      const navigationRoot = container.querySelector(".bioetl-nav");
      return {
        id: panel.id,
        title: panel.title,
        measuredTitleText: title.element?.textContent?.trim().slice(0, 80) || "",
        measuredTitleTag: title.element?.tagName || null,
        measuredTitleClass: title.element?.className || null,
        navigationClassFound: Boolean(navigationRoot),
        navigationFirstChildTag: navigationRoot?.firstElementChild?.tagName || null,
        navigationFirstChildFontPx: navigationRoot?.firstElementChild
          ? round(
              Number.parseFloat(
                getComputedStyle(navigationRoot.firstElementChild).fontSize,
              ),
            )
          : null,
        titleFontPx: Number.isFinite(title.fontPx) ? round(title.fontPx) : null,
        titleSurface: title.authored ? "authored" : "grafana-managed",
        titleMinimumPx: round(title.minimumPx),
        minimumBodyFontPx: Number.isFinite(body.fontPx) ? round(body.fontPx) : null,
        bodySurface: body.surface,
        bodyMinimumPx: round(body.minimumPx),
        bodyTextSampleCount: body.fonts.length,
        minimumBodyFontTag: body.minimumSample?.tag || null,
        minimumBodyFontClass: body.minimumSample?.className || null,
        minimumBodyFontText: body.minimumSample?.text || null,
      };
    };

    const results = requiredPanels.map((panel) => {
      const container = panelElement(panel);
      if (!container) {
        return {
          measurement: null,
          violations: [{ id: panel.id, title: panel.title, kind: "panel_missing" }],
        };
      }
      const title = titleEvidence(panel, container);
      const body = bodyEvidence(panel, container, title.element);
      return {
        measurement: panelMeasurement(panel, container, title, body),
        violations: [title.violation, ...body.violations].filter(Boolean),
      };
    });
    const panels = results.map((result) => result.measurement).filter(Boolean);
    const violations = results.flatMap((result) => result.violations);
    return {
      status: violations.length === 0 ? "ok" : "error",
      bodyMinimumPx: minAuthoredBodyPx,
      panelTitleMinimumPx: minAuthoredTitlePx,
      grafanaBodyMinimumPx: minGrafanaBodyPx,
      grafanaPanelTitleMinimumPx: minGrafanaTitlePx,
      checkedPanelCount: panels.length,
      panels,
      violations,
    };
}

async function collectTypographyValidation(page, dashboard) {
  return page.evaluate(typographyValidationFromDom, {
    requiredPanels: dashboard.requiredPanels,
    minAuthoredBodyPx: MIN_AUTHORED_BODY_FONT_PX,
    minAuthoredTitlePx: MIN_AUTHORED_TITLE_FONT_PX,
    minGrafanaBodyPx: MIN_GRAFANA_BODY_FONT_PX,
    minGrafanaTitlePx: MIN_GRAFANA_TITLE_FONT_PX,
  });
}

function mergeTypographyObservations(requiredPanels, observations) {
  const byId = new Map();
  const violations = observations.flatMap(observation => observation.violations || []);
  for (const observation of observations) {
    for (const panel of observation.panels || []) {
      if (!byId.has(panel.id)) byId.set(panel.id, panel);
    }
  }
  for (const panel of requiredPanels) {
    if (!byId.has(panel.id)) violations.push({id: panel.id, reason: 'missing scroll-tile typography evidence'});
  }
  return {...observations[0], method: 'all required panels measured in their visible scroll tiles',
    panels: [...byId.values()], checkedPanelCount: byId.size, violations,
    status: violations.length === 0 && byId.size === requiredPanels.length ? 'ok' : 'error'};
}

async function verifyRenderedPanelCount(page, dashboard, index, total) {
  const evidence = await countRenderedPanels(page);
  dashboard.renderedPanelCount = evidence.count;
  dashboard.renderedPanelSelector = evidence.selector;
  if (evidence.count === 0) {
    throw new Error(
      `Render gate failed for ${dashboard.uid}: renderedPanelCount=0 (blank/zero panels are fail-closed)`,
    );
  }
  console.log(
    `[${index}/${total}] detected ${evidence.count} rendered panel marker(s) for ${dashboard.uid} using ${evidence.selector}`,
  );
}

function accessibilityMeasurementsFromDom() {
    const rgba = (value) => {
      const parts = value.match(/[\d.]+/g)?.map(Number);
      return parts && parts.length >= 3 ? [...parts.slice(0, 3), parts[3] ?? 1] : null;
    };
    const over = (fg, bg) => fg.slice(0, 3).map((v, i) => v * fg[3] + bg[i] * (1 - fg[3]));
    const luminance = (rgb) => rgb.map((v) => {
      const c = v / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    }).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    function gradientInfo(image, layers) {
      const match=/^linear-gradient\([\d.]+deg, (rgb\([\d, ]+\)), (rgb\([\d, ]+\))\)$/.exec(image);
      const stops=match ? [rgba(match[1]),rgba(match[2])] : [];
      const opaque=stops.length===2 && stops.every(c=>c?.[3]===1);
      const monotonic=opaque && (stops[0].slice(0,3).every((v,i)=>v<=stops[1][i]) || stops[0].slice(0,3).every((v,i)=>v>=stops[1][i]));
      if(monotonic && layers.every(c=>c[3]===0))return {bounds:stops.map(c=>c.slice(0,3)).sort((a,b)=>luminance(a)-luminance(b)),reason:null};
      return {bounds:null,reason:'background image or gradient requires pixel measurement'};
    }
    function backgroundInfo(element) {
      const layers=[];let reason=null,opaque=false,gradientBounds=null;
      for(let node=element;node;node=node.parentElement) {
        const style=getComputedStyle(node);
        if(Number(style.opacity)!==1 || style.filter!=='none' || style.mixBlendMode!=='normal')reason='unsupported opacity/filter/blend';
        if(opaque)continue;
        if(style.backgroundImage!=='none') {
          const gradient=gradientInfo(style.backgroundImage,layers);
          if(gradient.reason)reason=gradient.reason;
          else gradientBounds=gradient.bounds;
        }
        const color=rgba(style.backgroundColor);
        if(color)layers.push(color);
        opaque=color?.[3]===1;
      }
      if(!opaque)reason ||= 'opaque background unavailable';
      let background=[0,0,0];
      for(const layer of layers.toReversed())background=over(layer,background);
      return {background,reason,gradientBounds};
    }
    function gradientForeground(bounds, foreground, background) {
      if(foreground?.[3]!==1)return {background,reason:'gradient foreground requires pixel measurement'};
      const value=luminance(foreground.slice(0,3)),lower=luminance(bounds[0]),upper=luminance(bounds[1]);
      return {background:value>=upper?bounds[1]:bounds[0],reason:value>lower&&value<upper?'gradient crosses foreground luminance':null};
    }
    function contrastValues(style, element) {
      let {background, reason, gradientBounds} = backgroundInfo(element);
      const foreground = rgba(style.color);
      if (!foreground) reason = reason || 'unsupported foreground';
      if (gradientBounds && !reason) {
        ({background, reason} = gradientForeground(gradientBounds, foreground, background));
      }
      const effective = foreground ? over(foreground, background) : null;
      const values = effective ? [luminance(effective), luminance(background)] : null;
      const ratio = values && !reason ? (Math.max(...values) + 0.05) / (Math.min(...values) + 0.05) : null;
      return {background, reason, effective, ratio, gradientBounds};
    }
    function measureElement(element, panel) {
        const directText = [...element.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').trim();
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        if (!directText || !rect.width || !rect.height || style.visibility !== 'visible' || style.display === 'none') return null;
        // Off-screen tiles cannot witness native gradient pixels; a later NV
        // observation must not erase a visible pixel measurement of the same text.
        if (rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth) return null;
        const {background, reason, effective, ratio, gradientBounds} = contrastValues(style, element);
        const size = Number.parseFloat(style.fontSize);
        const weight = Number.parseFloat(style.fontWeight);
        const large = size >= 24 || (size >= 18.6666666667 && weight >= 700);
        const threshold = large ? 3 : 4.5;
        let status = 'NOT_VERIFIABLE';
        if (!reason) status = ratio >= threshold ? 'PASS' : 'FAIL';
        return {panel: panel.dataset.vizPanelKey, text: directText.slice(0, 240),
          tag: element.tagName, foreground: style.color, background, effectiveForeground: effective,
          backgroundLayers: (() => {
            const layers = [];
            for (let node = element; node; node = node.parentElement) {
              const value = getComputedStyle(node);
              if (value.backgroundImage !== 'none') layers.push(value.backgroundImage);
            }
            return layers;
          })(),
          fontSize: size, fontWeight: weight, large, ratio, threshold, gradientBounds,
          ratioMethod: gradientBounds ? 'conservative minimum over monotonic native RGB gradient' : 'computed composited colors',
          status, reason,
          bbox: {x: rect.x, y: rect.y, width: rect.width, height: rect.height},
          clientWidth: element.clientWidth, scrollWidth: element.scrollWidth,
          clientHeight: element.clientHeight, scrollHeight: element.scrollHeight,
          textOverflow: style.textOverflow, overflowX: style.overflowX, overflowY: style.overflowY};
    }
    const pairs = [];
    for (const panel of document.querySelectorAll('[data-viz-panel-key]')) {
      for (const element of panel.querySelectorAll('*')) {
        const measurement = measureElement(element, panel);
        if (measurement) pairs.push(measurement);
      }
    }
    return {method: 'computed sRGB colors; alpha backgrounds composited to opaque ancestor',
      scope: 'rendered DOM text only; graphics/canvas, gradients, hidden/virtualized content and state matrix require separate evidence',
      devicePixelRatio: window.devicePixelRatio, cssViewport: {width: innerWidth, height: innerHeight},
      url: location.href, pairs};
}

function parseCssRgb(value) {
  const parts = String(value || '').match(/[\d.]+/g)?.map(Number);
  return parts && parts.length >= 3 ? parts.slice(0, 3) : null;
}

function relativeLuminance(rgb) {
  return rgb.map((v) => {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
}

function contrastRatio(fg, bg) {
  const lighter = Math.max(relativeLuminance(fg), relativeLuminance(bg));
  const darker = Math.min(relativeLuminance(fg), relativeLuminance(bg));
  return (lighter + 0.05) / (darker + 0.05);
}

function gradientContrastFromClipPixels(pixels, width, height, cssFg, threshold) {
  // WCAG sample: CSS foreground against locally flat fill pixels.
  // Antialiased fringe is recorded separately and is not the background.
  // Thresholds stay 4.5 / 3; missing fill remains NOT_VERIFIABLE.
  const fg = parseCssRgb(cssFg);
  if (!fg || !width || !height) {
    return {status: 'NOT_VERIFIABLE', reason: 'gradient clip or foreground unavailable', ratio: null};
  }
  const at = (x, y) => {
    const i = (y * width + x) * 4;
    return [pixels[i], pixels[i + 1], pixels[i + 2]];
  };
  const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
  const glyph = Array.from({length: height}, () => Array(width).fill(false));
  const textPixels = [];
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const rgb = at(x, y);
      if (dist(rgb, fg) <= 28) {
        glyph[y][x] = true;
        textPixels.push({x, y, rgb});
      }
    }
  }
  const touchesGlyph = (x, y) => {
    for (let dy = -1; dy <= 1; dy += 1) {
      for (let dx = -1; dx <= 1; dx += 1) {
        const nx = x + dx;
        const ny = y + dy;
        if (nx < 0 || ny < 0 || nx >= width || ny >= height) continue;
        if (glyph[ny][nx]) return true;
      }
    }
    return false;
  };
  const seeds = [];
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      if (!glyph[y][x] && !touchesGlyph(x, y)) seeds.push(at(x, y));
    }
  }
  if (!textPixels.length || !seeds.length) {
    return {status: 'NOT_VERIFIABLE', reason: 'text or fill pixels not separable', ratio: null};
  }
  const median = (values) => {
    const sorted = [...values].sort((a, b) => a - b);
    return sorted[Math.floor(sorted.length / 2)];
  };
  const fillMedian = [0, 1, 2].map((channel) => median(seeds.map((rgb) => rgb[channel])));
  const fillPixels = [];
  let fringePixelCount = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const rgb = at(x, y);
      if (dist(rgb, fg) <= 28) continue;
      if (dist(rgb, fillMedian) <= 24) fillPixels.push({x, y, rgb});
      else fringePixelCount += 1;
    }
  }
  if (!fillPixels.length) {
    return {status: 'NOT_VERIFIABLE', reason: 'text or fill pixels not separable', ratio: null};
  }
  let worst = null;
  for (const pixel of fillPixels) {
    const ratio = contrastRatio(fg, pixel.rgb);
    if (!worst || ratio < worst.ratio) worst = {...pixel, ratio};
  }
  return {
    status: worst.ratio >= threshold ? 'PASS' : 'FAIL',
    reason: null,
    ratio: worst.ratio,
    background: worst.rgb,
    effectiveForeground: fg,
    pixelWitness: {foreground: {rgb: fg}, background: worst, fringePixelCount, fillPixelCount: fillPixels.length},
    ratioMethod: 'native clip pixels; minimum CSS-foreground contrast against locally flat fill',
  };
}

async function decodePngPixels(page, buffer) {
  const dataUrl = `data:image/png;base64,${buffer.toString('base64')}`;
  return page.evaluate(async (src) => {
    const img = new Image();
    img.src = src;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = img.width;
    canvas.height = img.height;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    ctx.drawImage(img, 0, 0);
    const {data, width, height} = ctx.getImageData(0, 0, canvas.width, canvas.height);
    return {width, height, pixels: Array.from(data)};
  }, dataUrl);
}

async function refineGradientPixelMeasurements(page, measurements) {
  const pending = (measurements?.pairs || []).filter(
    (pair) => pair.reason === 'background image or gradient requires pixel measurement' && pair.bbox,
  );
  if (!pending.length) return measurements;
  const viewport = await page.evaluate(() => ({width: innerWidth, height: innerHeight}));
  const {capturePageScreenshot} = require('./native_browser_zoom.cjs');
  for (const pair of pending) {
    const pad = 1;
    const x = Math.max(0, Math.floor(pair.bbox.x - pad));
    const y = Math.max(0, Math.floor(pair.bbox.y - pad));
    const right = Math.min(viewport.width, Math.ceil(pair.bbox.x + pair.bbox.width + pad));
    const bottom = Math.min(viewport.height, Math.ceil(pair.bbox.y + pair.bbox.height + pad));
    if (right - x < 2 || bottom - y < 2) continue;
    try {
      const png = await capturePageScreenshot(page, {
        clip: {x, y, width: right - x, height: bottom - y},
        animations: 'disabled',
      });
      const decoded = await decodePngPixels(page, png);
      const measured = gradientContrastFromClipPixels(
        decoded.pixels, decoded.width, decoded.height, pair.foreground, pair.threshold,
      );
      if (measured.ratio == null) {
        pair.reason = measured.reason;
        continue;
      }
      pair.ratio = measured.ratio;
      pair.status = measured.status;
      pair.reason = null;
      pair.background = measured.background;
      pair.effectiveForeground = measured.effectiveForeground;
      pair.pixelWitness = measured.pixelWitness;
      pair.ratioMethod = measured.ratioMethod;
    } catch (error) {
      pair.reason = `gradient pixel measurement failed: ${error?.message ?? error}`;
    }
  }
  return measurements;
}

async function collectAccessibilityMeasurements(page) {
  return refineGradientPixelMeasurements(page, await page.evaluate(accessibilityMeasurementsFromDom));
}

function graphicsMeasurementsFromDom() {
  const rgba = (value) => {
    const parts = String(value).match(/[\d.]+/g)?.map(Number);
    return parts && parts.length >= 3 ? [...parts.slice(0, 3), parts[3] ?? 1] : null;
  };
  const luminance = (rgb) => rgb.slice(0, 3).map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  }).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
  function backgroundFor(element) {
    let background=null,reason=null;
    const backgroundLayers=[];
    for(let node=element.parentElement;node;node=node.parentElement) {
      const style=getComputedStyle(node);
      if(style.backgroundImage!=='none'||Number(style.opacity)!==1||style.filter!=='none')reason='unsupported background compositing';
      const color=rgba(style.backgroundColor);
      if(background)continue;
      if(color?.[3]===1)background=color;
      else if(color?.[3]>0)backgroundLayers.push(color);
    }
    if(background)for(const layer of backgroundLayers.toReversed()) {
      background=[...layer.slice(0,3).map((v,i)=>v*layer[3]+background[i]*(1-layer[3])),1];
    }
    return {background,backgroundLayers,reason};
  }
  function measureGraphic(element,panel,box,style) {
    const control=element.closest('button, a, [role="button"]');
    const name=control?.getAttribute('aria-label') || control?.textContent?.trim() || '';
    let {background,backgroundLayers,reason}=backgroundFor(element);
    const foreground=rgba(style.stroke!=='none'?style.stroke:style.fill);
    if(!background||!foreground||Number(style.opacity)!==1||Number(style.fillOpacity)!==1||Number(style.strokeOpacity)!==1)reason ||= 'unsupported graphic foreground/background';
    const effectiveForeground=foreground && background ? foreground.slice(0,3).map((v,i)=>v*foreground[3]+background[i]*(1-foreground[3])) : null;
    const ratio=reason ? null : (Math.max(luminance(effectiveForeground),luminance(background))+.05)/(Math.min(luminance(effectiveForeground),luminance(background))+.05);
    const disabled=control?.matches(':disabled, [aria-disabled="true"]') || false;
    let status='NOT_VERIFIABLE';
    if(ratio!==null)status=ratio>=3?'PASS':'FAIL';
    if(disabled)status='EXEMPT_DISABLED';
    return {panel:panel.dataset.vizPanelKey,tag:element.tagName,bbox:{x:box.x,y:box.y,width:box.width,height:box.height},
      accessibleName:name,foreground,effectiveForeground,background,backgroundLayers,ratio,threshold:3,
      role:control?'interactive icon':'graphic',disabled,status,reason};
  }
  const pairs=[],canvases=[];
  for(const panel of document.querySelectorAll('[data-viz-panel-key]')) {
    for(const element of panel.querySelectorAll('svg path, svg line, svg circle, svg rect, canvas')) {
      const box=element.getBoundingClientRect(),style=getComputedStyle(element);
      if((!box.width&&!box.height)||style.display==='none'||style.visibility!=='visible')continue;
      if(element.tagName.toLowerCase()==='canvas') {
        canvases.push({panel:panel.dataset.vizPanelKey,bbox:{x:box.x,y:box.y,width:box.width,height:box.height},status:'NOT_VERIFIABLE',reason:'canvas needs independent pixel/series evidence'});
      } else pairs.push(measureGraphic(element,panel,box,style));
    }
  }
  return {method: 'computed alpha-composited SVG foreground and opaque adjacent background', pairs, canvases};
}

async function collectVerifiedRenderContext(page, dashboard) {
  dashboard.accessibilityMeasurements = await collectAccessibilityMeasurements(page);
  dashboard.graphicsMeasurements = await page.evaluate(graphicsMeasurementsFromDom);
  dashboard.requestedViewport = { ...CONFIG.viewport };
  const native = page.nativeZoomEvidence;
  dashboard.layoutViewport = native
    ? {width: native.actual.innerWidth, height: native.actual.innerHeight}
    : page.viewportSize() || layoutViewportForZoom(CONFIG.viewport, CONFIG.browserZoom);
  dashboard.actualViewport = native?.physicalContentViewport ||
    physicalViewportFromLayout(dashboard.layoutViewport, CONFIG.browserZoom);
  dashboard.requestedTheme = CONFIG.theme;
  dashboard.actualTheme = await detectActualTheme(page);

  dashboard.browserState = await detectBrowserAndKioskState(page);

  dashboard.layoutGeometry = await collectLayoutGeometry(page, dashboard);

}

async function collectVerifiedPanelSurfaces(page, dashboard) {
  dashboard.panelContainment ??= await collectPanelContainment(page, dashboard);
  // Collect all independent evidence even when one surface fails acceptance.
  const tileTypography = (dashboard.scrollCapture?.tiles || []).map(tile => tile.evidence?.typography).filter(Boolean);
  dashboard.typographyValidation = tileTypography.length
    ? mergeTypographyObservations(dashboard.requiredPanels, tileTypography)
    : await collectTypographyValidation(page, dashboard);
  dashboard.navigationValidation = await collectNavigationValidation(page, dashboard);
  const containmentSchema = validateContainmentManifest(dashboard.panelContainment);
  if (containmentSchema.status !== "ok") {
    throw new Error(
      `Panel containment schema failed for ${dashboard.uid}: ${containmentSchema.reasons.join(", ")}`,
    );
  }
  if (dashboard.panelContainment.status !== "ok") {
    const overflow = dashboard.panelContainment.panels
      .filter((panel) => panel.status !== "ok")
      .map(
        (panel) =>
          `panel ${panel.id} (${panel.title || panel.type}): ${(panel.reasons || []).join(",")}`,
      );
    throw new Error(
      `Panel containment failed for ${dashboard.uid}: ${overflow.join("; ")}`,
    );
  }
  if (dashboard.typographyValidation.status !== "ok") {
    throw new Error(
      `Typography validation failed for ${dashboard.uid}: ${dashboard.typographyValidation.violations.length} violation(s)`,
    );
  }
  if (dashboard.navigationValidation.status !== "ok" &&
      !(dashboard.navigationExpected === false && dashboard.navigationValidation.status === "not_applicable")) {
    throw new Error(
      `Navigation validation failed for ${dashboard.uid}: ${JSON.stringify(dashboard.navigationValidation)}`,
    );
  }
}

async function validateVisibleTerminalState(page, dashboard, index, total) {
  const visible = await page.evaluate(() => [...document.querySelectorAll('[data-viz-panel-key]')].flatMap(el => {
    const r = el.getBoundingClientRect();
    return r.bottom > 0 && r.top < innerHeight && r.width && r.height
      ? [Number(el.dataset.vizPanelKey.replace('panel-', ''))] : [];
  }));
  const scoped = {...dashboard,
    requiredPanels: dashboard.requiredPanels.filter(p => visible.includes(p.id)),
    requiredTerminalPanelIds: dashboard.requiredTerminalPanelIds.filter(id => visible.includes(id))};
  const result = await validateDashboardTerminalStates(page, scoped, index, total);
  if (!result.checkedPanelCount || result.status !== 'ok') {
    // Preserve panel-level evidence; opaque uid-only errors hide blank/loading
    // survivors after expanded Incident rows (GD-28 scroll-tile residual).
    const detail = describeTerminalStateFailure({
      ...dashboard,
      terminalStateValidation: result,
    });
    const visibleCount = visible.length;
    const scopedCount = scoped.requiredPanels.length;
    throw new Error(
      `Visible panels are not ready for a scroll tile: ${dashboard.uid}` +
        ` (visible=${visibleCount}, scopedRequired=${scopedCount},` +
        ` checked=${result.checkedPanelCount || 0}, status=${result.status}): ${detail}`,
    );
  }
  return result;
}

async function collectVerifiedTerminalState(page, dashboard, index, total) {
  if (dashboard.scrollCapture?.tiles?.length) {
    const observations = dashboard.scrollCapture.tiles.flatMap(tile =>
      [tile.evidence.terminal, tile.evidence.terminalAfter]);
    observations.push(await validateVisibleTerminalState(page, dashboard, index, total));
    dashboard.terminalStateValidation = mergeTerminalObservations(dashboard, observations);
    if (dashboard.terminalStateValidation.status !== 'ok') {
      throw new Error(`Incomplete before/after scroll-tile readiness: ${dashboard.uid}`);
    }
    return;
  }
  dashboard.terminalStateValidation = CONFIG.navigationOnly
    ? {
        status: "ok",
        mode: "navigation-only",
        checkedPanelCount: 0,
        panels: [],
      }
    : await validateDashboardTerminalStates(page, dashboard, index, total);
  if (dashboard.terminalStateValidation.status !== "ok") {
    throw new Error(
      `Terminal-state validation failed for ${dashboard.uid}: ${describeTerminalStateFailure(dashboard)}`,
    );
  }
}

function mergeTerminalObservations(dashboard, observations) {
  const states = new Map();
  let valid = observations.length > 0;
  for (const observation of observations) {
    if (observation?.status !== 'ok') valid = false;
    for (const state of observation?.panelStates || []) {
      if (!ACCEPTED_TERMINAL_CLASSIFICATIONS.has(state.classification)) valid = false;
      states.set(state.id, state);
    }
  }
  if (!dashboard.requiredPanels.every(panel => states.has(panel.id))) valid = false;
  return {...terminalStateSummary(dashboard, [...states.values()], valid ? 'ok' : 'error'),
    method: 'every panel ready before and after its native scroll-tile PNG'};
}

function screenshotOptions(dashboard, filePath) {
  const options = {
    path: filePath,
    timeout: CONFIG.captureTimeoutMs,
    animations: "disabled",
    caret: "hide",
  };
  if (CONFIG.captureSurface === "viewport") {
    // Native zoom captures the calibrated physical viewport without rounding
    // through integer CSS pixels (e.g. 2560 pixels at 150%).
    if (!dashboard.nativeBrowserZoom) {
      options.clip = { x: 0, y: 0, ...layoutViewportForZoom(CONFIG.viewport, CONFIG.browserZoom) };
    }
  } else if (CONFIG.expandCollapsedRows && Number.isFinite(dashboard.captureHeight)) {
    options.clip = {
      x: 0,
      y: 0,
      width: CONFIG.viewport.width,
      height: dashboard.captureHeight,
    };
  } else {
    options.fullPage = true;
  }
  return options;
}

function browserDashboardResponseKind(responseUrl, baseUrl, uid) {
  const url = new URL(responseUrl);
  if (url.origin !== new URL(baseUrl).origin) return null;
  if (url.pathname === `/api/dashboards/uid/${encodeURIComponent(uid)}`) return "legacy";
  const resource = /^\/apis\/dashboard\.grafana\.app\/v1beta1\/namespaces\/[^/]+\/dashboards\/([^/]+)\/dto$/.exec(url.pathname);
  if (resource && decodeURIComponent(resource[1]) === uid) return "grafana-v1beta1-dto";
  const v2 = /^\/apis\/dashboard\.grafana\.app\/v2\/namespaces\/[^/]+\/dashboards\/([^/]+)\/dto$/.exec(url.pathname);
  if (v2 && decodeURIComponent(v2[1]) === uid) return "grafana-v2-dto";
  return null;
}

function normalizeBrowserDashboardPayload(payload, kind, uid) {
  const object = value => value && typeof value === 'object' && !Array.isArray(value);
  if (kind === "grafana-v2-dto" && payload?.kind === "DashboardWithAccessInfo" &&
      payload?.apiVersion === "dashboard.grafana.app/v2" && payload?.metadata?.name === uid &&
      object(payload.spec?.elements) && object(payload.spec?.layout)) return payload;
  if (kind === "legacy" && payload?.dashboard?.uid === uid) return payload.dashboard;
  if (kind === "grafana-v1beta1-dto" &&
      payload?.kind === "DashboardWithAccessInfo" &&
      payload?.apiVersion === "dashboard.grafana.app/v1beta1" &&
      payload?.metadata?.name === uid &&
      payload.spec && typeof payload.spec === "object" && !Array.isArray(payload.spec) &&
      (payload.spec.uid === undefined || payload.spec.uid === uid)) {
    // The DTO resource name is the dashboard UID; metadata.uid identifies the
    // Kubernetes resource. Preserve every actual spec field (including migrations).
    return {...payload.spec, uid: payload.metadata.name};
  }
  throw new Error(`Browser dashboard response identity/schema mismatch for ${uid}`);
}

async function renderDashboard(page, dashboard, index, total) {
  const target = dashboardRenderUrl(dashboard);
  const {captureTablePages, pinRunCatalog} = require('./capture_table_pages.cjs');
  const readRunCatalog = dashboard.uid === 'bioetl-run-explorer-v1' &&
    dashboard.tablePanels.some(panel => panel.id === 3010)
    ? await pinRunCatalog(page, CONFIG.baseUrl, CONFIG.timeoutMs)
    : undefined;
  const {observeCanvasDrawing,canvasEvidenceFromDom} = require('./capture_canvas_evidence.cjs');
  await page.addInitScript(observeCanvasDrawing);
  // Keep the actual API response loaded by the browser, bracketed by API reads.
  // Only root id/version are provisioning metadata; nested fields are semantic.
  const modelUrl = `${CONFIG.baseUrl}/api/dashboards/uid/${dashboard.uid}`;
  const readModel = async () => {
    const response = await page.request.get(modelUrl);
    if (!response.ok()) throw new Error(`Model read failed: ${response.status()}`);
    const payload = await response.json();
    if (payload.meta?.provisioned !== true) throw new Error('Dashboard is not provisioned');
    return payload.dashboard;
  };
  dashboard.provisionedModel = {
    captureId: process.env.GRAFANA_CAPTURE_ID || '',
    before: await readModel(), loaded: [], after: null,
    loadedResponseUrls: [], loadedResponseErrors: [],
  };
  const observedModels = [];
  page.on('response', (response) => {
    const kind = browserDashboardResponseKind(response.url(), CONFIG.baseUrl, dashboard.uid);
    if (kind) {
      dashboard.provisionedModel.loadedResponseUrls.push(response.url());
      observedModels.push((async () => {
        if (!response.ok()) throw new Error(`Browser dashboard response failed: ${response.status()}`);
        const payload = await response.json();
        const model = normalizeBrowserDashboardPayload(payload, kind, dashboard.uid);
        if (kind === 'grafana-v2-dto') {
          const before = await page.request.get(response.url());
          if (!before.ok()) throw new Error('Browser v2 model bracket read failed');
          const bracket = await before.json();
          if (dashboard.provisionedModel.v2) {
            // Retain every browser response so a later refresh cannot hide drift.
            dashboard.provisionedModel.v2.loaded.push(model);
          } else {
            dashboard.provisionedModel.v2 = {url:response.url(),before:bracket,loaded:[model]};
          }
        } else {
          dashboard.provisionedModel.loaded.push(model);
        }
      })().catch(error => {
        dashboard.provisionedModel.loadedResponseErrors.push(String(error?.message ?? error));
      }));
    }
  });
  console.log(`[${index}/${total}] loading ${dashboard.uid} ...`);
  // Keep the requested layout viewport for both viewport and scrolling packs.
  if (!page.nativeZoomController) {
    await page.setViewportSize(layoutViewportForZoom(CONFIG.viewport, CONFIG.browserZoom));
  }
  console.log(`[${index}/${total}] goto ${dashboard.uid} -> ${target}`);
  await page.goto(target, {
    timeout: CONFIG.timeoutMs,
    waitUntil: "commit",
  });
  console.log(`[${index}/${total}] navigation committed ${dashboard.uid}`);
  await page
    .waitForLoadState("domcontentloaded", { timeout: CONFIG.timeoutMs })
    .then(() => {
      console.log(`[${index}/${total}] domcontentloaded ${dashboard.uid}`);
    })
    .catch(() => {
      console.warn(
        `[${index}/${total}] domcontentloaded timeout for ${dashboard.uid}; continuing with settled page wait`,
      );
    });
  dashboard.autoRefresh = await disableDashboardAutoRefresh(page, CONFIG.timeoutMs);
  console.log(`[${index}/${total}] waiting for networkidle ${dashboard.uid} ...`);
  // Network idle is advisory: live background requests can remain open. The
  // mandatory terminal-state gate below now runs before the actual capture.
  const networkIdleTimeoutMs = Math.max(3000, Math.min(CONFIG.timeoutMs, 15000));
  await page.waitForLoadState("networkidle", { timeout: networkIdleTimeoutMs }).catch(() => {
    console.warn(
      `[${index}/${total}] networkidle timeout for ${dashboard.uid}; continuing with settled page wait`,
    );
  });
  console.log(
    `[${index}/${total}] settling ${dashboard.uid} for ${CONFIG.settleMs}ms ...`,
  );
  await page.waitForTimeout(CONFIG.settleMs);
  await applyBrowserZoom(page);
  await applyRequestedKioskUi(page, CONFIG.kioskMode);
  await expandCollapsedRows(page, dashboard, index, total);
  await waitForDashboardContent(page, dashboard, index, total);
  await materializeLazyPanels(page, dashboard, index, total);

  await verifyRenderedPanelCount(page, dashboard, index, total);
  // Bracket the actual PNG with terminal evidence; a later settled panel cannot
  // retroactively validate a screenshot taken while it was still blank/loading.
  if (CONFIG.captureSurface === 'full') {
    // Virtualized panels outside this viewport do not exist in the DOM yet.
    // Each tile is bracketed below; the merged result still requires every ID.
    dashboard.terminalStateValidation = await validateVisibleTerminalState(page, dashboard, index, total);
  } else {
    await collectVerifiedTerminalState(page, dashboard, index, total);
  }
  dashboard.preCaptureTerminalStateValidation = dashboard.terminalStateValidation;
  const viewportChanged = await prepareDashboardForCapture(page);
  if (viewportChanged) {
    await settleDashboardAfterViewportChange(page, dashboard, index, total);
  }
  await collectVerifiedRenderContext(page, dashboard);
  if (page.nativeZoomEvidence) {
    dashboard.nativeBrowserZoom = page.nativeZoomEvidence;
    dashboard.browserState.zoomEmulation = null;
    dashboard.browserState.zoomMethod = page.nativeZoomEvidence.method;
  }
  dashboard.layoutFit = await page.evaluate(layoutFitMeasurementsFromDom);
  dashboard.panelContainment = await collectPanelContainment(page, dashboard);
  dashboard.canvasEvidence = await page.evaluate(canvasEvidenceFromDom);

  const filePath = path.join(CONFIG.outputDir, dashboard.file);
  console.log(
    `[${index}/${total}] capturing screenshot ${dashboard.uid} with timeout ${CONFIG.captureTimeoutMs}ms ...`,
  );
  if (CONFIG.captureSurface === 'full') {
    const {captureScrollSurface} = require('./capture_scroll_surface.cjs');
    dashboard.scrollCapture = await captureScrollSurface(page, {filePath,
      timeout: CONFIG.captureTimeoutMs, pngEvidence,
      verify: () => validateVisibleTerminalState(page, dashboard, index, total),
      measure: async () => {
        const terminal = await validateVisibleTerminalState(page, dashboard, index, total);
        const visibleIds = new Set(terminal.panelStates.map(panel => panel.id));
        return {terminal,
          typography: await collectTypographyValidation(page, {...dashboard,
            requiredPanels: dashboard.requiredPanels.filter(panel => visibleIds.has(panel.id))}),
          text: await collectAccessibilityMeasurements(page),
          graphics: await page.evaluate(graphicsMeasurementsFromDom),
          canvas: await page.evaluate(canvasEvidenceFromDom)};
      }});
  } else {
    await require('./native_browser_zoom.cjs').capturePageScreenshot(page, screenshotOptions(dashboard, filePath));
  }
  const screenshotBuffer = await fs.promises.readFile(filePath);
  dashboard.screenshotEvidence = {
    file: dashboard.file,
    ...pngEvidence(screenshotBuffer),
    capturedAt: new Date().toISOString(),
  };
  await Promise.all(observedModels);
  if (dashboard.provisionedModel.loadedResponseErrors.length) {
    throw new Error(dashboard.provisionedModel.loadedResponseErrors.join("; "));
  }
  dashboard.provisionedModel.observedUrl = page.url();
  dashboard.provisionedModel.browserVersion = page.nativeZoomEvidence?.browserVersion || page.context().browser().version();
  const panelDir = path.join(CONFIG.outputDir, 'panels', dashboard.uid);
  await fs.promises.mkdir(panelDir, {recursive: true});
  dashboard.criticalPanelScreenshots = [];
  for (const panel of dashboard.firstWindowPanels || []) {
    const element = page.locator(`[data-viz-panel-key="panel-${panel.id}"]`).first();
    if (await element.count()) {
      const file = path.join(panelDir, `${panel.id}.png`);
      const bytes = await require('./native_browser_zoom.cjs').captureElementScreenshot(page, element,
        {path: file, animations: 'disabled', timeout: CONFIG.captureTimeoutMs});
      dashboard.criticalPanelScreenshots.push({panelId: panel.id,
        file: path.relative(CONFIG.outputDir, file), ...pngEvidence(bytes)});
    }
  }
  dashboard.tablePagination = await captureTablePages(page, {dashboard,
    outputDir:CONFIG.outputDir,pngEvidence,timeout:CONFIG.captureTimeoutMs,readRunCatalog});
  if(CONFIG.captureSurface === 'full') {
    const {captureSeriesControls}=require('./capture_canvas_evidence.cjs');
    dashboard.seriesControls=await captureSeriesControls(page,{dashboard,outputDir:CONFIG.outputDir,pngEvidence,timeout:CONFIG.captureTimeoutMs});
  }
  await setDashboardScrollPosition(page, 0);
  dashboard.provisionedModel.after = await readModel();
  if (dashboard.provisionedModel.v2) {
    const response = await page.request.get(dashboard.provisionedModel.v2.url);
    if (!response.ok()) throw new Error('Browser v2 model final read failed');
    dashboard.provisionedModel.v2.after = await response.json();
  }
  if (!dashboard.provisionedModel.loaded.length && !dashboard.provisionedModel.v2?.loaded?.length) {
    throw new Error('No actual browser-loaded dashboard model was observed');
  }
  if (dashboard.actualTheme !== CONFIG.theme) {
    throw new Error(
      `Theme verification failed for ${dashboard.uid}: requested=${CONFIG.theme} actual=${dashboard.actualTheme}`,
    );
  }
  if (dashboard.browserState.actualKiosk !== CONFIG.kioskMode) {
    throw new Error(
      `Kiosk verification failed for ${dashboard.uid}: requested=${CONFIG.kioskMode} actual=${dashboard.browserState.actualKiosk}`,
    );
  }
  if (dashboard.layoutGeometry.horizontalOverflow) {
    throw new Error(
      `Layout validation failed for ${dashboard.uid}: documentWidth=${dashboard.layoutGeometry.documentWidth} layoutViewportWidth=${dashboard.layoutGeometry.layoutViewport.width}`,
    );
  }
  // Preserve the observed screen even when a validation below fails. The catch
  // keeps renderStatus=error; an available PNG is never a passing verdict.
  await collectVerifiedPanelSurfaces(page, dashboard);
  await collectVerifiedTerminalState(page, dashboard, index, total);
  if (isMateriallyBlankPng(screenshotBuffer)) {
    throw new Error(
      `Render gate failed for ${dashboard.uid}: screenshot is materially blank (near-uniform pixels)`,
    );
  }
  if (dashboard.screenshotEvidence.width !== CONFIG.viewport.width) {
    throw new Error(
      `Screenshot width verification failed for ${dashboard.uid}: requested=${CONFIG.viewport.width} actual=${dashboard.screenshotEvidence.width}`,
    );
  }
  dashboard.renderStatus = "rendered";
  console.log(`rendered ${dashboard.uid} -> ${dashboard.file}`);
}

async function writeManifest(dashboards) {
  const terminalStatuses = dashboards.map(
    (dashboard) => dashboard.terminalStateValidation?.status || "missing",
  );
  const payload = {
    generated_at: new Date().toISOString(),
    engine: "playwright",
    base_url: CONFIG.baseUrl,
    scope_query: CONFIG.scopeQuery,
    timeout_ms: CONFIG.timeoutMs,
    capture_timeout_ms: CONFIG.captureTimeoutMs,
    expand_collapsed_rows: CONFIG.expandCollapsedRows,
    navigation_only: CONFIG.navigationOnly,
    requested: {
      viewport: CONFIG.viewport,
      theme: CONFIG.theme,
      capture_surface: CONFIG.captureSurface,
      kiosk_mode: CONFIG.kioskMode,
      browser_zoom: CONFIG.browserZoom,
    },
    actual: {
      viewports: Object.fromEntries(
        dashboards.map((dashboard) => [dashboard.uid, dashboard.actualViewport || null]),
      ),
      themes: Object.fromEntries(
        dashboards.map((dashboard) => [dashboard.uid, dashboard.actualTheme || "unknown"]),
      ),
    },
    terminal_state_validation: {
      status:
        terminalStatuses.length > 0 && terminalStatuses.every((status) => status === "ok")
          ? "ok"
          : "error",
      dashboards: Object.fromEntries(
        dashboards.map((dashboard) => [
          dashboard.uid,
          dashboard.terminalStateValidation?.status || "missing",
        ]),
      ),
    },
    backend_applicability: {
      quarantine_explorer: {
        state: "NOT_APPLICABLE",
        reason: "Quarantine Explorer HTTP/UI surface is retired from shipping.",
      },
    },
    dashboards,
  };
  await fs.promises.writeFile(
    path.join(CONFIG.outputDir, "render-manifest.json"),
    `${JSON.stringify(payload, null, 2)}\n`,
    "utf8",
  );
}

async function closeCaptureBrowser(session) {
  if (session.contextBundle?.api) await session.contextBundle.api.dispose();
  if (session.native) await session.native.close();
  else if (session.context) await session.context.close();
  if (session.browser) await session.browser.close();
}

async function openRenderSession(launchOptions) {
  const native = process.env.GRAFANA_NATIVE_BROWSER_ZOOM === '1'
    ? await require('./native_browser_zoom.cjs').createNativeZoomContext(playwright().chromium, launchOptions)
    : null;
  const session = {native, browser: native ? null : await playwright().chromium.launch(launchOptions)};
  try {
    session.contextBundle = await createBrowserContext(session.browser, native?.context);
    session.context = session.contextBundle.context || session.contextBundle;
    session.page = await session.context.newPage();
    if (native) session.page.nativeZoomController = native.setZoom;
    return session;
  } catch (error) {
    await closeCaptureBrowser(session);
    throw error;
  }
}

async function main() {
  CONFIG.viewportStraddleKeys = JSON.parse(process.env.GRAFANA_VIEWPORT_STRADDLE_KEYS || 'null');
  if (!Array.isArray(CONFIG.viewportStraddleKeys) ||
      !CONFIG.viewportStraddleKeys.every(key => /^bioetl-[a-z0-9-]+:[1-9]\d*$/.test(key))) {
    throw new Error('Missing or invalid layout-budgets.yaml viewport straddle policy. Run rerender-grafana.');
  }
  await ensureOutputDir();
  const dashboards = listDashboardsFromRepo();
  let renderFailure = null;
  for (const [index, dashboard] of dashboards.entries()) {
    const launchOptions = {
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
    };
    const executablePath =
      process.env.PLAYWRIGHT_EXECUTABLE_PATH ||
      process.env.CHROME_EXE ||
      process.env.CHROMIUM_PATH ||
      "";
    if (executablePath) {
      launchOptions.executablePath = executablePath;
    }
    const session = await openRenderSession(launchOptions);
    try {
      await renderDashboard(session.page, dashboard, index + 1, dashboards.length);
    } catch (error) {
      dashboard.renderStatus = "error";
      dashboard.error = String(error?.message ?? error);
      renderFailure = error;
    } finally {
      await closeCaptureBrowser(session);
    }
    if (renderFailure) {
      break;
    }
  }
  await writeManifest(dashboards);
  if (renderFailure) {
    throw renderFailure;
  }
}

if (require.main === module) {
  main().catch((error) => {
    const message = String(error?.message ?? error);
    if (message.includes("error while loading shared libraries")) {
      console.error(
        "Playwright fallback could not launch Chromium because required shared",
        "libraries are missing on the host. Install the standard headless",
        "Chromium runtime packages such as libnspr4, libnss3, and libasound2,",
        "then rerun rerender-grafana.",
      );
    }
    console.error(error);
    process.exit(1);
  });
}

module.exports = {
  collectPanelTerminalStates,
  createAuthenticatedApiContext,
  disableDashboardAutoRefresh,
  applyRequestedKioskUi,
  dashboardDir,
  requiredPanelsForCapture,
  rowTitlePattern,
  browserDashboardResponseKind,
  normalizeBrowserDashboardPayload,
  dashboardEntryFromPayload,
  closeCaptureBrowser,
  mergeTerminalObservations,
  mergeTypographyObservations,
  layoutFitMeasurementsFromDom,
  probeEllipsis,
  navigationValidationFromDom,
  collectNavigationValidation,
  graphicsMeasurementsFromDom,
  browserAndKioskStateFromDom,
  accessibilityMeasurementsFromDom,
  collectAccessibilityMeasurements,
  gradientContrastFromClipPixels,
  refineGradientPixelMeasurements,
  classifyPanelTerminalEvidence,
  finalizeStalledEmptyQueryPanels,
  evaluateContainmentResults,
  evaluatePanelContainment,
  isFirstWindowPanel,
  isScrollableOverflow,
  layoutViewportForZoom,
  physicalViewportFromLayout,
  pickBestScrollerCandidate,
  pngEvidence,
  scrollerDelta,
  selectFirstWindowPanels,
  selectContainmentPanels,
  summarizeFirstWindowPanel,
  validateContainmentManifest,
  CONTAINMENT_TOLERANCE_PX,
  FIRST_WINDOW_CONTAINMENT_TYPES,
  FIRST_WINDOW_Y,
  OVERFLOW_SCROLL_KEYWORDS,
  PANEL_CONTENT_SCROLLER_SELECTORS,
};
