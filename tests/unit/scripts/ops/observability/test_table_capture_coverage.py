"""Capture all detail tables and prove native pagination advances."""

from __future__ import annotations

import json
import copy
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_native_catalog_rejects_prefix_only_evidence_and_stale_rows_in_empty_state():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the native catalog evidence contract")
    code = r"""
const assert = require('node:assert/strict');
const {nativeCatalogRunIds,requireEmptyNativeCatalog} =
  require('./scripts/ops/observability/grafana/capture_table_pages.cjs');
const expected='f27b61c2-1234-1234-1234-123456789abc';
const stale='f27b61c2-abcd-abcd-abcd-abcd12345678';
const evidence = (label, runId) => ({cells: [
  {role:'columnheader', column:'1', text:'Run ID'},
  {role:'gridcell', row:'2', column:'1', text:label,
   links:runId ? [{href:'https://grafana.test/d/run?var-run_id='+runId}] : []},
]});
const seen=evidence('f27b61c2…',expected);
assert.deepEqual(nativeCatalogRunIds([seen], [expected]), [expected]);
assert.throws(() => nativeCatalogRunIds([evidence('f27b61c2…')], [expected]), /exact pinned/);
const previous=evidence('f27b61c2…',stale);
assert.throws(() => nativeCatalogRunIds([previous,seen],[expected]), /exact pinned/);
requireEmptyNativeCatalog(evidence('—'));
assert.throws(() => requireEmptyNativeCatalog(previous), /still contains a run/);
assert.throws(() => requireEmptyNativeCatalog(evidence('f27b61c2…')), /still contains a run/);
"""
    result = subprocess.run(
        [node, "-e", code], check=True, timeout=15, capture_output=True
    )
    assert result.returncode == 0


def test_native_catalog_ignores_the_table_footer_row():
    """Grafana 13 renders the table count reducer as a grid row (#14400)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the native catalog evidence contract")
    code = r"""
const assert = require('node:assert/strict');
const {nativeCatalogRunIds,tableEvidence} =
  require('./scripts/ops/observability/grafana/capture_table_pages.cjs');
const expected='f27b61c2-1234-1234-1234-123456789abc';
const link={href:'https://grafana.test/d/run?var-run_id='+expected};
const cells=[
  {role:'columnheader', column:'2', text:'Run ID'},
  {role:'gridcell', row:'2', column:'2', text:'f27b61c2…', links:[link]},
  {role:'gridcell', row:'3', column:'1', text:'Count', footer:true},
  {role:'gridcell', row:'3', column:'2', text:'20', footer:true},
];
assert.deepEqual(nativeCatalogRunIds([{cells}],[expected]),[expected]);
const capture = require('node:vm').runInNewContext('('+tableEvidence.toString()+')');
const marker=selector=>selector.includes('tableng footer')?{}:null;
const cell=(querySelector,closest)=>({
  querySelector,closest,getAttribute:()=>null,getBoundingClientRect:()=>({}),
  querySelectorAll:()=>[],
});
const observed=capture({
  querySelector:()=>null,
  querySelectorAll:selector=>selector.includes('gridcell') ? [
    cell(marker,()=>null),
    cell(()=>null,()=>null),
    cell(()=>null,()=>({querySelector:marker,getAttribute:()=>null})),
  ] : [],
});
assert.deepEqual(Array.from(observed.cells,c=>Boolean(c.footer)),[true,false,true]);
"""
    result = subprocess.run(
        [node, "-e", code], check=True, timeout=15, capture_output=True
    )
    assert result.returncode == 0


@pytest.mark.parametrize(
    "positions,passes",
    [
        ([(0, 0), (100, 0), (0, 100), (100, 100)], True),
        ([], False),
        ([(0, 0), (100, 100)], False),
        ([(0, 0), (100, 0)], False),
    ],
)
def test_scroll_acceptance_requires_complete_two_dimensional_coverage(
    positions, passes
):
    from scripts.ops.observability.grafana.capture_acceptance import _table_page_reasons

    scroller = {
        "clientWidth": 100,
        "clientHeight": 100,
        "scrollWidth": 200,
        "scrollHeight": 200,
        "scrollLeft": 0,
        "scrollTop": 0,
    }
    page = {
        "page": 1,
        "scrollers": [scroller],
        "scrollTiles": [
            {
                "file": f"{x}-{y}.png",
                "sha256": "a" * 64,
                "scrollers": [{**scroller, "scrollLeft": x, "scrollTop": y}],
            }
            for x, y in positions
        ],
    }
    dashboard = {
        "tablePagination": [{"panelId": 1, "status": "COMPLETE", "pages": [page]}]
    }
    assert (not _table_page_reasons(dashboard)) is passes
    if passes:
        wrong = copy.deepcopy(dashboard)
        for tile in wrong["tablePagination"][0]["pages"][0]["scrollTiles"]:
            tile["scrollers"][0]["scrollTop"] = 0
        assert _table_page_reasons(wrong)


@pytest.mark.parametrize("stalled", [False, True, "capture_error"])
def test_detail_and_unpaginated_tables_are_captured(
    tmp_path: Path, stalled: bool
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const fs=require('fs');
const {captureTablePages}=require(process.argv[1]);
const states={1:0,2:0};
const stalled=process.argv[3]==='true';
const captureError=process.argv[3]==='capture_error';
const roots=Object.fromEntries([1,2].map(id=>[id,{
  first(){return this;},scrollIntoViewIfNeeded:async()=>{},waitFor:async()=>{},
  locator:selector=>selector==='[role="navigation"]'?{
    locator:()=>({filter:({hasText})=>({waitFor:async({timeout})=>{
      if(!(timeout>0))throw Error('unbounded transition timeout');
      if(!hasText.test(String(states[id]+1)))throw Error('page did not advance');
    }})}),
    getByRole:()=>({press:async()=>{states[id]=0;}})
  }:{count:async()=>0},
  evaluate:async()=>({cells:[{text:`row ${states[id]+1}`}],summary:null,scrollers:[]}),
  screenshot:async options=>{if(captureError && states[id]===1)throw Error('capture failed');const b=Buffer.from('test');fs.writeFileSync(options.path,b);return b;},
  getByRole:(role,{name})=>({count:async()=>id===1?1:0,
    isDisabled:async()=>name==='next page'?states[id]===1:states[id]===0,
    press:async key=>{
      if(key!=='Enter')throw Error('wrong pagination key');
      if(!stalled)states[id]++;
    }})
}]));
const page={locator:selector=>roots[Number(selector.match(/panel-(\d+)/)[1])]};
(async()=>{
 try {
  const results=await captureTablePages(page,{dashboard:{uid:'test',firstWindowPanels:[],
    tablePanels:[{id:1,type:'table'},{id:2,type:'table'}]},outputDir:process.argv[2],
    pngEvidence:()=>({bytes:4}),timeout:0});
  console.log(JSON.stringify({results,states}));
 }catch(error){console.log(JSON.stringify({error:error.message,states}));}
})();
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
            str(stalled).lower(),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    if stalled:
        assert evidence["error"] == (
            "capture failed" if stalled == "capture_error" else "page did not advance"
        )
        assert evidence["states"] == {"1": 0, "2": 0}
        return
    assert [len(t["pages"]) for t in evidence["results"]] == [2, 1]
    assert all(t["status"] == "COMPLETE" for t in evidence["results"])
    assert evidence["states"] == {"1": 0, "2": 0}
    assert len(list(tmp_path.rglob("*.png"))) == 3


def test_projection_includes_tables_inside_collapsed_rows() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = """
const {dashboardEntryFromPayload:project}=require(process.argv[1]);
const result=project({uid:'test',panels:[{id:1,type:'row',collapsed:true,panels:[
 {id:2,type:'table',gridPos:{y:50,h:8,w:24,x:0}}]}]});
