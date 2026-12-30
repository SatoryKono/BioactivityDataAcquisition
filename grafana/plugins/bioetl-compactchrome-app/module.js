const RGB_COLOR_PATTERN = /rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\s*\)/i;

function detectLightTheme() {
  const body = document.body;
  if (body) {
    if (body.classList.contains('theme-light')) return true;
    if (body.classList.contains('theme-dark')) return false;
    const bg = getComputedStyle(body).backgroundColor || '';
    const match = RGB_COLOR_PATTERN.exec(bg);
    if (match) {
      const alpha = match[4] === undefined ? 1 : Number(match[4]);
      if (alpha > 0.1) {
        const r = Number(match[1]) / 255;
        const g = Number(match[2]) / 255;
        const b = Number(match[3]) / 255;
        const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        return luminance > 0.5;
      }
    }
  }
  return Boolean(window.matchMedia?.('(prefers-color-scheme: light)').matches);
}

function classifyCatalogStatus(status) {
  const rawText = (status.textContent || '').trim();
  const text = rawText.toUpperCase();
  let state = 'neutral';
  if (text.startsWith('FRESH')) {
    state = 'fresh';
  } else if (text.startsWith('STALE')) {
    state = 'stale';
  } else if (text.includes('UNAVAILABLE') || text.includes('ERROR')) {
    state = 'error';
  }
  if (status.dataset.catalogState !== state) {
    status.dataset.catalogState = state;
  }
  const rawTitle = (status.getAttribute('title') || '').trim();
  const titleUsable = rawTitle && !rawTitle.includes('${');
  const detail = titleUsable ? rawTitle : rawText || rawTitle;
  if (detail && status.getAttribute('aria-label') !== detail) {
    status.setAttribute('aria-label', detail);
  }
}

function syncCatalogStatusFromTarget(target) {
  const element = target instanceof Element ? target : target?.parentElement;
  const status = element?.closest?.('.bioetl-run-catalog-status');
  if (status) classifyCatalogStatus(status);
}

function applyNavMutations(addedNodes, onNav) {
  for (const node of addedNodes) {
    if (!(node instanceof Element)) continue;
    const nav = node.closest('.bioetl-nav') || node.querySelector('.bioetl-nav');
    if (nav) onNav(nav);
  }
}

