/** Capture a scrolling dashboard without changing its layout viewport. */
const fs = require('node:fs');
const path = require('node:path');
const {deflateSync, inflateSync} = require('node:zlib');

// Preserve the exact JSON sample but release the browser's object graph while
// the remaining tiles and table pages are captured. Each read is independent.
function measurementReader(sample) {
  // Copy out of zlib's allocation so a small sample cannot pin a full chunk.
  const bytes = Uint8Array.from(deflateSync(JSON.stringify(sample), {level: 1}));
  return () => JSON.parse(inflateSync(bytes).toString('utf8'));
}

function compactTileEvidence(evidence) {
  const snapshot = {...evidence};
  // Readiness and typography checks still need direct access before the
  // manifest is written. Only the bulky, write-once measurements are packed.
  for (const key of ['text', 'graphics', 'canvas']) {
    if (snapshot[key] != null) {
      Object.defineProperty(snapshot, key, {enumerable: true, get: measurementReader(snapshot[key])});
    }
  }
  return snapshot;
}

function visiblePanelGeometryFromDom() {
  return [...document.querySelectorAll('[data-viz-panel-key]')].flatMap(el => {
    const r = el.getBoundingClientRect();
    if (r.bottom <= 0 || r.top >= innerHeight || !r.width || !r.height) return [];
    return [{panel: el.dataset.vizPanelKey, bbox: {x:r.x,y:r.y,width:r.width,height:r.height},
      clientWidth:el.clientWidth,scrollWidth:el.scrollWidth,clientHeight:el.clientHeight,scrollHeight:el.scrollHeight}];
  });
}

function tileIsStable(evidence, scrollTop, scrollAfter, verify) {
  if (scrollTop !== scrollAfter) return false;
  if (!verify) return true;
  const ids = terminal => terminal.panelStates.map(panel => panel.id).sort((a,b)=>a-b);
  return JSON.stringify(ids(evidence.terminal)) === JSON.stringify(ids(evidence.terminalAfter));
}

async function captureStableTile(page, {tileDir, index, timeout, measure, verify, pngEvidence}) {
  const deadline = Date.now() + timeout;
  const rejected = [];
  let attempt = 0;
  while (Date.now() < deadline) {
    const evidence = await measure();
    const panels = await page.evaluate(visiblePanelGeometryFromDom);
    const file = path.join(tileDir, `${String(index).padStart(3,'0')}-${attempt}.png`);
    const scrollTop = await page.evaluate(() => document.querySelector('[data-bioetl-capture-scroll]').scrollTop);
    const bytes = await require('./native_browser_zoom.cjs').capturePageScreenshot(page,
      {path:file,timeout,animations:'disabled',caret:'hide'});
    if (verify) evidence.terminalAfter = await verify();
    const scrollAfter = await page.evaluate(() => document.querySelector('[data-bioetl-capture-scroll]').scrollTop);
    const result = {file, ...pngEvidence(bytes), panels, evidence: compactTileEvidence(evidence), scrollTop};
    if (tileIsStable(evidence, scrollTop, scrollAfter, verify)) {
      return {...result, rejected};
    }
    rejected.push({...result, reason:'visible panel set changed across capture'});
    await fs.promises.writeFile(path.join(tileDir, `${index}-rejected.json`), JSON.stringify(rejected));
    attempt++;
  }
  throw new Error('Visible panel set did not stabilize within the capture timeout');
}

function compositionSlices(surface, tiles) {
  const canvasHeight = Math.round((surface.top + surface.scrollHeight) * surface.scale);
  let covered = 0;
  const slices = tiles.map((tile, index) => {
    // A scroll container can end above the screenshot's lower edge. Never
    // retain the footer/background below it as if it were dashboard content.
    const sourceBottom = Math.min(tile.height, Math.round((surface.top + surface.clientHeight) * surface.scale));
    // Quantize absolute document boundaries, then derive the source rectangle
    // from its bottom edge. Independently rounding the scroll offset can lose
    // a physical pixel at fractional browser zoom (for example 125%).
    const destinationBottom = Math.min(canvasHeight,
      Math.round((surface.top + tile.scrollTop + surface.clientHeight) * surface.scale));
    const height = destinationBottom - covered;
    // A final tile at the fractional maxScrollTop can add no new rows once the
    // previous tile already covered canvasHeight. Keep it in the tile list /
    // manifest, but do not treat it as a composition error.
    if (height < 0 || (height === 0 && covered !== canvasHeight)) {
      throw new Error('Scroll tile adds no document pixels');
    }
    const sourceY = sourceBottom - height;
    const minimum = index === 0 ? 0 : Math.ceil(surface.stickyBottom * surface.scale);
    if (height > 0 && (sourceY < minimum || sourceY >= sourceBottom)) {
      throw new Error('Scroll tiles cannot cover the document without sticky chrome or a gap');
    }
    const slice = {sourceY, destinationY: covered, height};
    covered += height;
    return slice;
  });
  if (covered !== canvasHeight) throw new Error('Scroll tiles leave an incomplete document');
  return {canvasHeight, slices};
}

