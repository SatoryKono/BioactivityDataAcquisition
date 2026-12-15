define(['@grafana/data', '@grafana/runtime'], function (data, runtime) {
  'use strict';

  const dashboardPath = /^\/d\/(?:bioetl-control-plane-v1|bioetl-overview-v2|bioetl-dq-v2|bioetl-incident-v1|bioetl-run-explorer-v1)(?:\/|$)/;
  const rootClass = 'bioetl-compact-dashboard';
  const styleId = 'bioetl-compact-dashboard-style';

  class CompactDashboardPlugin extends data.AppPlugin {
    init() {
      if (document.getElementById(styleId)) return;

      const style = document.createElement('style');
      style.id = styleId;
      style.textContent = `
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

      const applyLayout = ({ pathname }) => {
        document.documentElement.classList.toggle(rootClass, dashboardPath.test(pathname));
      };
      applyLayout(runtime.locationService.getLocation());
      runtime.locationService.getLocationObservable().subscribe(applyLayout);
    }
  }

  return { plugin: new CompactDashboardPlugin() };
});