console.log(JSON.stringify(result.tablePanels));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs"
                ).resolve()
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert [p["id"] for p in json.loads(result.stdout)] == [2]


def test_projection_retains_managed_visualization_and_wrapper_types():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const {dashboardEntryFromPayload:project}=require(process.argv[1]);
const custom=(id,options)=>({id,type:'bioetl-selectorshell-panel',options});
const result=project({uid:'test',panels:[
 custom(1,{viewMode:'rows'}), custom(2,{viewMode:'runs'}),
 custom(3,{viewMode:'current',currentView:{pluginId:'table',compactFields:['Alert']}}),
 custom(4,{viewMode:'current',currentView:{pluginId:'table'}}),
 custom(5,{viewMode:'current',currentView:{pluginId:'timeseries'}}),
 {id:6,type:'table'},
 custom(7,{viewMode:'record'}),
]});
const fs=require('node:fs');
const dq=project(JSON.parse(fs.readFileSync('grafana/dashboards-adaptive/bioetl-dq-v2.json','utf8')));
result.actualRecord=dq.tablePanels.find(panel=>panel.id===9406);
console.log(JSON.stringify(result));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs"
                ).resolve()
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert [p["id"] for p in evidence["tablePanels"]] == [1, 2, 3, 4, 6, 7]
    assert evidence["tablePanels"][-1]["adaptiveTable"] is True
    assert evidence["actualRecord"]["id"] == 9406
    assert evidence["actualRecord"]["effectiveType"] == "table"
    assert evidence["actualRecord"]["adaptiveTable"] is True
    assert [p["adaptiveTable"] for p in evidence["tablePanels"][:4]] == [
        True,
        True,
        True,
        False,
    ]
    series = evidence["requiredPanels"][4]
    assert series["type"] == "bioetl-selectorshell-panel"
    assert series["effectiveType"] == "timeseries"