define(['@grafana/data', '@grafana/runtime'], function (data, runtime) {
  'use strict';

  const dashboardPath = /^\/d\/(?:bioetl-control-plane-v1|bioetl-overview-v2|bioetl-dq-v2|bioetl-incident-v1|bioetl-run-explorer-v1)(?:\/|$)/;
  const rootClass = 'bioetl-compact-dashboard';
  const styleId = 'bioetl-compact-dashboard-style';

  // Grafana 13 strips roles and ARIA attributes from text panels on every render.
  const navigationNames = new Map([
    ['Runs', '1. Run Explorer'],
    ['Replay', '2. Replay Readiness'],
    ['Overview', '3. Run Overview'],
    ['Quality', '4. Data Quality'],
    ['Incidents', '5. Incident Workspace'],
  ]);

  const lightThemeTokens = `
          --bioetl-nav-link-bg: #f1f5f9;
          --bioetl-nav-link-fg: #0f172a;
          --bioetl-nav-link-border: #64748b;
          --bioetl-nav-link-hover-bg: #e2e8f0;
          --bioetl-nav-link-hover-fg: #020617;
          --bioetl-nav-link-hover-border: #334155;
          --bioetl-nav-current-bg: #075985;
          --bioetl-nav-current-fg: #ffffff;
          --bioetl-nav-current-border: #0c4a6e;
          --bioetl-nav-current-bar: #38bdf8;
          --bioetl-nav-reset-border: #475569;
          --bioetl-nav-retry-bg: #f8fafc;
          --bioetl-nav-retry-fg: #0f172a;
          --bioetl-nav-retry-border: #64748b;
          --bioetl-nav-retry-hover-bg: #e0f2fe;
          --bioetl-nav-retry-hover-fg: #0c4a6e;
          --bioetl-nav-retry-hover-border: #0284c7;
          --bioetl-nav-focus-inner: #ffffff;
          --bioetl-nav-focus-outer: #0f172a;
          --bioetl-nav-status-fresh-bg: #dcfce7;
          --bioetl-nav-status-fresh-fg: #14532d;
          --bioetl-nav-status-fresh-border: #16a34a;
          --bioetl-nav-status-stale-bg: #fef3c7;
          --bioetl-nav-status-stale-fg: #78350f;
          --bioetl-nav-status-stale-border: #d97706;
          --bioetl-nav-status-error-bg: #fee2e2;
          --bioetl-nav-status-error-fg: #7f1d1d;
          --bioetl-nav-status-error-border: #dc2626;
          --bioetl-nav-status-neutral-bg: #f1f5f9;
          --bioetl-nav-status-neutral-fg: #334155;
          --bioetl-nav-status-neutral-border: #64748b;
          --bioetl-scope-border: #475569;
          --bioetl-scope-bg: rgba(15, 23, 42, 0.04);
  `;

  function syncTheme() {
    const active = document.documentElement.classList.contains(rootClass);
    if (!active) {
      delete document.documentElement.dataset.bioetlTheme;
      return;
    }
    document.documentElement.dataset.bioetlTheme = detectLightTheme() ? 'light' : 'dark';
  }

  // Grafana's native grid focuses the cell, skipping its nested links.
  function actionCell(event, panel) {
    if (event.key !== 'Enter' || event.defaultPrevented || event.repeat || event.isComposing ||
        event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return null;
    const cell = event.target;
    if (cell !== document.activeElement || cell.isContentEditable ||
        cell.closest('[aria-disabled="true"], [hidden], [inert]')) return null;
    return cell.matches(`[data-viz-panel-key="panel-${panel}"] [role="grid"] [role="gridcell"]`) ? cell : null;
  }

  function openFocusedRun(event) {
    const cell = actionCell(event, 3010);
    if (!cell) return;
    const controls = cell.querySelectorAll('a[href], button, input, select, textarea, [role="button"]');
    if (controls.length !== 1) return;
    const link = controls[0];
    if (!(link instanceof HTMLAnchorElement) || link.origin !== location.origin ||
        link.closest('[aria-disabled="true"], [hidden], [inert]') || !link.getClientRects().length ||
        !/^\/d\/(?:bioetl-overview-v2|bioetl-control-plane-v1)\//.test(link.pathname)) return;
    const ids = new URLSearchParams(link.search).getAll('var-run_id');
    if (ids.length !== 1 || !ids[0].trim() || ids[0] === '-' || ids[0].includes('$')) return;

    event.preventDefault();
    link.click();
  }

  function openAlertMenu(event) {
    const cell = actionCell(event, 22005);
    if (!cell || cell.getAttribute('aria-colindex') !== '3') return;
    const trigger = cell.querySelector('a[aria-haspopup="menu"]:not([href])');
    const name = trigger?.textContent.trim();
    if (!name || !trigger.getClientRects().length || trigger.matches('[aria-disabled="true"]')) return;

    // Keep Grafana's menu and its full history key. The panel header also links
    // to 2006 but does not identify the selected alert.
    event.preventDefault();
    trigger.click();
    requestAnimationFrame(() => focusAlertHistory(cell, name));
  }

  function focusAlertHistory(cell, name) {
    if (document.activeElement !== cell) return;
    const menu = document.querySelector('[data-testid="data-testid Data links actions tooltip wrapper"]');
    const link = menu?.querySelector('a[href*="viewPanel=2006"][href*="var-alert_history="]');
    if (!link || link.origin !== location.origin || !link.getClientRects().length) return;
    const query = new URLSearchParams(link.search);
    if (query.get('viewPanel') !== '2006' || !query.get('var-alert_history')?.startsWith(name + ';')) return;
    link.focus();
    menu.addEventListener('keydown', key => {
      if (key.key !== 'Escape') return;
      requestAnimationFrame(() => {
        if (cell.isConnected && document.activeElement === document.body) cell.focus();
      });
    });
  }

  class CompactDashboardPlugin extends data.AppPlugin {
    init() {
      if (document.getElementById(styleId)) return;

      const style = document.createElement('style');
      style.id = styleId;
      style.textContent = `
        /* Unified Top Command Rail v4 + Coherent Workspace v5 adaptive dark/light tokens */
        html.bioetl-compact-dashboard {
          --bioetl-nav-link-bg: #1e293b;
          --bioetl-nav-link-fg: #f8fafc;
          --bioetl-nav-link-border: #64748b;
          --bioetl-nav-link-hover-bg: #334155;
          --bioetl-nav-link-hover-fg: #ffffff;
          --bioetl-nav-link-hover-border: #94a3b8;
          --bioetl-nav-current-bg: #0c4a6e;
          --bioetl-nav-current-fg: #f0f9ff;
          --bioetl-nav-current-border: #38bdf8;
          --bioetl-nav-current-bar: #38bdf8;
          --bioetl-nav-reset-border: #94a3b8;
          --bioetl-nav-retry-bg: rgba(148, 163, 184, 0.14);
          --bioetl-nav-retry-fg: #e2e8f0;
          --bioetl-nav-retry-border: #64748b;
          --bioetl-nav-retry-hover-bg: rgba(56, 189, 248, 0.2);
          --bioetl-nav-retry-hover-fg: #ffffff;
          --bioetl-nav-retry-hover-border: #38bdf8;
          --bioetl-nav-focus-inner: #0f172a;
          --bioetl-nav-focus-outer: #38bdf8;
          --bioetl-nav-status-fresh-bg: rgba(34, 197, 94, 0.14);
          --bioetl-nav-status-fresh-fg: #86efac;
          --bioetl-nav-status-fresh-border: #22c55e;
          --bioetl-nav-status-stale-bg: rgba(245, 158, 11, 0.18);
          --bioetl-nav-status-stale-fg: #fde68a;
          --bioetl-nav-status-stale-border: #f59e0b;
          --bioetl-nav-status-error-bg: rgba(239, 68, 68, 0.18);
          --bioetl-nav-status-error-fg: #fecaca;
          --bioetl-nav-status-error-border: #ef4444;
          --bioetl-nav-status-neutral-bg: rgba(148, 163, 184, 0.14);
          --bioetl-nav-status-neutral-fg: #cbd5e1;
          --bioetl-nav-status-neutral-border: #64748b;
          --bioetl-scope-border: #94a3b8;
          --bioetl-scope-bg: rgba(148, 163, 184, 0.08);
        }
        @media (prefers-color-scheme: light) {
          html.bioetl-compact-dashboard:not([data-bioetl-theme="dark"]) {
${lightThemeTokens}
          }
        }
        html.bioetl-compact-dashboard[data-bioetl-theme="light"] {
${lightThemeTokens}
        }
        html.bioetl-compact-dashboard [style*="border-left:4px solid #6b7280"],
        html.bioetl-compact-dashboard .bioetl-scope-banner {
          border-left-color: var(--bioetl-scope-border) !important;
          background: var(--bioetl-scope-bg);
          border-radius: 0 4px 4px 0;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-row {
          flex: 1 1 390px;
          max-width: 520px;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-link,
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-current {
          flex: 1 1 auto !important;
          padding: 1px 6px !important;
          transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-link {
          background: var(--bioetl-nav-link-bg) !important;
          color: var(--bioetl-nav-link-fg) !important;
          border-color: var(--bioetl-nav-link-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-link:hover {
          background: var(--bioetl-nav-link-hover-bg) !important;
          color: var(--bioetl-nav-link-hover-fg) !important;
          border-color: var(--bioetl-nav-link-hover-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-link:active,
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-retry:active {
          transform: translateY(1px);
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-nav-row > :first-child {
          margin-right: 4px;
        }
        html.bioetl-compact-dashboard .bioetl-nav a.bioetl-nav-link[href*="/d/bioetl-run-explorer-v1/"] {
          border-style: dashed !important;
          border-color: var(--bioetl-nav-reset-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav a.bioetl-nav-link[href*="/d/bioetl-run-explorer-v1/"]::before {
          content: "↺ ";
          content: "↺ " / "";
          font-size: 13px;
          line-height: 1;
          opacity: 0.9;
        }
        html.bioetl-compact-dashboard .bioetl-nav span.bioetl-nav-current {
          background: var(--bioetl-nav-current-bg) !important;
          color: var(--bioetl-nav-current-fg) !important;
          border-color: var(--bioetl-nav-current-border) !important;
          box-shadow: inset 0 -3px 0 var(--bioetl-nav-current-bar) !important;
          font-weight: 700 !important;
          text-decoration: none !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav span.bioetl-nav-current::before {
          content: "● ";
          content: "● " / "";
          font-size: 9px;
          line-height: 1;
          vertical-align: middle;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-status[data-catalog-state="fresh"] {
          background: var(--bioetl-nav-status-fresh-bg) !important;
          color: var(--bioetl-nav-status-fresh-fg) !important;
          border-color: var(--bioetl-nav-status-fresh-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-status[data-catalog-state="stale"] {
          background: var(--bioetl-nav-status-stale-bg) !important;
          color: var(--bioetl-nav-status-stale-fg) !important;
          border-color: var(--bioetl-nav-status-stale-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-status[data-catalog-state="error"] {
          background: var(--bioetl-nav-status-error-bg) !important;
          color: var(--bioetl-nav-status-error-fg) !important;
          border-color: var(--bioetl-nav-status-error-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-status[data-catalog-state="neutral"] {
          background: var(--bioetl-nav-status-neutral-bg) !important;
          color: var(--bioetl-nav-status-neutral-fg) !important;
          border-color: var(--bioetl-nav-status-neutral-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-retry {
          background: var(--bioetl-nav-retry-bg) !important;
          color: var(--bioetl-nav-retry-fg) !important;
          border: 1px solid var(--bioetl-nav-retry-border) !important;
          padding: 1px 6px !important;
          transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
        }
        html.bioetl-compact-dashboard .bioetl-nav .bioetl-run-catalog-retry:hover {
          background: var(--bioetl-nav-retry-hover-bg) !important;
          color: var(--bioetl-nav-retry-hover-fg) !important;
          border-color: var(--bioetl-nav-retry-hover-border) !important;
        }
        html.bioetl-compact-dashboard .bioetl-nav a:focus-visible {
          outline: 2px solid var(--bioetl-nav-focus-outer);
          outline-offset: 2px;
          box-shadow: 0 0 0 2px var(--bioetl-nav-focus-inner);
        }
        /* Overview 9603 renders one readback row. Give its markdown table
           the height of the grid so Processing and Reason stay visible. */
        html.bioetl-compact-dashboard [data-viz-panel-key="panel-9603"]
          [role="grid"]:has(.markdown-container > table) {
          grid-template-rows: 0 minmax(0, 1fr) !important;
        }
        html.bioetl-compact-dashboard [data-viz-panel-key="panel-9603"]
          [role="gridcell"]:has(.markdown-container > table) > * {
          width: 100%;
        }
        html.bioetl-compact-dashboard [data-viz-panel-key="panel-9603"] .markdown-container table {
          width: 100%;
          table-layout: fixed;
          line-height: 17px;
          white-space: normal;
          overflow-wrap: anywhere;
        }
        html.bioetl-compact-dashboard [data-viz-panel-key="panel-9603"] .markdown-container td {
          padding-inline-end: 8px;
        }
        html.bioetl-compact-dashboard [data-viz-panel-key="panel-9603"] .markdown-container td > strong {
          margin-inline-end: 0.5em;
        }
        html.bioetl-compact-dashboard [data-viz-panel-key="panel-9603"] .markdown-container td > br {
          display: none;
        }
        /* The native period clock is part of the Grafana panel heading. */
        html.bioetl-compact-dashboard section[data-testid*="Panel header"]
          h2[title*=" · Period End · "] {
          white-space: normal;
          line-height: 15px;
          text-overflow: clip;
        }
        @media (min-width: 560px) and (max-width: 767px) and (max-height: 480px) {
          html.bioetl-compact-dashboard { --bioetl-compact-menu-width: 208px; }
          html.bioetl-compact-dashboard [data-testid="data-testid navigation mega-menu"] {
            left: auto;
            right: 0;
            width: var(--bioetl-compact-menu-width);
          }
          html.bioetl-compact-dashboard:has([data-testid="data-testid navigation mega-menu"]) main#pageContent {
            box-sizing: border-box;
            max-width: calc(100% - var(--bioetl-compact-menu-width));
            min-width: 0;
          }
          html.bioetl-compact-dashboard [data-testid="data-testid dashboard controls"] {
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 4px;
            padding: 6px 12px;
            align-items: center;
          }
          html.bioetl-compact-dashboard [data-testid="data-testid dashboard controls"] > div:first-child {
            grid-column: 1 / -1;
            float: none;
            justify-content: flex-end;
            gap: 4px;
          }
          html.bioetl-compact-dashboard [data-testid="data-testid dashboard controls"] > div:first-child > div {
            margin-bottom: 0;
            gap: 4px;
          }
          html.bioetl-compact-dashboard [data-testid="data-testid dashboard controls"]
            > [data-testid="data-testid template variable"] {
            min-width: 0;
            margin: 0;
            justify-self: start;
          }
          html.bioetl-compact-dashboard [data-testid="data-testid dashboard controls"]
            > [data-testid="data-testid template variable"]:has(label[data-testid$="Label Workflow"]) {
            grid-column: 1 / -1;
          }
          html.bioetl-compact-dashboard [data-testid="data-testid dashboard controls"]
            > [data-testid="data-testid dashboard controls button"] {
            margin: 0;
          }
        }
      `;
      document.head.appendChild(style);

      const statusObserver = new MutationObserver(records => {
        for (const record of records) syncCatalogStatusFromTarget(record.target);
      });
      const nameNavigation = nav => {
        nav.setAttribute('role', 'navigation');
        nav.setAttribute('aria-label', 'BioETL dashboards');
        for (const item of nav.querySelectorAll('.bioetl-nav-link, .bioetl-nav-current')) {
          const name = navigationNames.get(item.textContent.trim());
          if (item.matches('span.bioetl-nav-current')) {
            // WAI-ARIA 1.2: aria-label is prohibited on generic (<span>); keep
            // aria-current="page" and restore the full dashboard title via title.
            item.removeAttribute('role');
            item.removeAttribute('aria-label');
            item.setAttribute('aria-current', 'page');
            if (name) item.setAttribute('title', name);
          } else if (name) {
            item.setAttribute('aria-label', name);
          }
        }
        const status = nav.querySelector('.bioetl-run-catalog-status');
        if (status) {
          status.setAttribute('role', 'status');
          classifyCatalogStatus(status);
          statusObserver.observe(status, {
            childList: true,
            characterData: true,
            subtree: true,
            attributes: true,
            attributeFilter: ['title'],
          });
        }
        nav.querySelector('.bioetl-run-catalog-retry')?.setAttribute('aria-label', 'Retry catalog');
      };

      const bodyThemeObserver = new MutationObserver(() => syncTheme());
      const navObserver = new MutationObserver(records => {
        for (const record of records) applyNavMutations(record.addedNodes, nameNavigation);
      });
      window.matchMedia?.('(prefers-color-scheme: light)').addEventListener?.('change', syncTheme);
      const applyLayout = ({ pathname }) => {
        const active = dashboardPath.test(pathname);
        document.removeEventListener('keydown', openFocusedRun);
        document.removeEventListener('keydown', openAlertMenu);
        if (/^\/d\/bioetl-run-explorer-v1(?:\/|$)/.test(pathname)) {
          document.addEventListener('keydown', openFocusedRun);
        } else if (/^\/d\/bioetl-incident-v1(?:\/|$)/.test(pathname)) {
          document.addEventListener('keydown', openAlertMenu);
        }
        document.documentElement.classList.toggle(rootClass, active);
        syncTheme();
        bodyThemeObserver.disconnect();
        navObserver.disconnect();
        statusObserver.disconnect();
        if (active) {
          document.querySelectorAll('.bioetl-nav').forEach(nameNavigation);
          if (document.body) {
            bodyThemeObserver.observe(document.body, {
              attributes: true,
              attributeFilter: ['class', 'style'],
            });
            navObserver.observe(document.body, {
              childList: true,
              subtree: true,
            });
          }
        }
      };
      applyLayout(runtime.locationService.getLocation());
      runtime.locationService.getLocationObservable().subscribe(applyLayout);
    }
  }

  return { plugin: new CompactDashboardPlugin() };
});
