# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Pure first-window containment helpers from the Playwright render script."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import rerender_grafana_screenshots as rerender


pytestmark = pytest.mark.unit

_SCRIPT = Path(
    "scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs"
).resolve()


def _node_eval(program: str) -> str:
    node_path = rerender._resolve_node_executable()
    if node_path is None:
        pytest.skip("Node.js is unavailable")
    env = os.environ.copy()
    rerender._apply_playwright_runtime_env(env)
    result = subprocess.run(
        [node_path, "-e", program, str(_SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
        cwd=Path.cwd(),
        timeout=15,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_probe_ellipsis_flags_scroll_and_ellipsis_truncation() -> None:
    output = _node_eval(
        r"""
const path = require('node:path');
const {probeEllipsis} = require(path.join(path.dirname(process.argv[1]), 'probe_ellipsis.cjs'));
global.getComputedStyle = (el) => el.style;
const ok = probeEllipsis({
  scrollWidth: 100, clientWidth: 100, scrollHeight: 20, clientHeight: 20,
  style: {textOverflow: 'clip', overflowX: 'visible'},
});
const scroll = probeEllipsis({
  scrollWidth: 140, clientWidth: 100, scrollHeight: 20, clientHeight: 20,
  style: {textOverflow: 'clip', overflowX: 'visible'},
});
const ellipsis = probeEllipsis({
  scrollWidth: 140, clientWidth: 100, scrollHeight: 20, clientHeight: 20,
  style: {textOverflow: 'ellipsis', overflowX: 'hidden'},
});
const missing = probeEllipsis(null);
console.log(JSON.stringify({ok, scroll, ellipsis, missing}));
"""
    )
    result = json.loads(output)
    assert result["ok"]["truncated"] is False
    assert result["scroll"]["truncated"] is True
    assert result["scroll"]["reason"] == "scrollWidth"
    assert result["ellipsis"]["truncated"] is True
    assert result["ellipsis"]["reason"] == "text-overflow-ellipsis"
    assert result["missing"]["truncated"] is True


def test_navigation_matches_canonical_links_and_retains_focus_and_geometry_guards() -> (
    None
):
    output = _node_eval(r"""
const fs = require('fs');
const {navigationValidationFromDom: validate, dashboardEntryFromPayload, probeEllipsis} = require(process.argv[1]);
globalThis.__bioetlProbeEllipsis = probeEllipsis;
const source = JSON.parse(fs.readFileSync('grafana/dashboards/bioetl-overview-v2.json', 'utf8'));
const entry = dashboardEntryFromPayload(source);
const html = entry.navigationHtml;
if (!entry.navigationExpected || html !== source.panels.find(panel => panel.id === 1000).options.content)
  throw new Error('Canonical navigation HTML was lost in dashboard projection');
const rect = {left:0,right:1000,top:0,bottom:100,height:100};
let focusVisible = true;
let panelRect = rect;
function link(text, title, current = false) {
  return {textContent:text,scrollWidth:100,clientWidth:100,scrollHeight:20,clientHeight:20,
    getAttribute:key => key === 'title' ? title : null,
    hasAttribute:key => key === 'href' && !current,
    matches:selector => current ? selector === 'span.bioetl-nav-current' : selector === 'a.bioetl-nav-link[href]',
    getBoundingClientRect:() => rect,closest:() => nav,
    focus() {document.activeElement = this;}};
}
const canonical = [...html.matchAll(/<(?:a|span)\b([^>]*)>([^<]*)<\/(?:a|span)>/g)]
  .filter(match => match[1].includes('bioetl-nav-link') || match[1].includes('bioetl-nav-current'))
  .map(match => link(match[2], match[1].match(/title="([^"]*)"/)[1], match[1].includes('bioetl-nav-current')));
let actual = canonical;
const badge = {textContent:'STALE · 2026-12-15 10:12 UTC', checkVisibility:() => true,
  getBoundingClientRect:() => ({left:600,right:850,top:40,bottom:60})};
const retry = {textContent:'Retry', tabIndex:0, checkVisibility:() => true,
  getBoundingClientRect:() => ({left:860,right:910,top:40,bottom:60})};
const nav = {querySelectorAll:() => actual, getBoundingClientRect:() => rect,
  querySelector:selector => selector.includes('catalog-retry') ? retry :
    selector.includes('catalog-status') ? badge : actual[0]};
const panel = {querySelector:selector => selector === '.bioetl-nav' ? nav : null,
  getBoundingClientRect:() => panelRect};
global.document = {querySelector:selector => {
    const key = String(selector || '');
    // Overview subtitle panel 1001 is absent in this geometry fixture.
    if (key.includes('1001') || key.includes('bioetl-nav-subtitle')) return null;
    return panel;
  },activeElement:null,
  createRange:() => ({selectNodeContents(node) {this.node=node;},
    getClientRects() {return [this.node.getBoundingClientRect()];}}),
  createElement:() => ({set innerHTML(value) {this.html = value;},
    querySelector() {return this.html ? {querySelectorAll:() => canonical} : null;}})};
global.getComputedStyle = node => ({overflowX:'visible',overflowY:node.overflowY || 'visible',
  outlineStyle:'solid',outlineWidth:'2px',
  outlineColor:focusVisible ? 'rgb(255,255,255)' : 'rgba(255,255,255,0)',boxShadow:'none'});
const check = (extra = {}) => validate({expectedNavigationHtml:html, ...extra});
const good = check();
retry.parentElement = {overflowY:'hidden',clientTop:0,clientHeight:50,
  getBoundingClientRect:() => rect};
const clipped = check();
delete retry.parentElement;
actual = canonical.map(item => item.matches('span.bioetl-nav-current')
  ? link(item.textContent, null, true) : item);
const sanitizedCurrent = check();
actual = canonical;
const explicitCount = check({expectedLinkCount:entry.navigationLinkCount});
const wrongCount = check({expectedLinkCount:entry.navigationLinkCount + 1});
actual = canonical.slice(0,-1);
const missing = check();
actual = [...canonical, link('Extra dashboard','Extra')];
const extra = check();
actual = [link('Foreign dashboard',canonical[0].getAttribute('title')), ...canonical.slice(1)];
const foreign = check();
actual = [link(canonical[0].textContent,'Wrong tooltip'), ...canonical.slice(1)];
const wrongTitle = check();
actual = canonical;
focusVisible = false;
const invisibleFocus = check();
focusVisible = true;
panelRect = {...rect,right:900};
const overflow = check();
panelRect = rect;
const absentContract = validate({});
console.log(JSON.stringify({good,clipped,sanitizedCurrent,explicitCount,wrongCount,missing,extra,foreign,wrongTitle,invisibleFocus,overflow,absentContract}));
""")
    result = json.loads(output)
    assert result["good"]["status"] == "ok"
    assert result["good"]["catalogVisible"] is True
    assert result["clipped"]["busFits"] is True
    assert result["clipped"]["catalogVisible"] is False
    assert result["clipped"]["status"] == "error"
    assert result["sanitizedCurrent"]["status"] == "ok"
    assert result["explicitCount"]["status"] == "ok"
    assert result["wrongCount"]["status"] == "error"
    assert result["good"]["linkCount"] == result["good"]["expectedLinkCount"] == 5
    assert result["good"]["linkNames"] == result["good"]["expectedLinkNames"]
    for case in ("missing", "extra", "foreign", "wrongTitle", "absentContract"):
        assert result[case]["status"] == "error", case
        assert result[case]["canonicalLinksMatch"] is False, case
    assert result["invisibleFocus"]["status"] == "error"
    assert result["invisibleFocus"]["focusIndicatorVisible"] is False
    assert result["overflow"]["status"] == "error"
    assert result["overflow"]["linksInsidePanel"] is False


def test_navigation_projection_preserves_raw_source_options_and_absence() -> None:
    output = _node_eval(r"""
const fs = require('fs');
const {dashboardEntryFromPayload: project} = require(process.argv[1]);
const source = JSON.parse(fs.readFileSync('grafana/dashboards/bioetl-overview-v2.json','utf8'));
const overview = project(source);
const nested = project({uid:'nested', panels:[{id:1,type:'row',panels:source.panels.filter(p=>p.id===1000)}]});
const absent = project({uid:'without-navigation',panels:source.panels.filter(p=>p.id!==1000)});
let duplicateRejected = false;
try {project({uid:'duplicate',panels:[source.panels.find(p=>p.id===1000),source.panels.find(p=>p.id===1000)]});}
catch {duplicateRejected = true;}
console.log(JSON.stringify({overviewExpected:overview.navigationExpected,
  sourceOptionsPreserved:overview.navigationHtml===source.panels.find(p=>p.id===1000).options.content,
  sourceLinks:(overview.navigationHtml.match(/<a\b/g)||[]).length,
  destinationLinks:(overview.navigationHtml.match(/class="bioetl-nav-link"/g)||[]).length,
  retryLinks:(overview.navigationHtml.match(/class="bioetl-run-catalog-retry"/g)||[]).length,
  nestedOptionsPreserved:nested.navigationHtml===overview.navigationHtml,
  absentExpected:absent.navigationExpected, absentHtml:absent.navigationHtml,duplicateRejected}));
""")
    assert json.loads(output) == {
        "overviewExpected": True,
        "sourceOptionsPreserved": True,
        "sourceLinks": 5,
        "destinationLinks": 4,
        "retryLinks": 1,
        "nestedOptionsPreserved": True,
        "absentExpected": False,
        "absentHtml": "",
        "duplicateRejected": True,
    }


def test_navigation_absence_is_applicable_only_when_canonical_model_omits_it() -> None:
    output = _node_eval(r"""
const {collectNavigationValidation: collect} = require(process.argv[1]);
(async () => {
  let unexpected = 0;
  const page = {locator:() => ({count:async () => unexpected}),
    keyboard:{press:async () => {throw new Error('must not focus absent navigation');}}};
  const absent = await collect(page, {navigationExpected:false});
  unexpected = 1;
  const extra = await collect(page, {navigationExpected:false});
  let expectedFailed = false;
  try {await collect(page,{navigationExpected:true,navigationHtml:'<div class="bioetl-nav"></div>'});}
  catch {expectedFailed = true;}
  console.log(JSON.stringify({absent,extra,expectedFailed}));
})();
""")
    result = json.loads(output)
    assert result["absent"] == {
        "status": "not_applicable",
        "reason": "canonical_dashboard_has_no_navigation_panel",
    }
    assert result["extra"]["status"] == "error"
    assert result["expectedFailed"] is True


def test_navigation_capture_scopes_containment_without_weakening_full_capture() -> None:
    output = _node_eval("""
const {selectContainmentPanels} = require(process.argv[1]);
const panels = [
  {id:1000,type:'text',gridPos:{y:0,h:3,w:24,x:0}},
  {id:42,type:'table',gridPos:{y:3,h:11,w:24,x:0}},
  {id:43,type:'table',gridPos:{y:20,h:5,w:24,x:0}},
];
console.log(JSON.stringify({
  navigation:selectContainmentPanels(panels,true).map(p=>p.id),
  full:selectContainmentPanels(panels,false).map(p=>p.id),
}));
""")
    assert json.loads(output) == {"navigation": [1000], "full": [1000, 42]}


def test_browser_cleanup_preserves_ownership_and_disposal_order() -> None:
    output = _node_eval("""
const {closeCaptureBrowser} = require(process.argv[1]);
(async () => {
  const calls = [];
  const resource = (label) => ({close: async () => calls.push(label)});
  const contextBundle = {api: {dispose: async () => calls.push('api')}};
  await closeCaptureBrowser({contextBundle, context: resource('context'),
    browser: resource('browser')});
  await closeCaptureBrowser({contextBundle, context: resource('owned-context'),
    native: resource('native')});
  await closeCaptureBrowser({browser: resource('partial-browser')});
  await closeCaptureBrowser({});
  console.log(JSON.stringify(calls));
})().catch(error => {console.error(error); process.exitCode = 1;});
""")
    assert json.loads(output) == [
        "api",
        "context",
        "browser",
        "api",
        "native",
        "partial-browser",
    ]


def test_scroll_typography_requires_every_panel_and_retains_failed_frames() -> None:
    output = _node_eval("""
const {mergeTypographyObservations: merge} = require(process.argv[1]);
const required = [{id:1},{id:2}];
const first = {panels:[{id:1}],violations:[]};
const second = {panels:[{id:2}],violations:[]};
const failed = {panels:[{id:1}],violations:[{id:1,reason:'font below floor'}]};
console.log(JSON.stringify([merge(required,[first,second]),merge(required,[first]),
  merge(required,[failed,first,second]),merge(required,[])]));
""")
    complete, missing, failed, empty = json.loads(output)
    assert complete["status"] == "ok"
    assert complete["checkedPanelCount"] == 2
    assert missing["status"] == empty["status"] == failed["status"] == "error"
    assert failed["violations"] == [{"id": 1, "reason": "font below floor"}]
    assert missing["violations"][0]["id"] == 2


def test_scroll_readiness_cannot_hide_missing_or_loading_evidence() -> None:
    output = _node_eval("""
const {mergeTerminalObservations: merge} = require(process.argv[1]);
const dashboard = {requiredPanels:[{id:1},{id:2}],requiredTerminalPanelIds:[1,2]};
const ready = id => ({status:'ok',panelStates:[{id,classification:'healthy'}]});
const loading = {status:'error',panelStates:[{id:1,classification:'loading'}]};
console.log(JSON.stringify([merge(dashboard,[ready(1),ready(2)]),
  merge(dashboard,[ready(1)]),merge(dashboard,[ready(1),undefined,ready(2)]),
  merge(dashboard,[loading,ready(1),ready(2)])]));
""")
    complete, missing, absent_after, transient_failure = json.loads(output)
    assert complete["status"] == "ok"
    assert complete["checkedPanelCount"] == 2
    assert (
        missing["status"]
        == absent_after["status"]
        == transient_failure["status"]
        == "error"
    )


def test_native_screenshot_clips_physical_pixels_without_rescaling() -> None:
    output = _node_eval("""
const path = require('node:path');
const {capturePageScreenshot} = require(path.join(path.dirname(process.argv[1]), 'native_browser_zoom.cjs'));
const calls = [];
const page = {nativeZoomEvidence:{actualFactor:2},
  evaluate:async()=>({x:0,y:0,width:683,height:384}),
  context:()=>({newCDPSession:async()=>({send:async(method,params)=>{
    calls.push({method,params});return {data:Buffer.from('test').toString('base64')};
  },detach:async()=>{}})})};
(async()=>{
  await capturePageScreenshot(page,{});
  await capturePageScreenshot(page,{clip:{x:10,y:20,width:100,height:50}});
  page.nativeZoomEvidence={actualFactor:1.25,physicalContentViewport:{width:1366,height:768}};
  page.evaluate=async()=>({x:4,y:216.8,width:1093,height:614});
  await capturePageScreenshot(page,{});
  await capturePageScreenshot(page,{clip:{x:8,y:20,width:100,height:40}});
  console.log(JSON.stringify(calls));
})();
""")
    viewport, panel, fractional, scrolled_panel = json.loads(output)
    assert viewport["params"]["captureBeyondViewport"] is False
    assert viewport["params"]["clip"] == {
        "x": 0,
        "y": 0,
        "width": 1366,
        "height": 768,
        "scale": 1,
    }
    assert fractional["params"]["clip"] == {
        **viewport["params"]["clip"],
        "x": 5,
        "y": 271,
    }
    assert scrolled_panel["params"]["clip"] == {
        "x": 15,
        "y": 296,
        "width": 125,
        "height": 50,
        "scale": 1,
    }
    assert panel["params"]["clip"] == {
        "x": 20,
        "y": 40,
        "width": 200,
        "height": 100,
        "scale": 1,
    }


def test_text_contrast_composites_alpha_and_preserves_unmeasured_gradients() -> None:
    output = _node_eval(
        """
const {accessibilityMeasurementsFromDom} = require(process.argv[1]);
const base = {opacity:'1',filter:'none',mixBlendMode:'normal',backgroundImage:'none',
  backgroundColor:'rgb(255, 255, 255)',color:'rgb(0, 0, 0)',fontSize:'16px',fontWeight:'400',
  visibility:'visible',display:'block',textOverflow:'clip',overflowX:'visible',overflowY:'visible'};
const make = (style) => ({childNodes:[{nodeType:3,textContent:'Example'}],
  getBoundingClientRect:()=>({x:0,y:0,width:100,height:24}),style:{...base,...style},parentElement:null});
const black=make({});
const same=make({color:'rgb(255, 255, 255)'});
const alpha=make({color:'rgba(0, 0, 0, 0.5)'});
const gradient=make({backgroundImage:'linear-gradient(white, black)'});
global.document={querySelectorAll:()=>[{dataset:{vizPanelKey:'panel-1'},querySelectorAll:()=>[black,same,alpha,gradient]}]};
global.getComputedStyle=(el)=>el.style;
global.window={devicePixelRatio:1}; global.innerWidth=1366; global.innerHeight=768;
global.location={href:'http://localhost/test'};
console.log(JSON.stringify(accessibilityMeasurementsFromDom().pairs));
"""
    )
    pairs = json.loads(output)
    assert pairs[0]["ratio"] == pytest.approx(21)
    assert pairs[0]["status"] == "PASS"
    assert pairs[1]["ratio"] == pytest.approx(1)
    assert pairs[1]["status"] == "FAIL"
    assert pairs[2]["ratio"] == pytest.approx(3.976653024912438)
    assert pairs[2]["status"] == "FAIL"
    assert pairs[3]["ratio"] is None
    assert pairs[3]["status"] == "NOT_VERIFIABLE"


def test_select_first_window_panels_skips_rows_and_below_fold() -> None:
    output = _node_eval(
        """
const {
  selectFirstWindowPanels,
  isFirstWindowPanel,
  FIRST_WINDOW_Y,
} = require(process.argv[1]);
const panels = [
  { id: 1, type: "text", gridPos: { x: 0, y: 0, w: 24, h: 4 } },
  { id: 2, type: "row", gridPos: { x: 0, y: 8, w: 24, h: 1 } },
  { id: 3, type: "table", gridPos: { x: 0, y: 10, w: 24, h: 6 } },
  { id: 4, type: "table", gridPos: { x: 0, y: 16, w: 24, h: 5 } },
];
const selected = selectFirstWindowPanels(panels);
if (FIRST_WINDOW_Y !== 16) throw new Error(String(FIRST_WINDOW_Y));
if (selected.map((p) => p.id).join(",") !== "1,3") {
  throw new Error(JSON.stringify(selected.map((p) => p.id)));
}
if (isFirstWindowPanel(panels[1]) || isFirstWindowPanel(panels[3])) {
  throw new Error("row or below-fold selected");
}
console.log("ok");
"""
    )
    assert output == "ok"


def test_pick_best_scroller_prefers_overflow_auto_child() -> None:
    """#9250: panel-content 110/110 must not hide a nested overflow:auto 191/94."""
    output = _node_eval(
        """
const {
  pickBestScrollerCandidate,
  evaluatePanelContainment,
  isScrollableOverflow,
} = require(process.argv[1]);
const panelContent = {
  selector: "panel-content",
  clientHeight: 110,
  scrollHeight: 110,
  clientWidth: 1032,
  scrollWidth: 1032,
};
const innerAuto = {
  selector: "overflow:auto/auto",
  clientHeight: 94,
  scrollHeight: 191,
  clientWidth: 1016,
  scrollWidth: 1016,
};
const picked = pickBestScrollerCandidate([panelContent, innerAuto]);
if (picked.selector !== "overflow:auto/auto") {
  throw new Error(JSON.stringify(picked));
}
if (!isScrollableOverflow("auto") || isScrollableOverflow("hidden")) {
  throw new Error("overflow keyword map");
}
const measured = evaluatePanelContainment({
  uid: "bioetl-run-explorer-v1",
  id: 1,
  title: "Understand Run Scope",
  type: "text",
  gridPos: { x: 0, y: 4, w: 24, h: 4 },
  ...innerAuto,
});
if (measured.status !== "error" || !measured.reasons.includes("vertical-overflow")) {
  throw new Error(JSON.stringify(measured));
}
console.log("ok");
"""
    )
    assert output == "ok"


def test_evaluate_panel_containment_fails_closed_on_overflow() -> None:
    output = _node_eval(
        """
const { evaluatePanelContainment, evaluateContainmentResults } = require(process.argv[1]);
const base = {
  uid: "bioetl-incident-v1",
  id: 2010,
  title: "Inspect Ranked Suspects",
  type: "table",
  gridPos: { x: 0, y: 11, w: 24, h: 7 },
  clientHeight: 180,
  scrollHeight: 180,
  clientWidth: 1200,
  scrollWidth: 1200,
};
const ok = evaluatePanelContainment(base);
if (ok.status !== "ok") throw new Error(JSON.stringify(ok));
const vertical = evaluatePanelContainment({ ...base, scrollHeight: 220 });
if (vertical.status !== "error" || !vertical.reasons.includes("vertical-overflow")) {
  throw new Error(JSON.stringify(vertical));
}
const exception = evaluatePanelContainment(
  { ...base, scrollHeight: 220 },
  { firstWindowOverflowAllowlist: ["bioetl-incident-v1:2010"] },
);
if (!exception.reasons.includes("forbidden-first-window-overflow-exception")) {
  throw new Error(JSON.stringify(exception));
}
const missing = evaluatePanelContainment({ ...base, missing: true });
if (missing.status !== "error" || !missing.reasons.includes("missing-panel")) {
  throw new Error(JSON.stringify(missing));
}
const batch = evaluateContainmentResults([base, { ...base, scrollWidth: 1400 }]);
if (batch.status !== "error" || batch.overflowCount !== 1) {
  throw new Error(JSON.stringify(batch));
}
console.log("ok");
"""
    )
    assert output == "ok"


def test_containment_manifest_schema_rejects_incomplete_panels() -> None:
    output = _node_eval(
        """
const { validateContainmentManifest } = require(process.argv[1]);
const valid = {
  status: "ok",
  firstWindowY: 16,
  tolerancePx: 2,
  overflowCount: 0,
  panels: [{
    uid: "bioetl-runtime",
    id: 9101,
    title: "Review Runtime Blockers",
    type: "table",
    gridPos: { x: 0, y: 10, w: 12, h: 5 },
    clientHeight: 140,
    scrollHeight: 140,
    clientWidth: 600,
    scrollWidth: 600,
    verticalOverflow: false,
    horizontalOverflow: false,
    status: "ok",
  }],
};
const ok = validateContainmentManifest(valid);
if (ok.status !== "ok") throw new Error(JSON.stringify(ok));
const missing = validateContainmentManifest({
  ...valid,
  panels: [{ id: 1, status: "ok" }],
});
if (missing.status !== "error") throw new Error("incomplete panel accepted");
const widened = validateContainmentManifest({ ...valid, tolerancePx: 8 });
if (widened.status !== "error" || !widened.reasons.includes("invalid-tolerance")) {
  throw new Error(JSON.stringify(widened));
}
console.log(JSON.stringify({ ok: ok.status, missing: missing.reasons.length > 0 }));
"""
    )
    payload = json.loads(output)
    assert payload == {"ok": "ok", "missing": True}


def test_python_preflight_fails_closed_on_recorded_overflow() -> None:
    from scripts.ops.observability.grafana import (
        check_grafana_dashboard_audit_preflight as preflight,
    )

    error = preflight._validate_dashboard_panel_containment(
        "bioetl-incident-v1",
        {
            "panelContainment": {
                "status": "error",
                "panels": [
                    {
                        "uid": "bioetl-incident-v1",
                        "id": 2010,
                        "title": "Inspect Ranked Suspects",
                        "type": "table",
                        "gridPos": {"x": 0, "y": 11, "w": 24, "h": 7},
                        "clientHeight": 180,
                        "scrollHeight": 400,
                        "clientWidth": 1200,
                        "scrollWidth": 1200,
                        "verticalOverflow": True,
                        "horizontalOverflow": False,
                        "status": "error",
                    }
                ],
            }
        },
    )
    assert error is not None
    assert "2010" in error
    assert preflight._validate_dashboard_panel_containment("bioetl-runtime", {}) is None


def test_actual_fold_cannot_pass_with_internal_fit_only() -> None:
    output = _node_eval("""
const {evaluatePanelContainment} = require(process.argv[1]);
const panel={uid:'test',id:1,type:'table',gridPos:{y:11},clientHeight:200,scrollHeight:200,
 clientWidth:600,scrollWidth:600,bbox:{x:0,y:602,width:600,height:266},fold:768,enforceFold:true};
console.log(JSON.stringify(evaluatePanelContainment(panel)));
""")
    result = json.loads(output)
    assert result["status"] == "error"
    assert "outside-first-viewport" in result["reasons"]


def test_viewport_straddle_allows_only_the_bottom_fold_of_the_exact_panel() -> None:
    output = _node_eval("""
const {evaluatePanelContainment}=require(process.argv[1]);
const panel={uid:'bioetl-run-explorer-v1',id:3010,type:'table',gridPos:{y:3},
  clientHeight:200,scrollHeight:200,clientWidth:600,scrollWidth:600,
  bbox:{x:0,y:150,width:600,height:1000},fold:768,enforceFold:true};
const policy={viewportStraddleKeys:['bioetl-run-explorer-v1:3010']};
const cases=[
  panel,
  {...panel,uid:'bioetl-incident-v1'},
  {...panel,id:1},
  {...panel,bbox:{...panel.bbox,y:-8}},
  {...panel,bbox:{...panel.bbox,y:800}},
  {...panel,scrollHeight:225,scrollWidth:700},
  {...panel,missing:true},
];
console.log(JSON.stringify(cases.map(item=>evaluatePanelContainment(item,policy).reasons)));
""")
    assert json.loads(output) == [
        [],
        ["outside-first-viewport"],
        ["outside-first-viewport"],
        ["outside-first-viewport"],
        ["outside-first-viewport"],
        ["vertical-overflow", "horizontal-overflow"],
        ["missing-panel"],
    ]


def test_graphic_contrast_does_not_promote_canvas_or_translucency() -> None:
    output = _node_eval("""
const {graphicsMeasurementsFromDom} = require(process.argv[1]);
const base={opacity:'1',fillOpacity:'1',strokeOpacity:'1',filter:'none',backgroundImage:'none',
 backgroundColor:'rgb(255, 255, 255)',fill:'rgb(0, 0, 0)',stroke:'none',display:'block',visibility:'visible'};
const control={getAttribute:()=> 'Inspect',textContent:'Inspect',matches:()=>false};
const make=(tag,style={})=>({tagName:tag,style:{...base,...style},parentElement:{style:base,parentElement:null},
 getBoundingClientRect:()=>({x:0,y:0,width:20,height:20}),closest:()=>control});
const shapes=[make('path'),make('path',{fill:'rgb(220, 220, 220)'}),make('canvas'),make('path',{opacity:'0.5'})];
global.document={querySelectorAll:()=>[{dataset:{vizPanelKey:'panel-1'},querySelectorAll:()=>shapes}]};
global.getComputedStyle=(el)=>el.style;
console.log(JSON.stringify(graphicsMeasurementsFromDom()));
""")
    result = json.loads(output)
    assert result["pairs"][0]["ratio"] == pytest.approx(21)
    assert result["pairs"][0]["status"] == "PASS"
    assert result["pairs"][1]["status"] == "FAIL"
    assert result["pairs"][2]["status"] == "NOT_VERIFIABLE"
    assert result["canvases"][0]["status"] == "NOT_VERIFIABLE"


def test_native_gradient_uses_worst_case_bound_and_svg_composites_alpha() -> None:
    output = _node_eval("""
const {accessibilityMeasurementsFromDom,graphicsMeasurementsFromDom}=require(process.argv[1]);
const base={opacity:'1',filter:'none',mixBlendMode:'normal',backgroundImage:'none',backgroundColor:'rgb(0, 0, 0)',
 color:'rgb(247, 247, 247)',fontSize:'24px',fontWeight:'400',display:'block',visibility:'visible',fillOpacity:'1',strokeOpacity:'1'};
const el={childNodes:[{nodeType:3,textContent:'UNKNOWN'}],parentElement:null,tagName:'SPAN',
 getBoundingClientRect:()=>({x:0,y:0,width:120,height:30}),style:{...base,backgroundImage:'linear-gradient(120deg, rgb(90, 90, 90), rgb(115, 115, 115))'}};
global.getComputedStyle=e=>e.style;global.window={devicePixelRatio:1};global.innerWidth=1366;global.innerHeight=768;global.location={href:'http://test/'};
global.document={querySelectorAll:()=>[{dataset:{vizPanelKey:'panel-1'},querySelectorAll:()=>[el]}]};
const text=accessibilityMeasurementsFromDom().pairs[0];
const shape={tagName:'path',getBoundingClientRect:el.getBoundingClientRect,parentElement:{style:base,parentElement:null},
 closest:()=>null,style:{...base,stroke:'none',fill:'rgba(255, 255, 255, 0.5)'}};
global.document={querySelectorAll:()=>[{dataset:{vizPanelKey:'panel-1'},querySelectorAll:()=>[shape]}]};
console.log(JSON.stringify({text,graphic:graphicsMeasurementsFromDom().pairs[0]}));
""")
    result = json.loads(output)
    assert result["text"]["background"] == [115, 115, 115]
    assert result["text"]["status"] == "PASS"
    assert result["graphic"]["effectiveForeground"] == [127.5, 127.5, 127.5]
    assert result["graphic"]["ratio"] == pytest.approx(5.280822809644651)


def test_offscreen_text_is_not_measured_as_unverified_gradient() -> None:
    output = _node_eval("""
const {accessibilityMeasurementsFromDom}=require(process.argv[1]);
const base={opacity:'1',filter:'none',mixBlendMode:'normal',backgroundImage:'linear-gradient(120deg, rgb(226, 7, 4), rgb(190, 3, 50))',
 backgroundColor:'rgba(0, 0, 0, 0)',color:'rgb(247, 248, 250)',fontSize:'16px',fontWeight:'400',display:'block',visibility:'visible'};
const visible={childNodes:[{nodeType:3,textContent:'CRIT'}],parentElement:null,tagName:'SPAN',
 getBoundingClientRect:()=>({x:10,y:10,width:40,height:20,bottom:30,right:50,top:10,left:10}),style:base};
const hidden={...visible,getBoundingClientRect:()=>({x:10,y:-40,width:40,height:20,bottom:-20,right:50,top:-40,left:10})};
global.getComputedStyle=e=>e.style;global.window={devicePixelRatio:1};global.innerWidth=1366;global.innerHeight=768;global.location={href:'http://test/'};
global.document={querySelectorAll:()=>[{dataset:{vizPanelKey:'panel-9401'},querySelectorAll:()=>[visible,hidden]}]};
console.log(JSON.stringify(accessibilityMeasurementsFromDom().pairs.map(p=>p.text)));
""")
    assert json.loads(output) == ["CRIT"]


def test_nonmonotonic_gradient_pixels_keep_published_thresholds() -> None:
    output = _node_eval("""
const {gradientContrastFromClipPixels}=require(process.argv[1]);
const width=8,height=6;
const fill=(rgb, textRgb, textAt)=>{
  const pixels=new Uint8ClampedArray(width*height*4);
  for(let y=0;y<height;y++) for(let x=0;x<width;x++){
    const i=(y*width+x)*4; pixels.set([...(textAt(x,y)?textRgb:rgb),255], i);
  }
  return pixels;
};
const pass=gradientContrastFromClipPixels(fill([226,7,4],[247,247,247],(x,y)=>x<2&&y<2),width,height,'rgb(247, 247, 247)',3);
const fail=gradientContrastFromClipPixels(fill([220,220,220],[200,200,200],(x,y)=>x<2&&y<2),width,height,'rgb(200, 200, 200)',4.5);
const empty=gradientContrastFromClipPixels(new Uint8ClampedArray(width*height*4),width,height,'rgb(247, 247, 247)',3);
console.log(JSON.stringify({pass,fail,empty}));
""")
    result = json.loads(output)
    assert result["pass"]["status"] == "PASS"
    assert result["pass"]["ratio"] >= 3
    assert result["fail"]["status"] == "FAIL"
    assert result["fail"]["ratio"] < 4.5
    assert result["empty"]["status"] == "NOT_VERIFIABLE"
    assert result["empty"]["ratio"] is None


def test_canvas_contrast_uses_observed_paint_and_records_raster_alpha() -> None:
    """Antialiasing is evidence, while missing/composited paint cannot pass."""
    output = _node_eval(
        r"""
const {canvasEvidenceFromDom}=require(require('node:path').join(require('node:path').dirname(process.argv[1]),'capture_canvas_evidence.cjs'));
const pixels=new Uint8ClampedArray(20*20*4);
const index=(5*20+5)*4;pixels.set([0,0,0,96],index);
const calls=[{method:'fillText',text:'X',foreground:'#000000',font:'12px sans-serif',alpha:1,composition:'source-over',bounds:{x:4,y:4,width:4,height:4}}];
const canvas={width:20,height:20,parentElement:null,getBoundingClientRect:()=>({x:0,y:0,width:20,height:20}),
 closest:()=>({dataset:{vizPanelKey:'panel-1'}}),getContext:()=>({getImageData:()=>({data:pixels})}),toDataURL:()=>''};
global.document={querySelectorAll:()=>[canvas]};
global.window={__bioetlCanvasEvidence:new Map([[canvas,new Map(calls.map((x,i)=>[i,x]))]])};
global.getComputedStyle=()=>({backgroundColor:'rgb(255, 255, 255)',backgroundImage:'none',opacity:'1',filter:'none'});
const pair=canvasEvidenceFromDom()[0].measurements.pairs.text[0];
if(pair.ratio!==21||pair.status!=='PASS'||pair.pixelWitness.foreground.rasterAlpha!==96/255)throw Error(JSON.stringify(pair));
pixels.fill(0);
const absent=canvasEvidenceFromDom()[0].measurements.pairs.text[0];
if(absent.ratio!==null||absent.status!=='NOT_VERIFIABLE')throw Error('Absent pixels passed');
calls[0].alpha=.5;
const unsupported=canvasEvidenceFromDom()[0].measurements.pairs.text[0];
if(unsupported.ratio!==null||unsupported.status!=='NOT_VERIFIABLE')throw Error('Unsupported paint passed');
calls[0].alpha=1;
pixels.set([0,0,0,96],index);
calls[0].rotated=true;
const rotated=canvasEvidenceFromDom()[0].measurements.pairs.text[0];
if(rotated.ratio!==21||rotated.status!=='PASS'||!rotated.pixelWitness)throw Error(JSON.stringify(rotated));
pixels.fill(0);
const rotatedAbsent=canvasEvidenceFromDom()[0].measurements.pairs.text[0];
if(rotatedAbsent.ratio!==null||rotatedAbsent.status!=='NOT_VERIFIABLE')throw Error('Absent rotated pixels passed');
process.stdout.write('ok');
"""
    )
    assert output == "ok"


def test_variable_row_title_matches_resolved_copy_without_widening_static_text():
    result = json.loads(
        _node_eval(r"""
const {rowTitlePattern} = require(process.argv[1]);
const pattern = rowTitlePattern('Inspect Workflow [24h] · ${freshness} · threshold 24h');
let rejected = false;
try { rowTitlePattern('${freshness}'); } catch { rejected = true; }
console.log(JSON.stringify({
  fresh: pattern.test('Expand row Inspect Workflow [24h] · FRESH · threshold 24h'),
  stale: pattern.test('Inspect Workflow [24h] · STALE · threshold 24h'),
  wrongPrefix: pattern.test('Inspect Other [24h] · FRESH · threshold 24h'),
  wrongLiteral: pattern.test('Inspect Workflow 2 · FRESH · threshold 24h'),
  wrongSuffix: pattern.test('Inspect Workflow [24h] · FRESH · threshold 48h'),
  rejected,
}));
""")
    )
    assert result == {
        "fresh": True,
        "stale": True,
        "wrongPrefix": False,
        "wrongLiteral": False,
        "wrongSuffix": False,
        "rejected": True,
    }


def test_viewport_waits_for_first_window_but_full_capture_keeps_expanded_children():
    result = json.loads(
        _node_eval(r"""
const {requiredPanelsForCapture} = require(process.argv[1]);
const panels = [
  {id:1,type:'text',title:'Visible',gridPos:{x:0,y:0,w:24,h:3}},
  {id:2,type:'row',title:'Details',collapsed:true,gridPos:{x:0,y:18,w:24,h:1},
   panels:[{id:3,type:'table',title:'Virtualized detail',gridPos:{x:0,y:19,w:24,h:8}}]},
];
console.log(JSON.stringify({
  viewport:requiredPanelsForCapture(panels,true,'viewport').map(p=>p.id),
  full:requiredPanelsForCapture(panels,true,'full').map(p=>p.id),
}));
""")
    )
    assert result == {"viewport": [1], "full": [1, 3]}


def test_inspect_locator_keeps_the_same_value_when_hover_adds_button_text():
    result = json.loads(
        _node_eval(r"""
const path = require('path');
const {cellTextPattern} = require(path.join(path.dirname(process.argv[1]), 'capture_table_pages.cjs'));
const pattern = cellTextPattern('value [exact].');
console.log(JSON.stringify({plain:pattern.test('value [exact].'),
  hovered:pattern.test('value [exact].Inspect value'),
  other:pattern.test('other value'),literal:pattern.test('value exactX')}));
""")
    )
    assert result == {"plain": True, "hovered": True, "other": False, "literal": False}