@pytest.mark.parametrize(
    "failure",
    [
        "none",
        "stalled",
        "details",
        "screenshot",
        "changed_total",
        "pager_remounts",
        "catalog_stable",
        "catalog_dialog_closed_after_capture",
        "catalog_dialog_lost_once",
        "catalog_dialog_lost_twice",
        "catalog_dialog_lost_scope_change",
        "catalog_substitution",
        "catalog_reorder",
    ],
)
def test_compact_capture_reads_every_row_and_full_field_then_restores(
    tmp_path, failure
):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const fs=require('fs'),path=require('path');
const {captureTablePages}=require(process.argv[1]);
const zoom=require(path.join(path.dirname(process.argv[1]),'native_browser_zoom.cjs'));
const failure=process.argv[3];
const catalogMode=failure.startsWith('catalog_');
const pinned={status:'READY',runIds:['run-a','run-b']};
let catalog=pinned;
let visibleIds=[...pinned.runIds];
const initialRow=failure==='pager_remounts'?1:2;
let row=initialRow, modal=false, total=2, pagerHidden=false, pagerRemounted=false;
const opened={1:0,2:0},closed={1:0,2:0};
const shots=[];
zoom.captureElementScreenshot=async(page,root,options)=>{
 if(failure==='screenshot' && options.path.endsWith('detail-2.png'))throw Error('capture failed');
 if(failure==='changed_total' && options.path.endsWith('page-2-detail-3.png'))total=3;
 const interrupted=options.path.endsWith('page-1-detail-2.png') && (
  failure==='catalog_dialog_lost_twice' ||
  (opened[1]===1 && ['catalog_dialog_lost_once','catalog_dialog_lost_scope_change'].includes(failure))
 );
 if (interrupted || (failure==='catalog_dialog_closed_after_capture' && options.path.endsWith('page-1-detail-3.png'))) {
  modal=false;
  if(failure==='catalog_dialog_lost_scope_change')catalog={...pinned};
 }
 shots.push({row,path:options.path});const b=Buffer.from('capture');fs.writeFileSync(options.path,b);return b;
};
const names=['Pipeline','Context','Full Run ID'];
const values={count:async()=>failure==='details'?2:3,nth:index=>({
 scrollIntoViewIfNeeded:async()=>{},evaluate:async()=>({
  text:catalogMode&&index===2?visibleIds[row-1]:`row-${row}-full-field-${index}`,
  links:[{href:`https://example.test/${row}/${index}`}],
 }),
})};
const dialog={last(){return this;},isVisible:async()=>modal,waitFor:async({state})=>{
 if((state==='visible')!==modal)throw Error('wrong modal visibility');
},locator:selector=>selector==='dl dt'?{allTextContents:async()=>names}:values,
getByRole:()=>({last(){return this;},click:async()=>{
 if(!modal)throw Error('Close clicked after Details disappeared');
 modal=false;closed[row]++;
}})};
const pager={filter:({hasText})=>({waitFor:async({timeout})=>{
 if(!(timeout>0))throw Error('unbounded wait');
 if(total!==2)throw Error('page count changed');
 if(pagerHidden){
  await new Promise(resolve=>setImmediate(resolve));
  pagerHidden=false;
  pagerRemounted=true;
 }
 if(!hasText.test(`${row} / ${total}`))throw Error('page did not advance');
}})};
const root={first(){return this;},scrollIntoViewIfNeeded:async()=>{},waitFor:async()=>{},
 locator:selector=>{
  if(selector.includes('data-bioetl-adaptive-table'))return{count:async()=>1};
  if(selector.startsWith('nav'))return pager;
  return{allTextContents:async()=>['Pipeline',`summary-${row}`]};
 },
 evaluate:async probe=>{
  if(probe.name==='compactRunId')return visibleIds[row-1];
  if(pagerHidden)return {page:1,total:1,text:''};
  return {page:row,total,text:`${row} / ${total}`};
 },
 getByRole:(role,{name})=>{
  if(name.test('Details'))return{count:async()=>1,click:async()=>{modal=true;opened[row]++;}};
  const step=name.test('Next row')?1:-1;
  return{count:async()=>1,isDisabled:async()=>row+step<1||row+step>2,
   press:async key=>{
    if(key!=='Enter')throw Error('wrong pagination key');
    if(failure!=='stalled')row+=step;
    if(failure==='pager_remounts' && step===-1 && opened[2])pagerHidden=true;
    if(row===2 && step===1 && failure==='catalog_substitution')visibleIds=['run-a','run-c'];
    if(row===2 && step===1 && failure==='catalog_reorder')visibleIds=['run-b','run-a'];
   }};
 }};
const page={locator:()=>root,getByRole:()=>dialog};
(async()=>{
 try {
  const results=await captureTablePages(page,{dashboard:{uid:catalogMode?'bioetl-run-explorer-v1':'test',tablePanels:[
   {id:catalogMode?3010:1,type:'bioetl-selectorshell-panel',effectiveType:'table',adaptiveTable:true}
  ]},outputDir:process.argv[2],pngEvidence:()=>({bytes:7,sha256:'a'.repeat(64)}),timeout:0,
  readRunCatalog:catalogMode?()=>catalog:undefined});
  console.log(JSON.stringify({results,row,modal,shots,opened,closed,pagerRemounted}));
 }catch(error){console.log(JSON.stringify({error:error.message,row,modal,shots,opened,closed}));}
})();
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
            failure,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert evidence["row"] == (1 if failure == "pager_remounts" else 2)
    assert not evidence["modal"]
    if failure == "pager_remounts":
        assert evidence["pagerRemounted"]
    if failure not in {
        "none",
        "pager_remounts",
        "catalog_stable",
        "catalog_dialog_closed_after_capture",
        "catalog_dialog_lost_once",
    }:
        assert (
            evidence["error"]
            == {
                "stalled": "page did not advance",
                "details": "Compact table details are incomplete",
                "screenshot": "capture failed",
                "changed_total": "page count changed",
                "catalog_dialog_lost_twice": "Compact table details disappeared twice on page 1",
                "catalog_dialog_lost_scope_change": "Run Explorer catalog scope changed during capture",
                "catalog_substitution": "Run Explorer catalog occurrence changed on page 2",
                "catalog_reorder": "Run Explorer catalog occurrence changed on page 2",
            }[failure]
        )
        assert "results" not in evidence
        if failure == "catalog_dialog_lost_scope_change":
            assert evidence["opened"] == {"1": 1, "2": 0}
        if failure == "catalog_dialog_lost_twice":
            assert evidence["opened"] == {"1": 2, "2": 0}
        return
    capture = evidence["results"][0]
    assert capture["status"] == "COMPLETE"
    assert [page["page"] for page in capture["pages"]] == [1, 2]
    if failure.startswith("catalog_"):
        assert capture["catalogSnapshot"]["runIds"] == ["run-a", "run-b"]
        assert [page["runId"] for page in capture["pages"]] == ["run-a", "run-b"]
    for row, page in enumerate(capture["pages"], 1):
        assert [field["name"] for field in page["details"]["fields"]] == [
            "Pipeline",
            "Context",
            "Full Run ID",
        ]
        for index, field in enumerate(page["details"]["fields"]):
            if failure.startswith("catalog_") and index == 2:
                assert field["text"] == page["runId"]
            else:
                assert field["text"] == f"row-{row}-full-field-{index}"
            assert field["links"] == [{"href": f"https://example.test/{row}/{index}"}]
            assert (tmp_path / field["file"]).is_file()
    expected_attempts = 2 if failure == "catalog_dialog_lost_once" else 1
    assert evidence["opened"] == {"1": expected_attempts, "2": 1}
    assert evidence["closed"] == {
        "1": 0 if failure == "catalog_dialog_closed_after_capture" else 1,
        "2": 1,
    }
    assert len(evidence["shots"]) == (10 if expected_attempts == 2 else 8)


