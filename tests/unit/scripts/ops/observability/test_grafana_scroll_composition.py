"""Verify that exported scroll captures preserve every document row."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

pytestmark = pytest.mark.unit


REPO_ROOT = Path(__file__).resolve().parents[5]
COMPOSITOR = REPO_ROOT / "scripts/ops/observability/grafana/capture_scroll_surface.cjs"


@pytest.mark.parametrize("scale", [1, 1.25, 2])
@pytest.mark.parametrize("client_height", [599.6, 600.4, 700.4])
def test_capture_reaches_fractional_scroll_limit(tmp_path, scale, client_height):
    """Run the actual DOM measurement and loop against a fractional scroll range."""
    script = r"""
const fs=require('node:fs'), path=require('node:path');
const [modulePath,directory]=process.argv.slice(1);
const scale=Number(process.argv[3]), height=Number(process.argv[4]);
global.innerHeight=916; global.innerWidth=1366; global.devicePixelRatio=scale;
let scrollTop=0, frames=0;
global.requestAnimationFrame=callback=>setImmediate(()=>{frames++;callback();});
const maximum=1800-height;
const el={
  dataset:{},clientHeight:Math.round(height),scrollHeight:1800,
  getBoundingClientRect:()=>({top:232,height,width:1366}),
  querySelectorAll:selector=>selector==='[data-viz-panel-key]' ? [{},{}] : [],
  get scrollTop(){return scrollTop;},
  set scrollTop(value){scrollTop=Math.min(maximum,Math.max(0,value));},
};
global.document={
  querySelectorAll:selector=>selector==='*' ? [el] : [],
  querySelector:()=>el,scrollingElement:el,
};
const native=require(path.join(path.dirname(modulePath),'native_browser_zoom.cjs'));
native.capturePageScreenshot=async(_page,options)=>{
  const bytes=Buffer.from('synthetic viewport');fs.writeFileSync(options.path,bytes);return bytes;
};
const {captureScrollSurface}=require(modulePath);
const page={
  evaluate:async(fn,arg)=>fn(arg),
  context:()=>({newPage:async()=>({
    evaluate:async(_fn,payload)=>{
      if(Object.keys(payload).sort().join()!=='composition,images,width')
        throw new Error('Compositor should not receive DOM or measurement evidence');
      if(payload.width!==Math.round(1366*scale)||payload.images.length!==payload.composition.slices.length)
        throw new Error('Incomplete composition payload');
      return Buffer.from('synthetic composite').toString('base64');
    },close:async()=>{},
  })}),
};
captureScrollSurface(page,{
  filePath:path.join(directory,'dashboard.png'),timeout:1000,
  pngEvidence:()=>({width:Math.round(1366*scale),height:Math.round(916*scale)}),
  measure:async()=>{
    if(frames<2)throw new Error('Measured before the scroll was painted');
    frames=0;
    return {terminalMarker:42, text:{pairs:[{scrollTop}]}, graphics:[], canvas:[{pixelData:'xyz'}]};
  },
}).then(result=>{
  if(!result.tiles.every(t=>t.evidence.terminalMarker===42))throw new Error('Evidence missing from manifest');
  for (const tile of result.tiles) {
    const {text, canvas} = tile.evidence;
    if(text.pairs[0].scrollTop!==tile.scrollTop || canvas[0].pixelData!=='xyz')
      throw new Error('Measurement belongs to the wrong tile');
    text.pairs.length=0;
    if(tile.evidence.text.pairs.length!==1)throw new Error('Retained mutable DOM measurement');
  }
  if(height>684)throw new Error('Accepted an incomplete container clipped below the viewport');
  const positions=result.tiles.map(tile=>tile.scrollTop);
  if(positions.at(-1)!==maximum)throw new Error(`Missing actual scroll limit: ${positions}`);
  if(new Set(positions).size!==positions.length)throw new Error('Captured a stalled duplicate');
  if(result.surface.maxScrollTop!==maximum)throw new Error('Actual scroll range not measured');
  if(Math.abs(result.surface.clientHeight-height)>1e-9)throw new Error('Rounded client geometry');
  let covered=0;
  result.composition.slices.forEach((slice,i)=>{
    if(slice.destinationY!==covered)throw new Error('Gap or overwritten pixels');
    if(slice.sourceY+slice.height>Math.round((232+height)*scale))
      throw new Error('Copied pixels below the scroll container');
    if(i>0 && slice.sourceY<Math.ceil(232*scale))throw new Error('Copied sticky chrome');
    covered+=slice.height;
  });
  if(covered!==Math.round(2032*scale))throw new Error('Incomplete physical document');
  console.log(JSON.stringify({clipped:false,covered,last:positions.at(-1)}));
}).catch(error=>{
  if(height>684 && error.message.includes('made no progress')){console.log(JSON.stringify({clipped:true}));return;}
  console.error(error);process.exitCode=1;
});
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(COMPOSITOR),
            str(tmp_path),
            str(scale),
            str(client_height),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout)
    if client_height > 684:
        assert proof == {"clipped": True}
    else:
        assert proof["clipped"] is False
        assert proof["covered"] == int(2032 * scale + 0.5)
        assert proof["last"] == pytest.approx(1800 - client_height)


