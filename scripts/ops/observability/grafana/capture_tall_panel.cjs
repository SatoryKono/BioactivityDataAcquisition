/** Preserve native-zoom panel pixels by capturing tall panels in visible pieces. */
const fs=require('node:fs');
const crypto=require('node:crypto');

// Reuse only the blank tab, never pixels or canvas state. Each capture
// evaluates a new composition using the images it just wrote.
const tableSessions = new WeakMap();

async function withTableCompositor(page, capture) {
  if (!page.nativeZoomEvidence) return capture();
  if (tableSessions.has(page)) throw new Error('Table capture already active on this page');
  const session = {};
  tableSessions.set(page, session);
  try {
    return await capture();
  } finally {
    tableSessions.delete(page);
    await session.compositor?.close();
  }
}

async function openCompositor(page, session) {
  if (!session) return page.context().newPage();
  if (!session.compositor) {
    session.compositor = await page.context().newPage();
    // Keep scroll painting and keyboard pagination on the dashboard tab.
    await page.bringToFront();
  }
  return session.compositor;
}

// Runs in the browser. Re-read the sticky edge after every scroll because
// Grafana can mount or move a toolbar between tiles. Measuring the rectangles
// of thousands of ordinary table cells and chart elements forces layout.
function measurePanelTile(el, target) {
  const parent = document.querySelector('[data-bioetl-panel-scroll]');
  const p = parent.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  let top = Math.max(0, p.top);
  for (const node of parent.querySelectorAll('*')) {
    if (node === el || el.contains(node)) continue;
    const position = getComputedStyle(node).position;
    if (position !== 'sticky' && position !== 'fixed') continue;
    const box = node.getBoundingClientRect();
    if (box.top >= 0 && box.top < innerHeight / 2 && box.width > innerWidth / 2) {
      top = Math.max(top, box.bottom);
    }
  }
  if (target !== null) {
    parent.scrollTop += r.top - top + target;
    return;
  }
  const y = Math.max(top, r.top);
  const bottom = Math.min(innerHeight, p.bottom, r.bottom);
  return {x: r.x, y, width: r.width, height: bottom - y, offset: y - r.top, totalHeight: r.height};
}

async function captureTallPanel(page,element,options,capture) {
  const state=await element.evaluate(el=>{
    let parent=el.parentElement;
    while(parent && !(parent.scrollHeight>parent.clientHeight+2 && /auto|scroll/.test(getComputedStyle(parent).overflowY)))parent=parent.parentElement;
    parent ||= document.scrollingElement;
    parent.dataset.bioetlPanelScroll='true';
    return {top:parent.scrollTop,left:parent.scrollLeft};
  });
  const tiles=[];
  async function part(target) {
    if(tiles.length>=100)throw new Error('Panel viewport capture exceeded 100 tiles');
    await element.evaluate(measurePanelTile, target);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const geometry = await element.evaluate(measurePanelTile, null);
    if(geometry.height<=0 || geometry.x<0)throw new Error('Panel tile is not visible');
    const covered=tiles.length ? tiles.at(-1).offset+tiles.at(-1).cssHeight:0;
    if(geometry.offset>covered+2 || geometry.offset+geometry.height<=covered)throw new Error('Panel tile coverage has a gap or made no progress');
    const clip={x:geometry.x,y:geometry.y,width:geometry.width,height:geometry.height};
    const file=options.path.replace(/\.png$/,`-viewport-${tiles.length+1}.png`);
    const bytes=await capture(page,{...options,path:file,clip});
    tiles.push({file,offset:geometry.offset,cssHeight:geometry.height,cssWidth:geometry.width,
      width:bytes.readUInt32BE(16),height:bytes.readUInt32BE(20),sha256:crypto.createHash('sha256').update(bytes).digest('hex'),bytes:bytes.length});
    if(geometry.offset+geometry.height<geometry.totalHeight-1)await part(geometry.offset+geometry.height-1);
  }
  try {await part(0);}
  finally {
    await page.evaluate(state=>{
      const parent=document.querySelector('[data-bioetl-panel-scroll]');
      parent.scrollTop=state.top;parent.scrollLeft=state.left;delete parent.dataset.bioetlPanelScroll;
    },state);
  }
  const images=await Promise.all(tiles.map(tile=>fs.promises.readFile(tile.file).then(b=>b.toString('base64'))));
  const session = tableSessions.get(page);
  const compositor = await openCompositor(page, session);
  try {
    const data=await compositor.evaluate(async({tiles,images})=>{
      const scale=tiles[0].width/tiles[0].cssWidth;
      const canvas=document.createElement('canvas');canvas.width=tiles[0].width;
      canvas.height=Math.round((tiles.at(-1).offset+tiles.at(-1).cssHeight)*scale);
      const context=canvas.getContext('2d');
      const loaded=await Promise.all(images.map(async src=>{const image=new Image();image.src='data:image/png;base64,'+src;await image.decode();return image;}));
      loaded.forEach((image,i)=>context.drawImage(image,0,Math.round(tiles[i].offset*scale)));
      return canvas.toDataURL('image/png').split(',')[1];
    },{tiles,images});
    const bytes=Buffer.from(data,'base64');await fs.promises.writeFile(options.path,bytes);
    bytes.viewportTiles=tiles;return bytes;
  } finally {
    if (!session) await compositor.close();
  }
}
module.exports={captureTallPanel, withTableCompositor};