// The full Incident surface can be taller than a browser canvas and its
// decoded tiles, canvas backing store and encoded copy can coexist. Keep the
// small compositor for ordinary captures. For tall surfaces, decode only one
// viewport at a time and feed the selected rows to a single PNG zlib stream.
function pngChunk(type, payload) {
  const chunk = Buffer.alloc(12 + payload.length);
  chunk.writeUInt32BE(payload.length, 0);
  chunk.write(type, 4, 4, 'ascii');
  payload.copy(chunk, 8);
  const crc = require('node:zlib').crc32(chunk.subarray(4, -4));
  chunk.writeUInt32BE(crc, chunk.length - 4);
  return chunk;
}

async function readScrollBand({image, width, sourceY, height}) {
  const encoded = Uint8Array.from(atob(image), char => char.codePointAt(0));
  const img = await createImageBitmap(new Blob([encoded], {type: 'image/png'}));
  const canvas = document.createElement('canvas');
  try {
    if (img.width !== width || sourceY + height > img.height) {
      throw new Error('Scroll tile dimensions differ from capture geometry');
    }
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d', {willReadFrequently: true});
    context.drawImage(img, 0, sourceY, width, height, 0, 0, width, height);
    const pixels = context.getImageData(0, 0, width, height).data;
    const stride = width * 4;
    // Each RGBA scanline starts with the PNG filter byte zero (None).
    const rows = new Uint8Array((stride + 1) * height);
    for (let y = 0; y < height; y++) {
      rows.set(pixels.subarray(y * stride, (y + 1) * stride), y * (stride + 1) + 1);
    }
    // Bound the Playwright transfer even for high-resolution viewports.
    const stream = new Blob([rows]).stream().pipeThrough(new CompressionStream('deflate'));
    const blob = await new Response(stream).blob();
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = () => reject(new Error('Unable to read scroll band', {cause: reader.error}));
      reader.readAsDataURL(blob);
    });
  } finally {
    canvas.width = 0;
    img.close();
  }
}

async function composeScrollBands(compositor, filePath, tiles, composition) {
  const {createDeflate, inflateSync} = require('node:zlib');
  const {pipeline} = require('node:stream/promises');
  const width = tiles[0].width;
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(composition.canvasHeight, 4);
  header[8] = 8; // bits per channel
  header[9] = 6; // truecolour with alpha
  const png = [Buffer.from('89504e470d0a1a0a', 'hex'), pngChunk('IHDR', header)];

  async function* scanlines() {
    let written = 0;
    for (const [i, slice] of composition.slices.entries()) {
      const {sourceY, destinationY, height} = slice;
      if (destinationY !== written) throw new Error('Non-contiguous scroll band');
      if (!height) continue;
      const file = path.join(path.dirname(filePath), tiles[i].file);
      const image = await fs.promises.readFile(file, 'base64');
      const band = await compositor.evaluate(readScrollBand, {image, width, sourceY, height});
      const length = (width * 4 + 1) * height;
      const rows = inflateSync(Buffer.from(band, 'base64'), {maxOutputLength: length});
      if (rows.length !== length) throw new Error('Incomplete scroll band');
      yield rows;
      written += height;
    }
    if (written !== composition.canvasHeight) throw new Error('Incomplete scroll surface');
  }

  await pipeline(scanlines, createDeflate(), async chunks => {
    for await (const bytes of chunks) png.push(pngChunk('IDAT', bytes));
  });
  png.push(pngChunk('IEND', Buffer.alloc(0)));
  await fs.promises.writeFile(filePath, Buffer.concat(png));
}

async function composeScrollCanvas(compositor, filePath, tiles, composition) {
  // DOM, accessibility and terminal evidence belongs in the manifest. Passing
  // it through Playwright again can dwarf the PNGs on fully expanded boards.
  const width = tiles[0].width;
  const images = [];
  for (const tile of tiles) {
    images.push(await fs.promises.readFile(path.join(path.dirname(filePath), tile.file), 'base64'));
  }
  const png = await compositor.evaluate(async ({composition, width, images}) => {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = composition.canvasHeight;
    const context = canvas.getContext('2d');
    for (let i = 0; i < images.length; i++) {
      const {sourceY, destinationY, height} = composition.slices[i];
      if (height === 0) continue;
      const img = new Image();
      img.src = 'data:image/png;base64,' + images[i];
      await img.decode();
      if (img.width !== width || sourceY + height > img.height) {
        throw new Error('Scroll tile dimensions differ from capture geometry');
      }
      context.drawImage(img, 0, sourceY, width, height, 0, destinationY, width, height);
      img.removeAttribute('src');
    }
    const result = canvas.toDataURL('image/png');
    if (!result.startsWith('data:image/png;base64,')) {
      throw new Error('Browser could not encode the complete scroll surface');
    }
    return result.split(',')[1];
  }, {composition, width, images});
  await fs.promises.writeFile(filePath,Buffer.from(png,'base64'));
}