@pytest.mark.parametrize("scale", [1.25, 1.5, 1.75])
def test_fractional_zoom_preserves_complete_bounded_document(scale):
    script = r"""
const {compositionSlices} = require(process.argv[1]);
const scale=Number(process.argv[2]);
const surface={top:232,stickyBottom:232,clientHeight:685,scrollHeight:1306,scale};
const tiles=[0,621].map(scrollTop=>({scrollTop,height:Math.round(917*scale)}));
const plan=compositionSlices(surface,tiles);
const expectedHeight=Math.round(1538*scale);
if(plan.canvasHeight!==expectedHeight) throw new Error('Incorrect document height');
let covered=0;
plan.slices.forEach((slice,i)=>{
  if(slice.destinationY!==covered) throw new Error('Gap or overwritten pixels');
  if(slice.sourceY<0 || slice.sourceY+slice.height>Math.round(917*scale))
    throw new Error('Source rectangle exceeds scroll container');
  if(i>0 && slice.sourceY<Math.ceil(232*scale)) throw new Error('Sticky chrome included');
  covered+=slice.height;
});
if(covered!==expectedHeight) throw new Error('Missing physical document pixels');
console.log(JSON.stringify({height:plan.canvasHeight,covered,tiles:plan.slices.length}));
"""
    result = subprocess.run(
        ["node", "-e", script, str(COMPOSITOR), str(scale)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout)
    assert proof == {
        "height": int(1538 * scale + 0.5),
        "covered": int(1538 * scale + 0.5),
        "tiles": 2,
    }


def test_composition_keeps_zero_height_final_tile_at_fractional_scroll_limit():
    """Last maxScrollTop tile may add no rows once the canvas is already covered."""
    script = r"""
const {compositionSlices} = require(process.argv[1]);
const surface={top:232,stickyBottom:232,clientHeight:683.875,scrollHeight:1924,scale:1,
  maxScrollTop:1240.125};
const offsets=[0,619.875,1239.75,1240.125];
const plan=compositionSlices(surface,offsets.map(scrollTop=>({scrollTop,height:916})));
const last=plan.slices.at(-1);
if(plan.slices.length!==offsets.length) throw new Error('Final tile dropped from composition');
if(last.height!==0) throw new Error(`Expected zero-height final slice, got ${last.height}`);
if(plan.canvasHeight!==2156) throw new Error('Incorrect canvas height');
let covered=0;
plan.slices.forEach(slice=>{
  if(slice.destinationY!==covered) throw new Error('Gap or overwritten pixels');
  covered+=slice.height;
});
if(covered!==plan.canvasHeight) throw new Error('Incomplete coverage after zero-height tile');
console.log(JSON.stringify({tiles:plan.slices.length,lastHeight:last.height,covered}));
"""
    result = subprocess.run(
        ["node", "-e", script, str(COMPOSITOR)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "tiles": 4,
        "lastHeight": 0,
        "covered": 2156,
    }


@pytest.mark.parametrize("scale", [1, 2])
@pytest.mark.parametrize("offsets", [[0, 218], [0, 620, 1240, 1418]])
def test_composition_preserves_document_rows_without_toolbar_shadow(scale, offsets):
    """Later tiles must neither replace content with chrome nor omit rows."""
    script = r"""
const {compositionSlices} = require(process.argv[1]);
const scale = Number(process.argv[2]);
const offsets = JSON.parse(process.argv[3]);
const surface = {top:232, stickyBottom:232, clientHeight:684, scrollHeight:684+offsets.at(-1), scale};
const tiles = offsets.map(scrollTop => ({scrollTop, height:916*scale}));
const plan = compositionSlices(surface, tiles);
const rows = [];
plan.slices.forEach((slice, i) => {
  if (rows.length !== slice.destinationY) throw new Error('gap or overwritten rows');
  for (let y=slice.sourceY; y<slice.sourceY+slice.height; y++) {
    rows.push(i>0 && y<264*scale ? -1 : y+offsets[i]*scale);
  }
});
if (rows.length !== (916+offsets.at(-1))*scale) throw new Error('incorrect document height');
rows.forEach((value, y) => {if (value!==y) throw new Error(`corrupted document row ${y}: ${value}`);});
console.log(JSON.stringify({height:plan.canvasHeight,rows:rows.length,first:rows[0],last:rows.at(-1)}));
"""
    result = subprocess.run(
        ["node", "-e", script, str(COMPOSITOR), str(scale), json.dumps(offsets)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    height = (916 + offsets[-1]) * scale
    assert json.loads(result.stdout) == {
        "height": height,
        "rows": height,
        "first": 0,
        "last": height - 1,
    }


def test_incomplete_capture_is_rejected():
    script = r"""
const {compositionSlices} = require(process.argv[1]);
try {
  compositionSlices({top:232,stickyBottom:232,clientHeight:684,scrollHeight:902,scale:1},
    [{scrollTop:0,height:916}]);
} catch(error) {
  if (error.message.includes('incomplete document')) {console.log(JSON.stringify({rejected:true,reason:error.message}));process.exit(0);}
  throw error;
}
throw new Error('Incomplete capture was accepted');
"""
    result = subprocess.run(
        ["node", "-e", script, str(COMPOSITOR)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout)
    assert proof["rejected"] is True
    assert "incomplete document" in proof["reason"]


@pytest.mark.parametrize("scale", [1, 2])
def test_composition_excludes_pixels_below_scroll_container(scale):
    script = r"""
const {compositionSlices} = require(process.argv[1]);
const scale = Number(process.argv[2]);
const offsets = [0,536,1072,1200];
const surface = {top:232,stickyBottom:232,clientHeight:600,scrollHeight:1800,scale};
const plan = compositionSlices(surface, offsets.map(scrollTop=>({scrollTop,height:916*scale})));
const rows = [];
plan.slices.forEach((slice,i)=>{
  for(let y=slice.sourceY;y<slice.sourceY+slice.height;y++) {
    rows.push(y>=832*scale || (i>0 && y<264*scale) ? -1 : y+offsets[i]*scale);
  }
});
if(rows.length!==2032*scale) throw new Error('Incomplete dashboard');
rows.forEach((value,y)=>{if(value!==y) throw new Error(`Background or shadow replaced row ${y}`);});
console.log(JSON.stringify({height:plan.canvasHeight,rows:rows.length,first:rows[0],last:rows.at(-1)}));
"""
    result = subprocess.run(
        ["node", "-e", script, str(COMPOSITOR), str(scale)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    height = 2032 * scale
    assert json.loads(result.stdout) == {
        "height": height,
        "rows": height,
        "first": 0,
        "last": height - 1,
    }


@pytest.mark.parametrize("remainder", [1, 2])
@pytest.mark.parametrize("scale", [1, 2])
def test_capture_scrolls_to_last_document_pixel(tmp_path, remainder, scale):
    """Exercise the capture loop with a final one/two-pixel scroll step."""
    script = r"""
const fs = require('node:fs');
const path = require('node:path');
const modulePath = process.argv[1], directory = process.argv[2];
const remainder = Number(process.argv[3]), scale = Number(process.argv[4]);
const surface = {top:232,stickyBottom:232,clientHeight:684,scrollHeight:1304+remainder,scale};
const native = require(path.join(path.dirname(modulePath),'native_browser_zoom.cjs'));
native.capturePageScreenshot = async (_page,options)=>{
  const bytes=Buffer.from('synthetic viewport');
  fs.writeFileSync(options.path,bytes);
  return bytes;
};
const {captureScrollSurface} = require(modulePath);
let scrollTop=0;
const page = {
  evaluate: async (fn,arg)=>{
    const code=fn.toString();
    if(code.includes('const candidates')) return surface;
    if(code.includes('el.scrollTop=y')) {
      scrollTop=Math.min(arg,surface.scrollHeight-surface.clientHeight);
      return scrollTop;
    }
    if(code.includes('delete el.dataset')) {scrollTop=0;return;}
    if(code.includes('getBoundingClientRect')) return [];
    return scrollTop;
  },
  waitForTimeout: async ()=>{},
  context: ()=>({newPage: async ()=>({
    evaluate: async ()=>Buffer.from('synthetic composite').toString('base64'),
    close: async ()=>{},
  })}),
};
captureScrollSurface(page,{
  filePath:path.join(directory,'dashboard.png'), timeout:1000,
  pngEvidence:()=>({width:584*scale,height:916*scale}), measure:async()=>({}),
}).then(result=>{
  const positions=result.tiles.map(tile=>tile.scrollTop);
  if(JSON.stringify(positions)!==JSON.stringify([0,620,620+remainder]))
    throw new Error(`Missing final scroll position: ${positions}`);
  if(result.composition.canvasHeight!==(1536+remainder)*scale)
    throw new Error('Incorrect composite height');
  console.log(JSON.stringify({positions,height:result.composition.canvasHeight}));
}).catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(COMPOSITOR),
            str(tmp_path),
            str(remainder),
            str(scale),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "positions": [0, 620, 620 + remainder],
        "height": (1536 + remainder) * scale,
    }


@pytest.mark.parametrize("truncate", [False, True])
def test_tall_surface_uses_one_band_per_viewport(
    tmp_path: Path, truncate: bool
) -> None:
    """Check overlap, final row, the PNG stream and propagation of short bands."""
    import zlib

    from scripts.ops.observability.grafana.capture_provenance import (
        png_structure_errors,
    )

    script = r"""
const assert = require('node:assert/strict'), fs = require('node:fs');
const path = require('node:path'), zlib = require('node:zlib');
const [modulePath, output, truncate] = process.argv.slice(1);
const {captureScrollSurface} = require(modulePath);
const surface = {top:0,stickyBottom:0,clientHeight:228,scrollHeight:21269,scale:2};
const native = require(path.join(path.dirname(modulePath),'native_browser_zoom.cjs'));
let scrollTop=0, reads=0, closed=false;
native.capturePageScreenshot = async (_page, options) => {
  const tile=Buffer.from(String(2 * scrollTop));
  fs.writeFileSync(options.path, tile);
  return tile;
};
const compositor = {
  evaluate: async (_fn, band) => {
    assert.deepEqual(Object.keys(band).sort(), ['height','image','sourceY','width']);
    assert(band.height <= 456 && band.sourceY + band.height <= 456);
    const first = Number(Buffer.from(band.image,'base64')) + band.sourceY;
    const rows = Buffer.alloc(5 * band.height);
    for (let y=0; y<band.height; y++) rows.writeUInt32BE(first+y, y*5+1);
    reads++;
    const bytes = truncate === 'yes' && reads === 2 ? rows.subarray(1) : rows;
    return zlib.deflateSync(bytes).toString('base64');
  },
  close: async () => {closed=true;},
};
const page = {
  evaluate: async (fn,arg) => {
    const code=fn.toString();
    if (code.includes('const candidates')) return surface;
    if (code.includes('el.scrollTop=y')) {
      scrollTop=Math.min(arg,surface.scrollHeight-surface.clientHeight);
    }
    if (code.includes('getBoundingClientRect')) return [];
    return scrollTop;
  },
  waitForTimeout:async()=>{},
  context:()=>({newPage:async()=>compositor}),
};
(async()=>{
  const result=captureScrollSurface(page,{filePath:output,timeout:2000,
    pngEvidence:()=>({width:1,height:456}),measure:async()=>({})});
  if (truncate === 'yes') {
    await assert.rejects(result,/Incomplete scroll band/);
    assert(!fs.existsSync(output));
  } else {
    assert.equal((await result).tiles.length,125);
    assert.equal(reads,125);
  }
  assert(closed);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    target = tmp_path / "tall.png"
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(COMPOSITOR),
            str(target),
            "yes" if truncate else "no",
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    if truncate:
        assert not target.exists()
        return
    png = target.read_bytes()
    assert png_structure_errors(png) == []
    assert int.from_bytes(png[16:20], "big") == 1
    assert int.from_bytes(png[20:24], "big") == 42538
    data = bytearray()
    offset = 8
    while offset < len(png):
        size = int.from_bytes(png[offset : offset + 4], "big")
        if png[offset + 4 : offset + 8] == b"IDAT":
            data.extend(png[offset + 8 : offset + 8 + size])
        offset += 12 + size
    assert zlib.decompress(data) == b"".join(i.to_bytes(5, "big") for i in range(42538))


@pytest.mark.parametrize("shift", [-10, 0, 12])
def test_tall_panel_remeasures_toolbar_without_laying_out_cells(tmp_path, shift):
    """Both pre-scroll and post-paint geometry matter, including on failure."""
    script = r"""
const fs = require('node:fs'), path = require('node:path');
const {captureTallPanel} = require(process.argv[1]);
const dest = process.argv[2], shift = Number(process.argv[3]);
global.innerHeight = 400;
global.innerWidth = 800;
global.requestAnimationFrame = cb => setImmediate(cb);
global.getComputedStyle = node => node;
const clips = [];
const toolbar = position => ({
  position, getBoundingClientRect: () => ({
    top: 20, bottom: 70 + (parent.scrollTop > 0 ? shift : 0), width: 800,
  }),
});
const cell = {
  position: 'relative',
  getBoundingClientRect() {throw Error('Measured a non-positioned cell');},
};
const header = {...cell, position: 'sticky'};
const parent = {
  dataset: {}, scrollTop: 0, scrollLeft: 7, clientHeight: 380, scrollHeight: 900,
  overflowY: 'auto',
  getBoundingClientRect: () => ({top: 20, bottom: 400}),
  querySelectorAll: () => [
    panel, cell, header, toolbar(clips.length ? 'fixed' : 'sticky'),
    {position:'fixed', getBoundingClientRect: () => ({width:400, top:10, bottom:350})},
  ],
};
const panel = {
  parentElement: parent, contains: node => node === header,
  getBoundingClientRect: () => ({
    x: 4, width: 700, top: 100 - parent.scrollTop,
    bottom: 720 - parent.scrollTop, height: 620,
  }),
};
global.document = {querySelector: () => parent};
const element = {evaluate: async (fn, arg) => fn(panel, arg)};
const page = {
  evaluate: async (fn, arg) => fn(arg),
  context: () => ({newPage: async () => ({
    evaluate: async (_, {images}) => images[0], close: async () => {},
  })}),
};
async function capture(_, options) {
  clips.push(options.clip);
  const b = Buffer.alloc(24);
  b.writeUInt32BE(options.clip.width, 16);
  b.writeUInt32BE(options.clip.height, 20);
  fs.writeFileSync(options.path, b);
  return b;
}
(async () => {
  const options = {path:path.join(dest,'panel.png')};
  let outcome;
  try {
    const result = await captureTallPanel(page, element, options, capture);
    outcome = result.viewportTiles.map(t => [t.offset, t.cssHeight]);
  } catch (error) {
    if (!error.message.includes('coverage has a gap')) throw error;
    outcome = 'gap';
  }
  if (parent.scrollTop || parent.scrollLeft !== 7 || 'bioetlPanelScroll' in parent.dataset)
    throw Error('Scroll state leaked');
  console.log(JSON.stringify({outcome, top: clips.map(c => c.y)}));
})();
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(COMPOSITOR.with_name("capture_tall_panel.cjs")),
            str(tmp_path),
            str(shift),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    expected = (
        {"outcome": "gap", "top": []}
        if shift > 0
        else {"outcome": [[0, 330], [329, 291]], "top": [70, 70 + shift]}
    )
    assert json.loads(result.stdout) == expected


def test_tall_table_compositor_lifetime(tmp_path: Path) -> None:
    """Each table pass owns at most one blank page, even on failed composition."""
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {captureTallPanel, withTableCompositor} = require(process.argv[1]);
const file = process.argv[2];
const counts = {opened:0, closed:0, focused:0, composed:0, captures:0};
const parent = {scrollTop:0, scrollLeft:0, dataset:{}};
global.document = {scrollingElement:parent, querySelector:()=>parent};
global.requestAnimationFrame = cb => setImmediate(cb);
let fail = false;
const page = {
  nativeZoomEvidence:{actualFactor:2},
  evaluate: async (fn,arg) => fn(arg),
  bringToFront: async () => {counts.focused++;},
  context: () => ({newPage: async () => {
    counts.opened++;
    return {
      evaluate: async (_, {images}) => {
        counts.composed++;
        if (fail) throw Error('composition failed');
        return images[0];
      },
      close: async () => {counts.closed++;},
    };
  }}),
};
const element = {
  evaluate: async (fn,arg) => {
    if (arg === undefined) return fn({parentElement: null});
    if (arg !== null) return;
    return {x:1, y:1, width:10, height:10, totalHeight:10, offset:0};
  },
};
const capture = async (_, options) => {
  const bytes = Buffer.alloc(24, ++counts.captures);
  bytes.writeUInt32BE(20, 16);
  bytes.writeUInt32BE(20, 20);
  fs.writeFileSync(options.path, bytes);
  return bytes;
};
const shot = () => captureTallPanel(page, element, {path:file}, capture);
(async () => {
  await withTableCompositor(page, async () => {});
  assert.equal(counts.opened,0);
  await withTableCompositor(page, async () => {
    const first=await shot(), second=await shot();
    assert.notEqual(first[0], second[0]);
    assert.equal(counts.opened,1);
    assert.equal(counts.closed,0);
    await assert.rejects(withTableCompositor(page, shot),/already active/);
  });
  assert.equal(counts.closed,1);
  fail=true;
  await assert.rejects(withTableCompositor(page,shot),/composition failed/);
  assert.equal(counts.closed,2);
  fail=false;
  await withTableCompositor(page,shot);
  assert.deepEqual(counts,{opened:3,closed:3,focused:3,composed:4,captures:4});
  await shot();
  assert.equal(counts.opened,4);
  assert.equal(counts.closed,4);
})();
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(COMPOSITOR.with_name("capture_tall_panel.cjs")),
            str(tmp_path / "panel.png"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr


def test_manifest_streams_tiles_without_losing_browser_evidence(tmp_path: Path) -> None:
    """Bound JSON writes by tile size, even on a failed multi-dashboard render."""
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
process.env.GRAFANA_SCREENSHOT_OUTPUT_DIR = process.argv[2];
const {writeManifest} = require(process.argv[1]);
const label = 'a,"\n\u2603\\'.repeat(1024);
const {compactTileEvidence} = require(path.join(path.dirname(process.argv[1]),'capture_scroll_surface.cjs'));
const source = Array.from({length:125}, (_, index) => ({
  index, omitted:undefined, evidence:{
    terminal:{status:'ok'}, typography:{violations:[]}, text:{pairs:[{label,index}]},
    graphics:index % 2 ? [] : [{ratio:4.51}], canvas:index === 5 ? null : [{pixelData:label}],
    terminalAfter:{status:index === 124 ? 'error' : 'ok'},
  },
}));
const tiles = source.map(tile => ({...tile, evidence:compactTileEvidence(tile.evidence)}));
assert.equal(tiles[0].evidence.terminal, source[0].evidence.terminal);
assert.equal(tiles[0].evidence.typography, source[0].evidence.typography);
assert.equal(tiles.at(-1).evidence.terminalAfter.status, 'error');
for (const key of ['text','graphics','canvas']) {
  assert.notEqual(tiles[0].evidence[key], source[0].evidence[key]);
}
const dashboards = [
  {uid:'small', scrollCapture:null, terminalStateValidation:{status:'ok'}},
  {uid:'empty', scrollCapture:{tiles:[]}},
  {uid:'unstarted'},
  {uid:'large', scrollCapture:{surface:{overlap:4},tiles},renderStatus:'error',
   error:'insufficient coverage', tablePagination:[{pages:[1,2]}]},
];
const original = fs.promises.writeFile;
let largest = 0;
fs.promises.writeFile = (name, source, ...args) => {
  assert.notEqual(typeof source, 'string', 'the entire manifest is one string');
  async function* measure() {
    for await (const part of source) {
      largest = Math.max(largest, Buffer.byteLength(part));
      yield part;
    }
  }
  return original(name, measure(), ...args);
};
(async () => {
  await writeManifest(dashboards);
  const result = JSON.parse(fs.readFileSync(path.join(process.argv[2], 'render-manifest.json')));
  assert.deepEqual(result.dashboards, JSON.parse(JSON.stringify(dashboards)));
  assert.deepEqual(result.dashboards.at(-1).scrollCapture.tiles, JSON.parse(JSON.stringify(source)));
  assert.equal(result.terminal_state_validation.status,'error');
  assert.equal(result.terminal_state_validation.dashboards.small,'ok');
  assert.ok(largest > 0 && largest < 2 * Buffer.byteLength(JSON.stringify(tiles[0])));
})();
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(COMPOSITOR.with_name("rerender_grafana_screenshots.cjs")),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