def test_run_catalog_pins_one_response_per_exact_scope() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const {pinRunCatalog}=require(process.argv[1]);
const base='http://grafana.test';
let handler, fetches=0, forwarded=0;
const page={route:async(pattern,callback)=>{handler=callback;}};
function query(runId,{intervalMs=1000, datasource='bioetl-ops-http', shifted=false}={}) {
  const filters=shifted?`run_id=${runId}&view=recent&limit=20`:`limit=20&view=recent&run_id=${runId}`;
  return {
    url:()=>base+'/api/ds/query',
    method:()=> 'POST',
    postDataJSON:()=>({
      from:shifted?'11':'10',to:shifted?'21':'20',
      queries:[{datasource:{uid:datasource},refId:'A',intervalMs,
        url:'/ops/observability/pipeline-run-reports?'+filters}],
    }),
  };
}
async function fetchThrough(request, refId) {
  let served;
  await handler({request:()=>request,
    continue:async()=>{forwarded++;},
    fetch:async()=>{
      fetches++;
      const fields=[{name:'run_id'}];
      const values=[[refId+'-a',refId+'-b']];
      const payload={results:{A:{status:200,frames:[{schema:{fields},data:{values}}]}}};
      return {ok:()=>true,body:async()=>Buffer.from(JSON.stringify(payload))};
    },
    fulfill:async({response})=>{served=JSON.parse(await response.body());},
  });
  return served?.results.A.frames[0].data.values[0] ?? null;
}
(async()=>{
  const snapshot=await pinRunCatalog(page,base,5000);
  const [before,parallel]=await Promise.all([
    fetchThrough(query('scope-1'),'first'),
    fetchThrough(query('scope-1'),'parallel'),
  ]);
  const firstSnapshot=snapshot();
  const repeated=await fetchThrough(query('scope-1',{intervalMs:2000,shifted:true}),'changed-live');
  const sameSnapshot=firstSnapshot===snapshot();
  const other=await fetchThrough(query('scope-2'),'new-run');
  const differentSnapshot=firstSnapshot.scopeSha256!==snapshot().scopeSha256;
  await fetchThrough(query('scope-2',{datasource:'other'}),'irrelevant');
  console.log(JSON.stringify({before,parallel,repeated,other,sameSnapshot,differentSnapshot,fetches,forwarded}));
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == {
        "before": ["first-a", "first-b"],
        "parallel": ["first-a", "first-b"],
        "repeated": ["first-a", "first-b"],
        "other": ["new-run-a", "new-run-b"],
        "sameSnapshot": True,
        "differentSnapshot": True,
        "fetches": 2,
        "forwarded": 1,
    }


def test_run_catalog_pins_valid_empty_catalog_label_frame() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const {pinRunCatalog}=require(process.argv[1]);
const base='http://grafana.test';
let handler;
const page={route:async(pattern,callback)=>{handler=callback;}};
const requestFor=runId=>({
  url:()=>base+'/api/ds/query',
  method:()=>'POST',
  postDataJSON:()=>({
    queries:[{datasource:{uid:'bioetl-ops-http'},refId:'A',
      url:'/ops/observability/pipeline-run-reports?limit=20&view=recent&run_id='+runId}],
  }),
});
(async()=>{
  const snapshot=await pinRunCatalog(page,base,5000);
  const serve=async(runId,fields,values)=>{
    await handler({
      request:()=>requestFor(runId),
      continue:async()=>{},
      fetch:async()=>({
        ok:()=>true,
        body:async()=>Buffer.from(JSON.stringify({
          results:{A:{status:200,frames:[{schema:{fields},data:{values}}]}},
        })),
      }),
      fulfill:async()=>{},
    });
    return snapshot();
  };
  const shipped=await serve('empty-shipped',[{name:'catalog_label'}],[['VALID EMPTY']]);
  const legacy=await serve('empty-legacy',[{name:'pipeline'}],[['VALID EMPTY']]);
  const populated=await serve(
    'ready',
    [{name:'catalog_label'},{name:'run_id'}],
    [['chembl_assay'],['aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa']],
  );
  console.log(JSON.stringify({
    shippedStatus:shipped?.status ?? null,
    shippedIds:shipped?.runIds ?? null,
    legacyStatus:legacy?.status ?? null,
    populatedStatus:populated?.status ?? null,
    populatedIds:populated?.runIds ?? null,
  }));
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == {
        "shippedStatus": "VALID_EMPTY",
        "shippedIds": [],
        "legacyStatus": "VALID_EMPTY",
        "populatedStatus": "READY",
        "populatedIds": ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"],
    }


def test_audit_disables_refresh_via_picker_and_validates_runtime_state() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const assert=require('node:assert/strict');
const {disableDashboardAutoRefresh}=require(process.argv[1]);
let off=false, pickerClicks=0, offClicks=0;
const control={
  waitFor:async()=>{},
  click:async()=>{pickerClicks++;},
  and:role=>role,
};
const page={
  getByTestId:testId=>{
    assert.equal(testId,'data-testid RefreshPicker interval button');
    return control;
  },
  getByRole:(role,options)=>{
    if(role==='button'){
      assert.ok(options.name.test('Auto refresh turned off. Choose refresh time interval'));
      return {isVisible:async()=>off,waitFor:async()=>assert.ok(off)};
    }
    assert.equal(role,'menu');
    return {getByText:(text,{exact})=>{
      assert.equal(text,'Off');assert.ok(exact);
      return {click:async()=>{off=true;offClicks++;}};
    }};
  },
  waitForURL:async matches=>{
    assert.equal(matches(new URL('https://example.test/?kiosk=1&refresh=1m')),false);
    assert.equal(matches(new URL('https://example.test/?kiosk=1&refresh=30s')),false);
    assert.ok(matches(new URL('https://example.test/?kiosk=1')));
    assert.ok(matches(new URL('https://example.test/?kiosk=1&refresh=off')));
  },
};
(async()=>{
  assert.equal(await disableDashboardAutoRefresh(page,1000),'off');
  assert.equal(await disableDashboardAutoRefresh(page,1000),'off');
  assert.equal(pickerClicks,1);assert.equal(offClicks,1);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs"
                ).resolve()
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize(
    "scenario",
    [
        "stable",
        "stable_tooltip",
        "row_remounted_once",
        "row_remounted_twice",
        "identity_changed_once",
        "reorder",
        "substitution",
        "same_prefix_substitution",
    ],
)
def test_native_run_catalog_binds_each_page_to_ordered_runs(
    tmp_path: Path, scenario: str
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const fs=require('node:fs'),path=require('node:path');
const {captureTablePages}=require(process.argv[1]);
const zoom=require(path.join(path.dirname(process.argv[1]),'native_browser_zoom.cjs'));
const scenario=process.argv[3];
const runIds=['aaaaaaaa-0000-0000-0000-000000000000','bbbbbbbb-0000-0000-0000-000000000000'];
const visibleIds=scenario==='reorder'?[...runIds].reverse():[...runIds];
if(scenario==='substitution')visibleIds[1]='cccccccc-0000-0000-0000-000000000000';
if(scenario==='same_prefix_substitution')visibleIds[1]='bbbbbbbb-0000-0000-0000-000000000001';
const catalogSnapshot={status:'READY',runIds};
let row=0, menuOpen=false, usedAction;
let shots=0, mountGeneration=0, identityRead=false;
zoom.captureElementScreenshot=async(_, __, options)=>{
  shots++;
  if((scenario==='row_remounted_once' && shots===1) || scenario==='row_remounted_twice') mountGeneration++;
  const png=Buffer.from('test');
  fs.writeFileSync(options.path,png);
  return png;
};
const root={
  first(){return this;},
  evaluateHandle:async()=>{
    const generation=mountGeneration;
    return {evaluate:async()=>generation===mountGeneration,dispose:async()=>{}};
  },
  scrollIntoViewIfNeeded:async()=>{},waitFor:async()=>{},
  locator:selector=>{
    if(selector==='[role="navigation"]')return {
      locator:()=>({filter:({hasText})=>({waitFor:async()=>{
        if(!hasText.test(String(row+1)))throw Error('wrong pager position');
      }})}),
      getByRole:()=>({press:async()=>{row=0;}}),
    };
    return selector.includes('aria-haspopup')?{
      scrollIntoViewIfNeeded:async()=>{},
      boundingBox:async()=>({x:2,y:6,width:20,height:20}),
      dispatchEvent:async(type, coordinates)=>{
        if(type!=='click'||coordinates.clientX!==12||coordinates.clientY!==16)throw Error('wrong data link activation');
        menuOpen=true;
      },
    }:{count:async()=>0};
  },
  getByRole:(role,{name})=>({
    count:async()=>1,press:async()=>{row++;},
    isDisabled:async()=>name==='next page'?row===1:row===0,
  }),
  evaluate:async()=>{
    let id = visibleIds[row];
    if(scenario==='identity_changed_once' && shots===1 && row===0 && !identityRead) {
      identityRead = true;
      id = runIds[1];
    }
    return {scrollers:[],cells:[
      {role:'columnheader',column:'1',text:'Run ID'},
      {role:'cell',row:'2',column:'1',text:id.slice(0,8)+'…',catalogMenu:row===1,
        links:row===0?[{href:'https://example.test/d/run?var-run_id='+id}]:[]},
    ]};
  },
};
const nativeAction=source=>({
  waitFor:async({state})=>{
    if(menuOpen!==(state==='visible'))throw Error('wrong popup state');
  },
  evaluate:async()=>{
    usedAction=source;
    return 'https://example.test/d/run?var-run_id='+visibleIds[row];
  },
});
const page={
  locator:()=>root,
  getByRole:(role,{name,exact})=>{
    if(role!=='menuitem'||name!=='Select this run'||!exact)throw Error('wrong menu item');
    return nativeAction('menu');
  },
  getByTestId:testId=>{
    if(testId!=='data-testid Data links actions tooltip wrapper')throw Error('wrong tooltip');
    return {locator:selector=>{
      if(selector!=='a[href]')throw Error('wrong tooltip anchor');
      return {filter:({hasText})=>{
        if(!hasText.test('Select this run')||hasText.test('Other link'))throw Error('wrong anchor text');
        return {or:legacy=>scenario==='stable_tooltip'?nativeAction('tooltip'):legacy};
      }};
    }};
  },
  keyboard:{press:async(key)=>{if(key==='Escape')menuOpen=false;else row++;}},
  waitForFunction:async()=>{},waitForTimeout:async()=>{}};
(async()=>{
  try {
    const [table]=await captureTablePages(page,{
      dashboard:{uid:'bioetl-run-explorer-v1',tablePanels:[{id:3010,type:'table'}]},
      outputDir:process.argv[2],pngEvidence:()=>({}),timeout:100,
      readRunCatalog:()=>catalogSnapshot,
    });
    console.log(JSON.stringify({status:table.status,ids:table.pages.map(p=>p.runIds),row,menuOpen,usedAction,shots}));
  } catch(error) {
    console.log(JSON.stringify({error:error.message,row,menuOpen,shots}));
  }
})();
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
            scenario,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert evidence["row"] == 0
    assert not evidence["menuOpen"]
    if scenario in {
        "stable",
        "stable_tooltip",
        "row_remounted_once",
        "identity_changed_once",
    }:
        assert evidence["shots"] == (2 if scenario.startswith("stable") else 3)
        assert evidence["status"] == "COMPLETE"
        assert evidence["usedAction"] == (
            "tooltip" if scenario == "stable_tooltip" else "menu"
        )
        assert evidence["ids"] == [
            ["aaaaaaaa-0000-0000-0000-000000000000"],
            ["bbbbbbbb-0000-0000-0000-000000000000"],
        ]
    elif scenario == "row_remounted_twice":
        assert evidence["shots"] == 2
        assert "rows changed while taking a screenshot" in evidence["error"]
    elif scenario == "reorder":
        assert "catalog occurrence changed on page 1" in evidence["error"]
    else:
        assert "no exact pinned catalog identity" in evidence["error"]


@pytest.mark.parametrize("managed", [False, True])
def test_series_capture_includes_managed_chart_and_restores_all_series(
    tmp_path, managed
):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const fs=require('fs'),path=require('path');
const {captureSeriesControls}=require(process.argv[1]);
const zoom=require(path.join(path.dirname(process.argv[1]),'native_browser_zoom.cjs'));
zoom.captureElementScreenshot=async(page,root,options)=>{
 const b=Buffer.from('series');fs.writeFileSync(options.path,b);return b;
};
const labels=['Ledger append','Ledger replay'];let active=[...labels],focused=-1;
const buttons={allTextContents:async()=>labels,nth:index=>({
 focus:async()=>{focused=index;},evaluate:async()=>focused===index,
})};
const rows={locator:()=>buttons,evaluateAll:async()=>active};
const root={locator:()=>rows,count:async()=>1,first(){return this;},scrollIntoViewIfNeeded:async()=>{}};
const page={locator:selector=>selector==='[data-viz-panel-key]'?{evaluateAll:async()=>['panel-8807']}:root,
 keyboard:{press:async()=>{active=active.length===1?[...labels]:[labels[focused]];}},
 waitForTimeout:async()=>{},evaluate:async()=>[],
};
(async()=>{
 const managed=process.argv[3]==='true';
 const results=await captureSeriesControls(page,{dashboard:{uid:'test',requiredPanels:[
  {id:8807,type:managed?'bioetl-selectorshell-panel':'timeseries',...(managed?{effectiveType:'timeseries'}:{})}
 ]},outputDir:process.argv[2],pngEvidence:()=>({bytes:6}),timeout:1000});
 console.log(JSON.stringify({results,active}));
})().catch(error=>console.log(JSON.stringify({error:error.message})));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_canvas_evidence.cjs"
                ).resolve()
            ),
            str(tmp_path),
            str(managed).lower(),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert "error" not in evidence, evidence
    assert evidence["active"] == ["Ledger append", "Ledger replay"]
    assert len(evidence["results"]) == 1
    assert evidence["results"][0]["status"] == "PASS"
    assert len(evidence["results"][0]["entries"]) == 2


@pytest.mark.parametrize(
    ("raw", "displayed", "expect", "mapping_type"),
    [
        ("value", "value", "VERIFIED", None),
        ("", "value", "VERIFIED_NO_VALUE_MAPPING", "noValue"),
        (
            "Provider: run_preflight_provider_observation",
            "Provider: saved preflight observation",
            "VERIFIED_VALUE_MAPPING",
            "value",
        ),
        ("12.5", "12.5 s", "VERIFIED_UNIT_FORMAT", "unit"),
        (
            "1798100101208",
            "2026-12-24 08:15 UTC+00:00",
            "VERIFIED_UNIT_FORMAT",
            "time",
        ),
        (
            "<table><tr><td><strong>Trust</strong><br>SELECT RUN</td></tr></table>",
            "TrustSELECT RUN",
            "VERIFIED_MARKUP_TEXT",
            None,
        ),
        (
            "<table width=100%><tbody><tr><td colspan=2>A &amp;lt; B</td></tr></tbody></table>",
            "A &lt; B",
            "VERIFIED_MARKUP_TEXT",
            None,
        ),
        ("<table>A&nbsp;B</table>", "A\u00a0B", "VERIFIED_MARKUP_TEXT", None),
        ("left<missing>right", "leftright", None, None),
        ("<table>&amp;lt;</table>", "<", None, None),
        ("<table><unexpected>lost</unexpected></table>", "lost", None, None),
        ("unexpected", "value", None, None),
    ],
)
def test_inspector_reads_dialog_and_separates_empty_mapping(
    tmp_path, raw, displayed, expect, mapping_type
):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const {captureInspectedValues}=require(process.argv[1]);
const raw=process.argv[3];
const displayed=process.argv[4];
const cell={count:async()=>1,evaluate:async()=> displayed,scrollIntoViewIfNeeded:async()=>{},hover:async()=>{},
  getByRole:()=>({count:async()=>1,dispatchEvent:async type=>{if(type!=='click')throw Error('wrong Inspect activation');}})};
const root={locator:()=>({filter:({hasText})=>{
  if(!hasText.test(displayed) || hasText.test(displayed+'-extra'))throw Error('Non-exact cell lookup');
  return {first:()=>cell};}})};
const pre={waitFor:async()=>{},innerText:async()=>raw};
const dialog={filter(){return this;},locator:selector=>{if(selector!=='pre')throw Error('Not dialog text');return pre;}};
const page={getByRole:role=>role==='dialog'?dialog:{waitFor:async()=>{},click:async()=>{}},
  screenshot:async()=>Buffer.from('test')};
const valueMappings=[{type:'value',raw:'Provider: run_preflight_provider_observation',
  display:'Provider: saved preflight observation'}];
const fieldFormats=[{unit:'s',decimals:null},{unit:'time:YYYY-MM-DD HH:mm [UTC]Z',decimals:null}];
captureInspectedValues(page,root,[{text:displayed,clipped:true,role:'gridcell'}],
 {dir:process.argv[2],index:1,outputDir:process.argv[2],pngEvidence:()=>({}),timeout:100,
  noValue:'value',valueMappings,fieldFormats})
 .then(results=>console.log(JSON.stringify({results})))
 .catch(error=>console.log(JSON.stringify({error:error.message})));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
            raw,
            displayed,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    if expect is None:
        assert "differs" in evidence["error"]
    else:
        value = evidence["results"][0]
        assert value["observed"] == raw
        assert value["text"] == displayed
        assert value["status"] == expect
        if mapping_type == "value":
            assert value["mapping"] == {
                "raw": raw,
                "display": displayed,
                "type": "value",
            }
        elif mapping_type == "unit":
            assert value["mapping"] == {
                "raw": raw,
                "display": displayed,
                "type": "unit",
                "unit": "s",
            }
        elif mapping_type == "time":
            assert value["mapping"] == {
                "raw": raw,
                "display": displayed,
                "type": "time",
                "unit": "time:YYYY-MM-DD HH:mm [UTC]Z",
            }


def test_inspect_runs_before_scroll_restore_and_rejects_unmounted(
    tmp_path: Path,
) -> None:
    """Clipped off-viewport cells must be inspected while still mounted."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const fs=require('fs');
const path=require('path');
const {captureTablePages}=require(process.argv[1]);
const zoom=require(path.join(path.dirname(process.argv[1]),'native_browser_zoom.cjs'));
zoom.capturePageScreenshot=async(page,options)=>{
  const b=Buffer.from('inspect');fs.writeFileSync(options.path,b);return b;
};
let scrollY=0;
const tileScrollAtShot=[];
zoom.captureElementScreenshot=async(page,root,options)=>{
  tileScrollAtShot.push(scrollY);
  const b=Buffer.from('tile-'+scrollY);fs.writeFileSync(options.path,b);return b;
};
let inspecting=null;
const cellFor=text=>({
  count:async()=>1,evaluate:async()=>text,
  scrollIntoViewIfNeeded:async()=>{scrollY=999;inspecting=text;},
  hover:async()=>{},getByRole:()=>({count:async()=>1,dispatchEvent:async type=>{if(type!=='click')throw Error('wrong Inspect activation');}}),
});
const root={
  first(){return this;},scrollIntoViewIfNeeded:async()=>{},waitFor:async()=>{},
  innerText:async()=>'panel',
  locator:sel=>{
    if(sel.split(',').some(selector=>selector.trim()==='[role="grid"]'))return{count:async()=>1,nth:()=>({
      evaluate:async(fn,arg)=>{
        if(arg===undefined)return {w:100,h:100,sw:100,sh:200,x:0,y:0};
        scrollY=arg.y;inspecting=null;
      },
    })};
    if(sel==='[role="cell"], [role="gridcell"]')return{filter:({hasText})=>{
      const text=scrollY>0?'hidden-row':'visible-row';
      if(!hasText.test(text))return{first:()=>({count:async()=>0})};
      return{first:()=>cellFor(text)};
    }};
    return{count:async()=>0};
  },
  evaluate:async()=>({
    cells:[{text:scrollY>0?'hidden-row':'visible-row',clipped:true,role:'gridcell'}],
    summary:null,
    scrollers:[{clientWidth:100,clientHeight:100,scrollWidth:100,scrollHeight:200,
      scrollLeft:0,scrollTop:scrollY===999?0:scrollY}],
  }),
  getByRole:()=>({count:async()=>0}),
};
const pre={waitFor:async()=>{},innerText:async()=>inspecting||(scrollY>0?'hidden-row':'visible-row')};
const dialog={filter(){return this;},locator:()=>pre};
const page={
  locator:()=>root,
  waitForTimeout:async()=>{},
  getByRole:role=>role==='dialog'?dialog:{waitFor:async()=>{},click:async()=>{}},
};
(async()=>{
  const results=await captureTablePages(page,{
    dashboard:{uid:'test',firstWindowPanels:[],tablePanels:[{id:1,type:'table'}]},
    outputDir:process.argv[2],pngEvidence:()=>({bytes:4}),timeout:1000,
  });
  console.log(JSON.stringify({results,tileScrollAtShot}));
})().catch(error=>console.log(JSON.stringify({error:error.message})));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert "error" not in evidence, evidence
    table = evidence["results"][0]
    assert table["status"] == "COMPLETE"
    page = table["pages"][0]
    statuses = {item["text"]: item["status"] for item in page["inspectedValues"]}
    assert statuses["visible-row"] == "VERIFIED"
    assert statuses["hidden-row"] == "VERIFIED"
    files = [item["file"] for item in page["inspectedValues"] if item.get("file")]
    assert len(files) == len(set(files))
    assert {Path(f).name for f in files} == {
        "page-1-inspect-1.png",
        "page-1-inspect-2.png",
    }
    # Tile PNGs must be taken at declared scroll offsets, not after Inspect.
    assert 999 not in evidence["tileScrollAtShot"]


def test_cell_not_mounted_retries_on_later_scroll_tile(tmp_path: Path) -> None:
    """CELL_NOT_MOUNTED must not permanently block Inspect on later tiles."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const fs=require('fs');
const path=require('path');
const {captureInspectedValues,mergeInspected}=require(process.argv[1]);
const zoom=require(path.join(path.dirname(process.argv[1]),'native_browser_zoom.cjs'));
zoom.capturePageScreenshot=async(page,options)=>{
  const b=Buffer.from('inspect');fs.writeFileSync(options.path,b);return b;
};
let mounted=false;
const cell={
  count:async()=>mounted?1:0,evaluate:async()=>'delayed',
  scrollIntoViewIfNeeded:async()=>{},hover:async()=>{},
  getByRole:()=>({count:async()=>1,dispatchEvent:async type=>{if(type!=='click')throw Error('wrong Inspect activation');}}),
};
const root={locator:()=>({filter:()=>({first:()=>cell})})};
const pre={waitFor:async()=>{},innerText:async()=>'delayed'};
const dialog={filter(){return this;},locator:()=>pre};
const page={getByRole:role=>role==='dialog'?dialog:{waitFor:async()=>{},click:async()=>{}}};
const opts={dir:process.argv[2],index:1,outputDir:process.argv[2],pngEvidence:()=>({}),
  timeout:100,noValue:null,seen:new Set(),inspectCounter:{n:0}};
(async()=>{
  const first=await captureInspectedValues(page,root,[{text:'delayed',clipped:true,role:'gridcell'}],opts);
  mounted=true;
  const second=await captureInspectedValues(page,root,[{text:'delayed',clipped:true,role:'gridcell'}],opts);
  console.log(JSON.stringify({merged:mergeInspected(first,second)}));
})().catch(error=>console.log(JSON.stringify({error:error.message})));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert "error" not in evidence, evidence
    assert evidence["merged"][0]["status"] == "VERIFIED"


@pytest.mark.parametrize(
    "inspect_status,passes",
    [
        ("VERIFIED", True),
        ("CELL_NOT_MOUNTED", False),
        ("INSPECT_UNAVAILABLE", False),
    ],
)
def test_acceptance_rejects_incomplete_inspect(inspect_status, passes):
    from scripts.ops.observability.grafana.capture_acceptance import _table_page_reasons

    dashboard = {
        "tablePagination": [
            {
                "panelId": 1,
                "status": "COMPLETE",
                "pages": [
                    {
                        "page": 1,
                        "scrollers": [],
                        "inspectedValues": [{"text": "x", "status": inspect_status}],
                    }
                ],
            }
        ]
    }
    assert (not _table_page_reasons(dashboard)) is passes


def test_field_override_novalue_verifies_empty_inspect(tmp_path: Path) -> None:
    """Panel 22010 shows override noValue 'See runbook' while defaults stay '—'."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    program = r"""
const {collectNoValues, inspectMatchesCell, captureInspectedValues}=require(process.argv[1]);
const collected=collectNoValues({
  defaults:{noValue:'—'},
  overrides:[
    {matcher:{id:'byName',options:'owner'},properties:[{id:'noValue',value:'See runbook'}]},
    {matcher:{id:'byName',options:'next_step'},properties:[{id:'noValue',value:'See runbook'}]},
    {matcher:{id:'byName',options:'Confidence'},properties:[{id:'noValue',value:'Not verified'}]},
  ],
});
const accepted=inspectMatchesCell('', 'See runbook', {noValue:'—', noValues:collected});
const rejected=inspectMatchesCell('', 'See runbook', {noValue:'—', noValues:['—']});
const cell={count:async()=>1,evaluate:async()=> 'See runbook',scrollIntoViewIfNeeded:async()=>{},hover:async()=>{},
  getByRole:()=>({count:async()=>1,dispatchEvent:async type=>{if(type!=='click')throw Error('wrong Inspect activation');}})};
const root={locator:()=>({filter:({hasText})=>{
  if(!hasText.test('See runbook') || hasText.test('See runbook-extra'))throw Error('Non-exact cell lookup');
  return {first:()=>cell};}})};
const pre={waitFor:async()=>{},innerText:async()=>''};
const dialog={filter(){return this;},locator:selector=>{if(selector!=='pre')throw Error('Not dialog text');return pre;}};
const page={getByRole:role=>role==='dialog'?dialog:{waitFor:async()=>{},click:async()=>{}},
  screenshot:async()=>Buffer.from('test')};
captureInspectedValues(page,root,[{text:'See runbook',clipped:true,role:'gridcell'}],
 {dir:process.argv[2],index:1,outputDir:process.argv[2],pngEvidence:()=>({}),timeout:100,
  noValue:'—',noValues:collected,seen:new Set(),inspectCounter:{n:0}})
 .then(results=>console.log(JSON.stringify({collected,accepted,rejected,results})))
 .catch(error=>console.log(JSON.stringify({error:error.message,collected,accepted,rejected})));
"""
    result = subprocess.run(
        [
            node,
            "-e",
            program,
            str(
                Path(
                    "scripts/ops/observability/grafana/capture_table_pages.cjs"
                ).resolve()
            ),
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    evidence = json.loads(result.stdout)
    assert "error" not in evidence, evidence
    assert evidence["collected"] == ["—", "See runbook", "Not verified"]
    assert evidence["accepted"]["status"] == "VERIFIED_NO_VALUE_MAPPING"
    assert evidence["rejected"] is None
    assert evidence["results"][0]["status"] == "VERIFIED_NO_VALUE_MAPPING"
    assert evidence["results"][0]["observed"] == ""
    assert evidence["results"][0]["text"] == "See runbook"