async function captureScrollSurface(page, {filePath, timeout, pngEvidence, measure, verify}) {
  const surface = await page.evaluate(() => {
    const candidates = [...document.querySelectorAll('*')].filter(el => {
      const r=el.getBoundingClientRect();
      return r.width>0 && r.height>0 && el.clientHeight<=innerHeight+2 && el.scrollHeight>el.clientHeight+2
        && el.querySelectorAll('[data-viz-panel-key]').length>1;
    }).sort((a,b)=>b.querySelectorAll('[data-viz-panel-key]').length-a.querySelectorAll('[data-viz-panel-key]').length);
    let el=candidates.find(candidate=>{
      const before=candidate.scrollTop;candidate.scrollTop=1;
      const scrollable=candidate.scrollTop>0;candidate.scrollTop=before;
      return scrollable;
    });
    if (!el) {
      // A short dashboard can fit completely in the requested viewport.
      // Accept that case only when every mounted panel is inside the frame.
      const panels = [...document.querySelectorAll('[data-viz-panel-key]')];
      const fits = panels.length > 0 && panels.every(panel => {
        const box = panel.getBoundingClientRect();
        return box.width > 0 && box.height > 0 && box.top >= 0 && box.bottom <= innerHeight + 2;
      });
      if (!fits) throw new Error('No programmatically scrollable dashboard container');
      el = document.scrollingElement;
    }
    el.dataset.bioetlCaptureScroll='true';
    // CSSOM clientHeight is integral, while the reachable scrollTop can be
    // fractional. Measure the actual range before resetting to the first tile.
    el.scrollTop=el.scrollHeight;
    const maxScrollTop=el.scrollTop;
    el.scrollTop=0;
    const r=el.getBoundingClientRect();
    const stickyBottom = [...el.querySelectorAll('*')].reduce((bottom,node)=>{
      const style=getComputedStyle(node),box=node.getBoundingClientRect();
      return ['sticky','fixed'].includes(style.position) && box.top>=0 && box.top<innerHeight/2 && box.width>innerWidth/2
        ? Math.max(bottom,Math.min(box.bottom,innerHeight/2)) : bottom;
    },Math.max(0,r.top));
    return {top:Math.max(0,r.top),stickyBottom,
      clientHeight:Math.min(el.scrollHeight-maxScrollTop,innerHeight-Math.max(0,r.top)),
      scrollHeight:el.scrollHeight,maxScrollTop,elementClientHeight:el.clientHeight,
      layoutViewport:{width:innerWidth,height:innerHeight},scale:devicePixelRatio};
  });
  if (!Number.isFinite(surface.clientHeight) || surface.clientHeight<=0) throw new Error('No measurable dashboard scroll surface');
  const tileDir=filePath.replace(/\.png$/,'-tiles');
  await fs.promises.mkdir(tileDir,{recursive:true});
  await fs.promises.writeFile(path.join(tileDir,'surface.json'),JSON.stringify(surface,null,2));
  const tiles=[];
  let previous=-1;
  const visibleHeight=surface.clientHeight-(surface.stickyBottom-surface.top);
  if(!Number.isFinite(visibleHeight) || visibleHeight<=0)throw new Error('Sticky chrome covers scroll surface');
  // Keep toolbar shadows inside the overlap rather than copying them over content.
  const overlap=Math.min(64,Math.floor(visibleHeight/4));
  let target=0;
  for (;;) {
    let actual=await page.evaluate(async y=>{
      const el=document.querySelector('[data-bioetl-capture-scroll]');
      el.scrollTop=y;
      // Let scroll listeners and virtualized rows paint before checking the
      // panels. The bounded terminal checks still guard both sides of each PNG.
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      return el.scrollTop;
    },target);
    if(actual<=previous)throw new Error(`Dashboard scroll capture stalled at ${actual}; surface=${JSON.stringify(surface)}`);
    previous=actual;
    const tile = await captureStableTile(page, {tileDir,index:tiles.length,timeout,measure,verify,pngEvidence});
    actual = tile.scrollTop;
    tiles.push({...tile,file:path.relative(path.dirname(filePath),tile.file)});
    if(actual+surface.clientHeight>=surface.scrollHeight)break;
    const next=Math.min(actual+visibleHeight-overlap,
      surface.maxScrollTop ?? surface.scrollHeight-surface.clientHeight);
    if(next<=actual)throw new Error('Dashboard scroll capture made no progress');
    target=next;
  }
  const composition=compositionSlices(surface,tiles);
  const compositor = await page.context().newPage();
  try {
    // Limit a single RGBA canvas to 64 MiB, including narrow, tall captures.
    const height = composition.canvasHeight;
    const compose = height > 16384 || height * tiles[0].width > 16 * 1024 * 1024
      ? composeScrollBands
      : composeScrollCanvas;
    await compose(compositor, filePath, tiles, composition);
  } finally {
    await compositor.close();
  }
  await page.evaluate(()=>{
    const el=document.querySelector('[data-bioetl-capture-scroll]');el.scrollTop=0;delete el.dataset.bioetlCaptureScroll;
  });
  return {method:'overlapping vertical tiles; each document row copied once; original tiles retained',surface,overlap,composition,tiles};
}
module.exports={captureScrollSurface,compactTileEvidence,compositionSlices};
