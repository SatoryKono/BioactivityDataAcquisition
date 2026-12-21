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

  function nameNavigation(nav) {
    nav.setAttribute('role', 'navigation');
    nav.setAttribute('aria-label', 'BioETL dashboards');
    for (const item of nav.querySelectorAll('.bioetl-nav-link, .bioetl-nav-current')) {
      const name = navigationNames.get(item.textContent.trim());
      if (name) item.setAttribute('aria-label', name);
      if (item.matches('span.bioetl-nav-current')) {
        item.removeAttribute('role');
        item.setAttribute('aria-current', 'page');
      }
    }
    const status = nav.querySelector('.bioetl-run-catalog-status');
    if (status) {
      status.setAttribute('role', 'status');
      const detail = (status.getAttribute('title') || status.textContent || '').trim();
      if (detail) status.setAttribute('aria-label', detail);
    }
    nav.querySelector('.bioetl-run-catalog-retry')?.setAttribute('aria-label', 'Retry catalog');
  }

  class CompactDashboardPlugin extends data.AppPlugin {
    init() {
      if (document.getElementById(styleId)) return;

      const style = document.createElement('style');
      style.id = styleId;
      style.textContent = `
        html.bioetl-compact-dashboard .bioetl-nav a:focus-visible {
          outline: 2px solid #0284c7;
          outline-offset: 2px;
          box-shadow: 0 0 0 2px #ffffff, 0 0 0 4px #0f172a;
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

      const observer = new MutationObserver(records => {
        for (const record of records) {
          for (const node of record.addedNodes) {
            if (!(node instanceof Element)) continue;
            const nav = node.closest('.bioetl-nav') || node.querySelector('.bioetl-nav');
            if (nav) nameNavigation(nav);
          }
        }
      });
      const applyLayout = ({ pathname }) => {
        const active = dashboardPath.test(pathname);
        document.documentElement.classList.toggle(rootClass, active);
        observer.disconnect();
        if (active) {
          document.querySelectorAll('.bioetl-nav').forEach(nameNavigation);
          observer.observe(document.body, { childList: true, subtree: true });
        }
      };
      applyLayout(runtime.locationService.getLocation());
      runtime.locationService.getLocationObservable().subscribe(applyLayout);
    }
  }

  return { plugin: new CompactDashboardPlugin() };
});
