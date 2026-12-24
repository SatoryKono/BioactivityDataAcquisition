/** Preserve native-zoom panel pixels by capturing tall panels in visible pieces. */
const fs=require('node:fs');
const crypto=require('node:crypto');

async function installTallPanelHelpers(page) {
  await page.evaluate(()=>{
    if(window.__bioetlTallPanel)return;
    const resolvePanelScrollParent=el=>{
      let parent=el.parentElement;
      while(parent && !(parent.scrollHeight>parent.clientHeight+2 && /auto|scroll/.test(getComputedStyle(parent).overflowY)))parent=parent.parentElement;
      const root=document.scrollingElement||document.documentElement;
      // Grafana can mark BODY overflow:auto while the document actually scrolls on HTML.
      if((!parent || parent===document.body) && root && root!==parent && root.scrollHeight>root.clientHeight+2)parent=root;
      return parent||root;
    };
    const topChromeBottom=(parent,panel,viewportTop)=>[...parent.querySelectorAll('*')].reduce((edge,node)=>{
      if(node===panel || panel.contains(node))return edge;
      const box=node.getBoundingClientRect(),style=getComputedStyle(node);
      // Only chrome pinned to the top edge. A sticky footer can enter the upper
      // half after the root scroll box shifts and must not collapse the tile.
      return ['sticky','fixed'].includes(style.position) && box.top<=1 && box.bottom>box.top && box.width>innerWidth/2 ? Math.max(edge,box.bottom):edge;
    },viewportTop);
    const visibleTile=(panel,parent)=>{
      const rect=panel.getBoundingClientRect();
      const root=parent===document.scrollingElement || parent===document.documentElement || parent===document.body;
      const parentBox=parent.getBoundingClientRect();
      const viewportTop=root?0:Math.max(0,parentBox.top);
      const viewportBottom=root?innerHeight:Math.min(innerHeight,parentBox.bottom);
      const top=topChromeBottom(parent,panel,viewportTop);
      const y=Math.max(top,rect.top),bottom=Math.min(viewportBottom,rect.bottom);
      return {x:rect.x,y,width:rect.width,height:bottom-y,offset:y-rect.top,totalHeight:rect.height,chromeBottom:top};
    };
    window.__bioetlTallPanel={resolvePanelScrollParent,visibleTile};
  });
}

async function captureTallPanel(page,element,options,capture) {
  await installTallPanelHelpers(page);
  const state=await element.evaluate(el=>{
    const parent=window.__bioetlTallPanel.resolvePanelScrollParent(el);
    parent.dataset.bioetlPanelScroll='true';
    return {top:parent.scrollTop,left:parent.scrollLeft};
  });
  const tiles=[];
  async function part(target) {
    if(tiles.length>=100)throw new Error('Panel viewport capture exceeded 100 tiles');
    await element.evaluate((el,target)=>{
      const parent=document.querySelector('[data-bioetl-panel-scroll]');
      const rect=el.getBoundingClientRect();
      const tile=window.__bioetlTallPanel.visibleTile(el,parent);
      parent.scrollTop+=rect.top-tile.chromeBottom+target;
    },target);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const geometry=await element.evaluate(el=>{
      const parent=document.querySelector('[data-bioetl-panel-scroll]');
      return window.__bioetlTallPanel.visibleTile(el,parent);
    });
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
  const compositor=await page.context().newPage();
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
  } finally {await compositor.close();}
}
module.exports={captureTallPanel};
