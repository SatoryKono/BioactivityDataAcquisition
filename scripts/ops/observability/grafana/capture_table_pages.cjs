/** Observe every native pagination page; retain full cell text and link targets. */
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const RUN_EXPLORER_UID = 'bioetl-run-explorer-v1';
const RUN_EXPLORER_PANEL_ID = 3010;

// A single browser is shared: each action must finish before the next starts.
const sequential = (items, action) => items.reduce(
  (pending, item) => pending.then(() => action(item)), Promise.resolve());

function tableEvidence(el) {
  // Playwright serializes only this callback. Keep TableNG detection in it.
  const footer = '[data-testid*="tableng footer"]';
  const isFooterCell = cell => cell.querySelector(footer)
    || cell.closest('[role="row"]')?.querySelector(footer);
  const rect = node => {const r=node.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};};
  const comparison = el.querySelector('[data-bioetl-adaptive-table="comparison"] table');
  const grids = [...el.querySelectorAll('[role="grid"],[data-bioetl-adaptive-table="comparison"]')];
  const cells = comparison ? comparison.querySelectorAll('th, td')
    : el.querySelectorAll('[role="cell"], [role="gridcell"], [role="columnheader"]');
  const cellRole = cell => {
    if (!comparison) return cell.getAttribute('role');
    return cell.tagName === 'TH' ? 'columnheader' : 'cell';
  };
  return {
    cells:[...cells].map(cell=>({
      role:cellRole(cell),
      text:cell.textContent,bbox:rect(cell),
      row:comparison ? String(cell.parentElement.rowIndex + 1) : cell.closest('[role="row"]')?.getAttribute('aria-rowindex'),
      column:comparison ? String(cell.cellIndex + 1) : cell.getAttribute('aria-colindex'),
      ...(cell.querySelector('[aria-haspopup="menu"]') ? {catalogMenu:true} : {}),
      ...(isFooterCell(cell) ? {footer:true} : {}),
      clipped:cell.scrollWidth>cell.clientWidth+2 || cell.scrollHeight>cell.clientHeight+2,
      links:[...cell.querySelectorAll('a[href]')].map(a=>({text:a.textContent,href:a.href,title:a.title,tabIndex:a.tabIndex})),
    })),
    scrollers:[...el.querySelectorAll('[role="grid"],.scrollbar-view,[data-testid*="scrollbar viewport"],[data-bioetl-adaptive-table="comparison"]')].map(s=>({
      grid:grids.indexOf(s),bbox:rect(s),clientHeight:s.clientHeight,scrollHeight:s.scrollHeight,clientWidth:s.clientWidth,scrollWidth:s.scrollWidth,
      scrollTop:s.scrollTop,scrollLeft:s.scrollLeft,
    })),
    summary:(/\b\d+\s*[-–]\s*\d+ of \d+ rows\b/).exec(el.innerText)?.[0] || null,
  };
}

class CatalogRowChanged extends Error {}

async function captureObservedTable(page, root, options) {
  try {
    return await captureTableAttempt(page, root, options);
  } catch (error) {
    if (!(error instanceof CatalogRowChanged)) throw error;
    return captureTableAttempt(page, root, options);
  }
}

async function captureTableAttempt(page, root, {file, timeout, observe}) {
  // A virtualized row can be replaced with another node showing the same label.
  const mounted = observe && await root.evaluateHandle(el =>
    [...el.querySelectorAll('[role="row"],[data-bioetl-adaptive-table="comparison"] tr')]);
  try {
    const evidence = await root.evaluate(tableEvidence);
    const before = await observe?.(evidence);
    const bytes = await require('./native_browser_zoom.cjs').captureElementScreenshot(
      page, root, {path:file, animations:'disabled', timeout});
    if (observe) {
      const after = await observe(await root.evaluate(tableEvidence));
      const stillMounted = await mounted.evaluate(rows => rows.every(row => row.isConnected));
      if (!stillMounted || JSON.stringify(before) !== JSON.stringify(after)) {
        throw new CatalogRowChanged('Run Explorer rows changed while taking a screenshot');
      }
    }
    return {evidence, bytes};
  } finally {
    await mounted?.dispose();
  }
}

function mergeInspected(existing, next) {
  const byText = new Map(existing.map(item => [item.text, item]));
  for (const item of next) {
    const prior = byText.get(item.text);
    if (!prior || prior.status === 'CELL_NOT_MOUNTED') byText.set(item.text, item);
  }
  return [...byText.values()];
}

function valueMappingEntries(mapping) {
  if (mapping?.type !== 'value' || typeof mapping.options !== 'object' || !mapping.options) {
    return [];
  }
  return Object.entries(mapping.options)
    .filter(([, cfg]) => cfg && typeof cfg.text === 'string')
    .map(([raw, cfg]) => ({type: 'value', raw, display: cfg.text}));
}

function regexMappingEntry(mapping) {
  const pattern = mapping?.options?.pattern;
  const display = mapping?.options?.result?.text;
  if (mapping?.type !== 'regex' || typeof pattern !== 'string' || typeof display !== 'string') {
    return null;
  }
  return {type: 'regex', pattern, display};
}

function appendMappingList(pairs, list) {
  for (const mapping of list || []) {
    if (!mapping || typeof mapping !== 'object') continue;
    pairs.push(...valueMappingEntries(mapping));
    const regex = regexMappingEntry(mapping);
    if (regex) pairs.push(regex);
  }
}

function collectValueMappings(fieldConfig) {
  const pairs = [];
  appendMappingList(pairs, fieldConfig?.defaults?.mappings);
  for (const override of fieldConfig?.overrides || []) {
    for (const prop of override.properties || []) {
      if (prop?.id === 'mappings') appendMappingList(pairs, prop.value);
    }
  }
  return pairs;
}

function fieldFormatFromProps(properties, fallback = {}) {
  const props = Object.fromEntries(
    (properties || [])
      .filter((prop) => prop && typeof prop.id === 'string')
      .map((prop) => [prop.id, prop.value]),
  );
  const unit = props.unit ?? fallback.unit;
  if (!unit || unit === 'none') return null;
  const decimals = props.decimals ?? fallback.decimals;
  return {
    unit,
    decimals: Number.isInteger(decimals) ? decimals : null,
  };
}

function collectFieldFormats(fieldConfig) {
  const defaults = fieldConfig?.defaults || {};
  const formats = [];
  const seen = new Set();
  const push = (fmt) => {
    if (!fmt) return;
    const key = `${fmt.unit}:${fmt.decimals}`;
    if (seen.has(key)) return;
    seen.add(key);
    formats.push(fmt);
  };
  push(fieldFormatFromProps(
    Object.entries(defaults)
      .filter(([id]) => id === 'unit' || id === 'decimals')
      .map(([id, value]) => ({id, value})),
  ));
  for (const override of fieldConfig?.overrides || []) {
    push(fieldFormatFromProps(override.properties, {
      unit: defaults.unit,
      decimals: defaults.decimals,
    }));
  }
  return formats;
}

function unitDisplayLabel(unit) {
  if (!unit || unit === 'none' || unit === 'short') return null;
  if (unit.startsWith('time:')) return null;
  if (unit.startsWith('suffix:')) return unit.slice('suffix:'.length);
  if (unit.startsWith('prefix:')) return null;
  if (unit === 'percent') return '%';
  return unit;
}

function trimFractionalZeros(fixed) {
  const dot = fixed.indexOf('.');
  if (dot < 0) return fixed;
  let end = fixed.length;
  while (end > dot + 1 && fixed.charAt(end - 1) === '0') end -= 1;
  if (end === dot + 1) return fixed.slice(0, dot);
  return fixed.slice(0, end);
}

function unitDisplayCandidates(raw, fmt) {
  const label = unitDisplayLabel(fmt.unit);
  if (label == null || !Number.isFinite(raw)) return [];
  const places = fmt.decimals == null ? [0, 1, 2, 3] : [fmt.decimals];
  const out = new Set();
  for (const decimals of places) {
    const fixed = decimals === 0 ? String(Math.round(raw)) : raw.toFixed(decimals);
    const trimmed = trimFractionalZeros(fixed);
    for (const body of new Set([fixed, trimmed, String(raw)])) {
      out.add(`${body} ${label}`);
      out.add(`${body}${label}`);
    }
  }
  return [...out];
}

function matchExactOrNoValue(observed, displayed, noValue, fieldNoValues) {
  if (observed === displayed) return {status: 'VERIFIED'};
  // Empty Inspect is the raw missing value. Accept it only for the panel
  // default noValue or an explicit field override such as "Not recorded".
  // Arbitrary displayed text must still fail.
  if (observed === '') {
    const allowed = new Set(
      [noValue, ...(Array.isArray(fieldNoValues) ? fieldNoValues : [])]
        .filter(value => typeof value === 'string' && value !== ''),
    );
    if (allowed.has(displayed)) {
      return {
        status: 'VERIFIED_NO_VALUE_MAPPING',
        mapping: {raw: observed, display: displayed, type: 'noValue'},
      };
    }
  }
  return null;
}

function matchValueMapping(observed, displayed, mapping) {
  if (mapping.type !== 'value' || mapping.raw !== observed || mapping.display !== displayed) {
    return null;
  }
  return {
    status: 'VERIFIED_VALUE_MAPPING',
    mapping: {raw: observed, display: displayed, type: 'value'},
  };
}

function matchRegexMapping(observed, displayed, mapping) {
  if (mapping.type !== 'regex' || mapping.display !== displayed) return null;
  try {
    if (!new RegExp(mapping.pattern).test(observed)) return null;
  } catch {
    // Invalid dashboard regex is not a capture failure mode here.
    return null;
  }
  return {
    status: 'VERIFIED_VALUE_MAPPING',
    mapping: {raw: observed, display: displayed, type: 'regex', pattern: mapping.pattern},
  };
}

function matchUnitFormat(observed, displayed, fieldFormats) {
  const raw = Number(String(observed).trim());
  if (!Number.isFinite(raw)) return null;
  const text = String(displayed).trim();
  for (const fmt of fieldFormats || []) {
    if (unitDisplayCandidates(raw, fmt).includes(text)) {
      return {
        status: 'VERIFIED_UNIT_FORMAT',
        mapping: {raw: observed, display: displayed, type: 'unit', unit: fmt.unit},
      };
    }
  }
  return null;
}

function pad2(value) {
  return String(value).padStart(2, '0');
}

function formatGrafanaTime(epochMs, unit) {
  if (typeof unit !== 'string' || !unit.startsWith('time:')) return null;
  const date = new Date(epochMs);
  if (Number.isNaN(date.getTime())) return null;
  const stamp = `${date.getUTCFullYear()}-${pad2(date.getUTCMonth() + 1)}-${pad2(date.getUTCDate())} ${pad2(date.getUTCHours())}:${pad2(date.getUTCMinutes())}`;
  if (unit === 'time:YYYY-MM-DD HH:mm') return stamp;
  if (unit === 'time:YYYY-MM-DD HH:mm [UTC]Z') return `${stamp} UTC+00:00`;
  return null;
}

function matchTimeFormat(observed, displayed, fieldFormats) {
  const raw = String(observed).trim();
  if (!/^\d{10,13}$/.test(raw)) return null;
  let epochMs = Number(raw);
  if (!Number.isFinite(epochMs)) return null;
  if (raw.length <= 10) epochMs *= 1000;
  const text = String(displayed).replace(/\s+/g, ' ').trim();
  for (const fmt of fieldFormats || []) {
    const formatted = formatGrafanaTime(epochMs, fmt?.unit);
    if (formatted && formatted === text) {
      return {
        status: 'VERIFIED_TIME_FORMAT',
        mapping: {raw: observed, display: displayed, type: 'time', unit: fmt.unit},
      };
    }
  }
  return null;
}

// Only the Overview markdown table has a known Inspect-to-text projection.
// Plain IDs and labels can legitimately contain angle brackets.
const tableTags = new Set([
  '<table>', '<table width=100%>', '</table>', '<tbody>', '</tbody>',
  '<tr>', '</tr>', '<td>', '<td colspan=2>', '</td>', '<strong>', '</strong>', '<br>',
]);
const tableEntities = {'&nbsp;': '\u00a0', '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"'};

function inspectMarkupText(value) {
  const text = String(value);
  if (!(text.startsWith('<table>') || text.startsWith('<table width=100%>')) ||
      !text.endsWith('</table>')) return null;
  let stripped = '';
  let start = 0;
  while (start < text.length) {
    const open = text.indexOf('<', start);
    if (open < 0) return null;
    const end = text.indexOf('>', open + 1);
    if (end < 0 || !tableTags.has(text.slice(open, end + 1))) return null;
    stripped += text.slice(start, open);
    start = end + 1;
  }
  // Decode once, as the browser does. &amp;lt; displays as &lt;.
  return stripped.replace(/&(?:nbsp|amp|lt|gt|quot);/g, entity => tableEntities[entity]);
}

function matchMarkupText(observed, displayed) {
  const stripped = inspectMarkupText(observed);
  if (stripped == null || stripped !== displayed) return null;
  return {status: 'VERIFIED_MARKUP_TEXT'};
}

function inspectMatchesCell(observed, displayed, {noValue, fieldNoValues, valueMappings, fieldFormats}) {
  const direct = matchExactOrNoValue(observed, displayed, noValue, fieldNoValues);
  if (direct) return direct;
  const markup = matchMarkupText(observed, displayed);
  if (markup) return markup;
  for (const mapping of valueMappings || []) {
    const matched = matchValueMapping(observed, displayed, mapping)
      || matchRegexMapping(observed, displayed, mapping);
    if (matched) return matched;
  }
  return matchUnitFormat(observed, displayed, fieldFormats)
    || matchTimeFormat(observed, displayed, fieldFormats);
}

function collectFieldNoValues(fieldConfig) {
  const values = [];
  const seen = new Set();
  const push = (value) => {
    if (typeof value !== 'string' || value === '' || seen.has(value)) return;
    seen.add(value);
    values.push(value);
  };
  push(fieldConfig?.defaults?.noValue);
  for (const override of fieldConfig?.overrides || []) {
    for (const prop of override.properties || []) {
      if (prop?.id === 'noValue') push(prop.value);
    }
  }
  return values;
}

// Serialized by Playwright. Keep this callback self-contained.
async function scrollGridToTile(el, {x, y}) {
  el.scrollLeft = x;
  el.scrollTop = y;
  // Let the virtualized grid apply the scroll event and paint the new rows.
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}

async function captureScrollTiles(page, root, {dir,index,outputDir,pngEvidence,timeout,inspect,observe}) {
  const grids=root.locator('[role="grid"],[data-bioetl-adaptive-table="comparison"]');
  const tiles=[];
  let inspectedValues=[];
  await sequential(Array.from({length:await grids.count()},(_,i)=>i), async g => {
    const grid=grids.nth(g);
    const size=await grid.evaluate(el=>({w:el.clientWidth,h:el.clientHeight,
      sw:el.scrollWidth,sh:el.scrollHeight,x:el.scrollLeft,y:el.scrollTop}));
    if(size.sw<=size.w+2 && size.sh<=size.h+2)return;
    if(size.w<=0 || size.h<=0)throw new Error('Table grid has no visible scroll viewport');
    const positions=(extent,viewport)=>{
      const result=[0],max=Math.max(0,extent-viewport);
      // Overlap retains sticky headers and rows crossing viewport boundaries.
      while(result.at(-1)<max)result.push(Math.min(max,result.at(-1)+Math.max(1,Math.floor(viewport/2))));
      return result;
    };
    try {
      const coordinates=positions(size.sh,size.h).flatMap(y=>positions(size.sw,size.w).map(x=>({x,y})));
      await sequential(coordinates, async ({x,y}) => {
        if(tiles.length>=1000)throw new Error('Table scroll capture exceeded 1000 tiles');
        await grid.evaluate(scrollGridToTile, {x, y});
        // Tile PNG must match recorded scroll offsets before Inspect moves the grid.
        const file=path.join(dir,`page-${index}-scroll-${tiles.length+1}.png`);
        const {evidence, bytes} = await captureObservedTable(page, root, {file, timeout, observe});
        tiles.push({grid:g,x,y,...evidence,file:path.relative(outputDir,file),...pngEvidence(bytes),viewportTiles:(bytes.viewportTiles || []).map(t=>({...t,file:path.relative(outputDir,t.file)}))});
        // Inspect while virtualized rows for this tile are still mounted.
        if (inspect) {
          inspectedValues = mergeInspected(
            inspectedValues,
            await inspect(evidence.cells),
          );
          await grid.evaluate((el,{x,y})=>{el.scrollLeft=x;el.scrollTop=y;},{x,y});
        }
      });
    } finally {
      await grid.evaluate((el,{x,y})=>{el.scrollLeft=x;el.scrollTop=y;},size);
    }
  });
  return {tiles, inspectedValues};
}

function cellTextPattern(text) {
  // Permit only the hover button suffix; never a prefix sibling.
  // The value is checked again before opening Inspect.
  return new RegExp('^' + text.replace(/[.*+?^${}()|[\]\\]/g, String.raw`\$&`) + '(?:Inspect value)?$');
}

async function captureInspectedValues(page, root, cells, {dir,index,outputDir,pngEvidence,timeout,noValue,fieldNoValues,valueMappings,fieldFormats,seen,inspectCounter}) {
  const results=[];
  const known = seen instanceof Set ? seen : new Set(seen || []);
  const counter = inspectCounter || {n: 0};
  const values=[...new Set(cells.filter(c=>c.clipped && c.role!=='columnheader').map(c=>c.text))]
    .filter(text => !known.has(text));
  await sequential(values, async text => {
    // Match cell text exactly before opening its Inspect action.
    const cell=root.locator('[role="cell"], [role="gridcell"]').filter({hasText:cellTextPattern(text)}).first();
    if(!await cell.count()){
      // Leave unseen so a later scroll tile can still mount and Inspect this value.
      results.push({text,status:'CELL_NOT_MOUNTED'});return;
    }
    known.add(text);
    if(await cell.evaluate(el=>{
      const value=el.cloneNode(true);
      value.querySelectorAll('button').forEach(button=>button.remove());
      return value.textContent;
    })!==text)throw new Error('Selected cell differs from requested value');
    await cell.scrollIntoViewIfNeeded({timeout});
    await cell.hover();
    const inspect=cell.getByRole('button',{name:'Inspect value',exact:true});
    if(!await inspect.count()){
      results.push({text,status:'INSPECT_UNAVAILABLE'});return;
    }
    await inspect.dispatchEvent('click', {}, {timeout});
    try {
      await page.getByRole('tab',{name:'Plain text',exact:true}).waitFor({state:'visible',timeout});
      const dialog=page.getByRole('dialog').filter({has:page.getByRole('tab',{name:'Plain text',exact:true})});
      const value=dialog.locator('pre');
      await value.waitFor({state:'visible',timeout});
      const observed=await value.innerText();
      const match=inspectMatchesCell(observed, text, {noValue, fieldNoValues, valueMappings, fieldFormats});
      if(!match)throw new Error('Inspect value differs from the captured table cell');
      counter.n += 1;
      const file=path.join(dir,`page-${index}-inspect-${counter.n}.png`);
      const bytes=await require('./native_browser_zoom.cjs').capturePageScreenshot(page,{path:file,animations:'disabled',timeout});
      results.push({
        text,observed,status:match.status,
        ...(match.mapping ? {mapping: match.mapping} : {}),
        file:path.relative(outputDir,file),...pngEvidence(bytes),
        viewportTiles:(bytes.viewportTiles || []).map(t=>({...t,file:path.relative(outputDir,t.file)})),
      });
    } finally {
      await page.getByRole('button',{name:'Close',exact:true}).click();
    }
  });
  return results;
}
async function closeCompactDetails(dialog, timeout) {
  if (await dialog.isVisible()) {
    try {
      await dialog.getByRole('button', {name:'Close', exact:true}).last().click({timeout});
    } catch (error) {
      // A frame replacement can dismiss the modal while Close is resolving.
      if (await dialog.isVisible()) throw error;
    }
  }
  await dialog.waitFor({state:'hidden', timeout});
}

async function captureCompactDetails(page, root, options) {
  const {dir, index, outputDir, pngEvidence, timeout} = options;
  const details = root.getByRole('button', {name: /^(Details|Open full details)$/});
  if (await details.count() !== 1) throw new Error('Compact table requires one full-details control');
  await details.click({timeout});
  const dialog = page.getByRole('dialog', {name: /^(Run details|Full context)$/}).last();
  await dialog.waitFor({state:'visible', timeout});
  try {
    const names = await dialog.locator('dl dt').allTextContents();
    const values = dialog.locator('dl dd');
    if (!names.length || names.length !== await values.count()) {
      throw new Error('Compact table details are incomplete');
    }
    const fields = [];
    await sequential(names.map((name, field) => ({name, field})), async ({field, name}) => {
      if (!(await dialog.isVisible())) throw new Error('Compact table details closed during capture');
      const value = values.nth(field);
      await value.scrollIntoViewIfNeeded({timeout});
      const observed = await value.evaluate(el => ({
        text: el.innerText,
        links: [...el.querySelectorAll('a[href]')].map(a => ({text:a.textContent, href:a.href})),
      }));
      const file = path.join(dir, `page-${index}-detail-${field + 1}.png`);
      const bytes = await require('./native_browser_zoom.cjs').captureElementScreenshot(
        page, value, {path:file, animations:'disabled', timeout});
      fields.push({name, ...observed, file:path.relative(outputDir,file),
        ...pngEvidence(bytes), viewportTiles:(bytes.viewportTiles || []).map(t=>({...t,file:path.relative(outputDir,t.file)}))});
    });
    return {fields};
  } catch (error) {
    // Only a dialog that was seen open and has since disappeared is retryable.
    if (await dialog.isVisible()) throw error;
    return null;
  } finally {
    await closeCompactDetails(dialog, timeout);
  }
}

async function captureStableCompactDetails(page, root, options, verifyRow, retry = true) {
  const details = await captureCompactDetails(page, root, options);
  await verifyRow();
  if (details) return details;
  if (retry) return captureStableCompactDetails(page, root, options, verifyRow, false);
  throw new Error(`Compact table details disappeared twice on page ${options.index}`);
}

function compactPager(root) {
  return root.locator('nav[aria-label$="pagination"] [aria-live="polite"]');
}

async function compactPosition(root, initial, timeout) {
  if (initial?.text) {
    // A temporary loading view or modal teardown can remove the live pager.
    // Wait for the original total without accepting a different row set.
    await compactPager(root).filter({
      hasText: new RegExp(String.raw`^\d+\s*/\s*${initial.total}$`),
    }).waitFor({state:'visible',timeout});
  }
  return root.evaluate(el => {
    const nav = el.querySelector('nav[aria-label$="pagination"]');
    if (!nav) return {page:1,total:1,text:''};
    const text = nav.querySelector('[aria-live="polite"]')?.textContent || '';
    const match = /^(\d+)\s*\/\s*(\d+)$/.exec(text.trim());
    return match ? {page:Number(match[1]), total:Number(match[2]), text} : {page:0,total:0,text};
  });
}

async function verifyCompactRow(root, {index, initial, timeout, cells, runId, catalog, readRunCatalog}) {
  const current = await compactPosition(root, initial, timeout);
  if (current.page !== index || current.total !== initial.total) {
    throw new Error(`Compact table row changed during details capture on page ${index}`);
  }
  if (readRunCatalog) {
    requireCatalogOccurrence(runId, await root.evaluate(compactRunId), catalog.runIds[index - 1], index);
    if (catalog !== readRunCatalog()) throw new Error('Run Explorer catalog scope changed during capture');
  } else if (JSON.stringify(await root.locator('table th, table td').allTextContents()) !== JSON.stringify(cells)) {
    throw new Error(`Compact table row changed during details capture on page ${index}`);
  }
}

async function captureCompactTable(page, root, panel, options) {
  const {dashboard, outputDir, pngEvidence, timeout, readRunCatalog} = options;
  const initial = await compactPosition(root);
  const catalog = readRunCatalog?.();
  if (readRunCatalog && (catalog?.status !== 'READY' || catalog.runIds.length !== initial.total)) {
    throw new Error('Run Explorer compact table differs from the pinned catalog size');
  }
  if (initial.page < 1 || initial.total < initial.page || initial.total > 100) {
    throw new Error('Compact table pagination is invalid or exceeds 100 rows');
  }
  async function moveTo(target, moves = 0) {
    const position = await compactPosition(root, initial, timeout);
    if (moves >= 100 || position.total !== initial.total) {
      throw new Error(`Compact table ${panel.id} pagination changed on the way to row ${target}`);
    }
    if (position.page === target) return;
    const direction = position.page < target ? 1 : -1;
    const name = direction > 0 ? /^Next (row|run)$/ : /^Previous (row|run)$/;
    const button = root.getByRole('button', {name});
    if (await button.count() !== 1 || await button.isDisabled()) {
      throw new Error(`Compact table ${panel.id} cannot reach row ${target}`);
    }
    await button.press('Enter', {timeout});
    const expectedPage = position.page + direction;
    await compactPager(root).filter({
      hasText: new RegExp(String.raw`^${expectedPage}\s*/\s*${initial.total}$`),
    }).waitFor({state:'visible',timeout});
    await moveTo(target, moves + 1);
  }
  const dir = path.join(outputDir,'panels',dashboard.uid,String(panel.id));
  await fs.promises.mkdir(dir,{recursive:true});
  const pages = [];
  let captureError;
  try {
    await moveTo(1);
    await sequential(Array.from({length: initial.total}, (_, i) => i + 1), async index => {
      await moveTo(index);
      const runId = readRunCatalog ? await root.evaluate(compactRunId) : null;
      if (readRunCatalog) requireCatalogOccurrence(runId, runId, catalog.runIds[index - 1], index);
      const cells = await root.locator('table th, table td').allTextContents();
      if (!cells.length) throw new Error('Compact table has no visible fields');
      const file = path.join(dir,`page-${index}.png`);
      const bytes = await require('./native_browser_zoom.cjs').captureElementScreenshot(
        page,root,{path:file,animations:'disabled',timeout});
      const details = await captureStableCompactDetails(
        page, root, {dir,index,outputDir,pngEvidence,timeout},
        () => verifyCompactRow(root, {index,initial,timeout,cells,runId,catalog,readRunCatalog}),
      );
      if (readRunCatalog) {
        const detailsRunId = details.fields.find(field => field.name === 'Full Run ID')?.text;
        requireCatalogOccurrence(runId, detailsRunId, catalog.runIds[index - 1], index);
      }
      pages.push({page:index,cells,details,scrollers:[],scrollTiles:[],inspectedValues:[],
        ...(runId ? { runId } : {}),
        file:path.relative(outputDir,file),...pngEvidence(bytes),
        viewportTiles:(bytes.viewportTiles || []).map(t=>({...t,file:path.relative(outputDir,t.file)}))});
    });
  } catch (error) {
    captureError = error;
    throw error;
  } finally {
    await moveTo(initial.page).catch(error => {
      if (!captureError) throw error;
      captureError.restoreError = error;
    });
  }
  return {panelId:panel.id,title:panel.title,paginated:initial.total>1,status:'COMPLETE',
    ...(catalog ? { catalogSnapshot: catalog } : {}),
    method:'compact row controls activated with Enter; every full-details field captured; original row restored',pages};
}

async function nativeCatalogCapture(page, root, snapshot, timeout) {
  if (snapshot?.status === 'READY') {
    const expectedRunIds = snapshot.runIds;
    return {
      expectedRunIds,
      observeCatalog: evidence => observeNativeCatalog(page, root, evidence, expectedRunIds, timeout),
    };
  }
  if (snapshot?.status !== 'VALID_EMPTY') return {};
  const emptyLabel = root.getByText(/^VALID EMPTY(?: · No matching launches)?$/).first();
  await emptyLabel.waitFor({state:'visible',timeout});
  return {
    observeCatalog: async evidence => {
      if (!(await emptyLabel.isVisible())) throw new Error('Run Explorer empty state changed');
      requireEmptyNativeCatalog(evidence);
      return [];
    },
  };
}

function verifyNativeCatalogCapture(readCatalog, snapshot, classification, expectedRunIds, capturedCount) {
  const explicitNoRows = ['explicit-error', 'valid-empty', 'not-applicable'].includes(classification);
  if (readCatalog && (snapshot !== readCatalog() || (!snapshot && !explicitNoRows))) {
    throw new Error('Run Explorer native table changed or lacks a pinned catalog during capture');
  }
  if (expectedRunIds && capturedCount !== expectedRunIds.length) {
    throw new Error('Run Explorer native table does not cover every pinned catalog occurrence');
  }
}

async function captureTablePages(page, options) {
  const {withTableCompositor} = require('./capture_tall_panel.cjs');
  return withTableCompositor(page, () => collectTablePages(page, options));
}

async function collectTablePages(page, {dashboard, outputDir, pngEvidence, timeout, readRunCatalog}) {
  // PNG capture may legitimately be unlimited; UI transitions never may be.
  const transitionTimeout = Number.isFinite(timeout) && timeout > 0 ? timeout : 30000;
  const results = [];
  await sequential(dashboard.tablePanels || dashboard.firstWindowPanels || [], async panel => {
    if ((panel.effectiveType ?? panel.type) !== 'table') return;
    const readCatalog = dashboard.uid === RUN_EXPLORER_UID && panel.id === RUN_EXPLORER_PANEL_ID
      ? readRunCatalog : undefined;
    const root = page.locator(`[data-viz-panel-key="panel-${panel.id}"]`).first();
    await root.scrollIntoViewIfNeeded({timeout});
    await root.waitFor({state:'visible',timeout});
    if (panel.adaptiveTable && await root.locator('[data-bioetl-adaptive-table="compact"]').count()) {
      results.push(await captureCompactTable(page,root,panel,{
        dashboard,outputDir,pngEvidence,timeout:transitionTimeout,readRunCatalog:readCatalog,
      }));
      return;
    }
    const catalogSnapshot = readCatalog?.();
    const {expectedRunIds, observeCatalog} = await nativeCatalogCapture(
      page, root, catalogSnapshot, transitionTimeout,
    );
    const next = root.getByRole('button', {name:'next page', exact:true});
    const paginated = (await next.count()) > 0;
    const pager = root.locator('[role="navigation"]');
    async function waitForNativePage(index) {
      if (!paginated) return;
      await pager.locator('button[aria-current="page"]').filter({hasText:new RegExp(`^${index}$`)}).waitFor({state:'visible',timeout:transitionTimeout});
    }
    const catalogTerminalState = dashboard.preCaptureTerminalStateValidation?.panelStates
      ?.find(state => state.id === panel.id)?.classification;
    const capturedRunIds = [];
    const pages = [];
    async function capturePage(index) {
      if (index > 100) throw new Error(`Table ${panel.id} capture exceeds 100 pages`);
      const dir=path.join(outputDir,'panels',dashboard.uid,String(panel.id));
      await fs.promises.mkdir(dir,{recursive:true});
      const file=path.join(dir,`page-${index}.png`);
      const captureMountedPage = async () => {
        await waitForNativePage(index);
        return captureObservedTable(page, root, {file, timeout, observe:observeCatalog});
      };
      const {evidence, bytes} = await captureMountedPage().catch(async error => {
        if (!String(error?.message).includes('Element is not attached to the DOM')) throw error;
        // Grafana can briefly remount the current page while scrolling a tile.
        await root.waitFor({state:'visible',timeout:transitionTimeout});
        return captureMountedPage();
      });
      const seen = new Set();
      const inspectCounter = {n: 0};
      const inspectOpts = {
        dir,index,outputDir,pngEvidence,timeout,
        noValue:panel.noValue,
        fieldNoValues:panel.fieldNoValues || [],
        valueMappings:panel.valueMappings || [],
        fieldFormats:panel.fieldFormats || [],
        seen,inspectCounter,
      };
      // Inspect the initial viewport before any scroll restore can unmount rows.
      let inspectedValues = await captureInspectedValues(page,root,evidence.cells,inspectOpts);
      const scrollCapture = await captureScrollTiles(page,root,{
        dir,index,outputDir,pngEvidence,timeout,
        inspect: cells => captureInspectedValues(page,root,cells,inspectOpts),
        observe: observeCatalog,
      });
      inspectedValues = mergeInspected(inspectedValues, scrollCapture.inspectedValues);
      let pageRunIds;
      if (expectedRunIds) {
        pageRunIds = nativeCatalogRunIds(
          [evidence, ...scrollCapture.tiles], expectedRunIds,
        );
        for (const runId of pageRunIds) {
          requireCatalogOccurrence(runId, runId, expectedRunIds[capturedRunIds.length], index);
          capturedRunIds.push(runId);
        }
      }
      const incompleteInspect = inspectedValues.some(
        item => item.status === 'CELL_NOT_MOUNTED' || item.status === 'INSPECT_UNAVAILABLE',
      );
      pages.push({
        page:index,...evidence,scrollTiles:scrollCapture.tiles,inspectedValues,
        ...(pageRunIds ? { runIds: pageRunIds } : {}),
        file:path.relative(outputDir,file),...pngEvidence(bytes),
        viewportTiles:(bytes.viewportTiles || []).map(t=>({...t,file:path.relative(outputDir,t.file)})),
      });
      await waitForNativePage(index);
      if (!paginated || await next.isDisabled()) {
        return {incompleteInspect};
      }
      await next.press('Enter', {timeout:transitionTimeout});
      const nested = await capturePage(index+1);
      return {incompleteInspect: incompleteInspect || nested.incompleteInspect};
    }
    async function restoreFirstPage() {
      if (!paginated || await root.getByRole('button', {name:'previous page', exact:true}).isDisabled()) return;
      await pager.getByRole('button', {name:'1', exact:true}).press('Enter', {timeout:transitionTimeout});
      await waitForNativePage(1);
    }
    let incompleteInspect = false;
    let captureError;
    try {
      const outcome = await capturePage(1);
      incompleteInspect = Boolean(outcome?.incompleteInspect);
    } catch (error) {
      captureError = error;
      throw error;
    } finally {
      await restoreFirstPage().catch(error => {
        if (!captureError) throw error;
        captureError.restoreError = error;
      });
    }
    verifyNativeCatalogCapture(
      readCatalog, catalogSnapshot, catalogTerminalState, expectedRunIds, capturedRunIds.length,
    );
    results.push({
      panelId:panel.id,title:panel.title,paginated,
      status: incompleteInspect ? 'INCOMPLETE_INSPECT' : 'COMPLETE',
      method:'native next-page button activated with Enter; original first page restored; Inspect runs before scroll restore',
      ...(catalogSnapshot ? { catalogSnapshot } : {}),
      pages,
    });
  });
  return results;
}
function runCatalogQuery(request, baseUrl) {
  if (request.method() !== 'POST') return null;
  const service = new URL(baseUrl);
  const url = new URL(request.url());
  if (url.origin !== service.origin ||
      url.pathname !== service.pathname.replace(/\/$/, '') + '/api/ds/query') return null;
  let body;
  try {
    body = request.postDataJSON();
  } catch {
    return null;
  }
  if (!Array.isArray(body?.queries) || body.queries.length !== 1) return null;
  const [query] = body.queries;
  if (query?.datasource?.uid !== 'bioetl-ops-http' ||
      typeof query.refId !== 'string' ||
      typeof query.url !== 'string' ||
      !query.url.startsWith('/ops/observability/pipeline-run-reports?')) return null;
  const scope = new URL(query.url, service).searchParams;
  if (scope.get('view') !== 'recent' || scope.get('limit') !== '20') return null;
  // The recent catalog depends on the endpoint filters. Grafana time and
  // layout hints can change when the same frame is refetched.
  scope.sort();
  return {key: JSON.stringify([query.refId, scope.toString()]), refId: query.refId};
}

function runCatalogResponse(body, refId) {
  const result = body?.results?.[refId];
  if (!result || result.error || Number(result.status) >= 400 || !Array.isArray(result.frames)) {
    return null;
  }
  const runIds = result.frames.flatMap(frame => {
    const column = frame.schema?.fields?.findIndex(field => field.name === 'run_id');
    return column >= 0 ? frame.data?.values?.[column] || [] : [];
  });
  const validEmpty = result.frames.some(frame => {
    // Shipped valid_empty JSONata emits catalog_label; keep pipeline for older frames.
    return ['catalog_label', 'pipeline'].some(name => {
      const column = frame.schema?.fields?.findIndex(field => field.name === name);
      return column >= 0 && Boolean(frame.data?.values?.[column]?.includes('VALID EMPTY'));
    });
  });
  if (validEmpty) return runIds.length ? null : {runIds, status: 'VALID_EMPTY'};
  if (!runIds.length || runIds.length > 20 || new Set(runIds).size !== runIds.length ||
      runIds.some(id => typeof id !== 'string' || !id || id === '-')) return null;
  return {runIds, status: 'READY'};
}

function parseRunCatalogSnapshot(body, refId, key) {
  let payload;
  try {
    payload = JSON.parse(body);
  } catch {
    return null;
  }
  const catalog = runCatalogResponse(payload, refId);
  return catalog && {
    ...catalog,
    scopeSha256: createHash('sha256').update(key).digest('hex'),
    responseSha256: createHash('sha256').update(body).digest('hex'),
  };
}

async function pinRunCatalog(page, baseUrl, timeout) {
  const requests = new Map();
  let current = null;
  let lastSnapshot = null;
  await page.route('**/api/ds/query*', async route => {
    const query = runCatalogQuery(route.request(), baseUrl);
    if (!query) return route.continue();
    let pending = requests.get(query.key);
    if (!pending) {
      pending = (async () => {
        const response = await route.fetch({timeout});
        const snapshot = response.ok()
          ? parseRunCatalogSnapshot(await response.body(), query.refId, query.key) : null;
        return {response, snapshot};
      })();
      requests.set(query.key, pending);
    }
    try {
      const {response, snapshot} = await pending;
      if (!snapshot && requests.get(query.key) === pending) requests.delete(query.key);
      if (snapshot !== lastSnapshot) {
        lastSnapshot = snapshot;
        current = snapshot ? { ...snapshot } : null;
      }
      await route.fulfill({response});
    } catch (error) {
      if (requests.get(query.key) === pending) requests.delete(query.key);
      lastSnapshot = null;
      current = null;
      await route.abort();
      console.error(`Run Explorer catalog request failed: ${error.name}`);
    }
  });
  return () => current;
}

function compactRunId(element) {
  const row = Array.from(element.querySelectorAll('table tr')).find(
    tr => tr.querySelector('th')?.textContent.trim() === 'Run ID',
  );
  const href = row?.querySelector('td a[href]')?.href;
  return href ? new URL(href).searchParams.get('var-run_id') : null;
}

function catalogLinkRunId(href) {
  try {
    return new URL(href).searchParams.get('var-run_id');
  } catch {
    return null;
  }
}

function nativeRunIdColumns(evidence) {
  return new Set(evidence.cells.filter(
    cell => cell.role === 'columnheader' && cell.text.trim() === 'Run ID' && cell.column,
  ).map(cell => cell.column));
}

async function addNativeCatalogMenuLinks(page, root, evidence, timeout) {
  const columns = nativeRunIdColumns(evidence);
  const menuCells = evidence.cells.filter(cell =>
    cell.catalogMenu && columns.has(cell.column) &&
    /^\d+$/.test(cell.row) && /^\d+$/.test(cell.column),
  );
  await sequential(menuCells, async cell => {
    const selector = `[role="row"][aria-rowindex="${cell.row}"] [aria-colindex="${cell.column}"] [aria-haspopup="menu"]`;
    const trigger = root.locator(selector);
    await trigger.scrollIntoViewIfNeeded({timeout});
    // Hover previews can cover adjacent virtualized cells. Activate the exact
    // mounted link and read the real popup to verify this occurrence.
    const box = await trigger.boundingBox({timeout});
    if (!box) throw new Error(`Run Explorer native row ${cell.row} has no visible link control`);
    await trigger.dispatchEvent('click', {clientX:box.x + box.width/2, clientY:box.y + box.height/2}, {timeout});
    // TableNG exposes an anchor in a data-links tooltip instead of a menu item.
    const tooltipLink = page.getByTestId('data-testid Data links actions tooltip wrapper')
      .locator('a[href]').filter({hasText: /^\s*Select this run\s*$/});
    const action = tooltipLink.or(page.getByRole('menuitem', {name: 'Select this run', exact: true}));
    try {
      await action.waitFor({state: 'visible', timeout});
      const href = await action.evaluate(link => link.href);
      if (!catalogLinkRunId(href)) {
        throw new Error(`Run Explorer native row ${cell.row} lacks its selection link`);
      }
      cell.links.push({text: 'Select this run', href, evidence: 'native-data-link-popup'});
    } finally {
      await page.keyboard.press('Escape');
      await action.waitFor({state: 'hidden', timeout});
    }
  });
}

function recordNativeCatalogRows(evidence, positions) {
  const runIdColumns = nativeRunIdColumns(evidence);
  for (const cell of evidence.cells) {
    if (cell.footer) continue;
    const index = Number(cell.row);
    if (cell.role === 'columnheader' || !Number.isInteger(index) || index < 1) continue;
    const row = positions.get(index) || { links: new Set(), labels: new Set() };
    positions.set(index, row);
    for (const link of cell.links || []) {
      const runId = catalogLinkRunId(link.href);
      if (runId && runId !== '-') row.links.add(runId);
    }
    if (runIdColumns.has(cell.column)) {
      row.labels.add(cell.text.replace(/Inspect value$/, '').trim());
    }
  }
}

async function observeNativeCatalog(page, root, evidence, expectedIds, timeout) {
  try {
    await addNativeCatalogMenuLinks(page, root, evidence, timeout);
    return nativeCatalogRunIds([evidence], expectedIds);
  } finally {
    // Reading a link can scroll a virtual grid. Restore the observed viewport.
    const positions = evidence.scrollers.map(({scrollTop, scrollLeft}) => [scrollTop, scrollLeft]);
    await root.evaluate((element, original) => {
      const scrollers = element.querySelectorAll('[role="grid"],.scrollbar-view,[data-testid*="scrollbar viewport"],[data-bioetl-adaptive-table="comparison"]');
      scrollers.forEach((scroller, index) => {
        if (original[index]) [scroller.scrollTop, scroller.scrollLeft] = original[index];
      });
    }, positions);
  }
}

function requireEmptyNativeCatalog(evidence) {
  const placeholders = new Set(['', '-', '—', 'N/A', 'UNKNOWN', 'VALID EMPTY']);
  const rows = new Map();
  recordNativeCatalogRows(evidence, rows);
  if ([...rows.values()].some(row =>
    row.links.size || [...row.labels].some(label => !placeholders.has(label)))) {
    throw new Error('Run Explorer empty state still contains a run');
  }
}

function nativeCatalogRunIds(observations, expectedIds) {
  const positions = new Map();
  for (const evidence of observations) recordNativeCatalogRows(evidence, positions);
  return Array.from(positions.entries()).sort(([left], [right]) => left - right)
    .map(([index, row]) => {
      const exactIds = new Set([...row.links, ...[...row.labels].filter(label => expectedIds.includes(label))]);
      const [runId] = exactIds;
      if (exactIds.size !== 1 || !expectedIds.includes(runId)
          || [...row.labels].some(label => label !== runId && label !== runId.slice(0, 8) + '…')) {
        throw new CatalogRowChanged(`Run Explorer native row ${index} has no exact pinned catalog identity`);
      }
      return runId;
    });
}

function requireCatalogOccurrence(before, after, expected, page) {
  if (!before || before !== after || before !== expected) {
    throw new Error(`Run Explorer catalog occurrence changed on page ${page}`);
  }
}

module.exports={
  cellTextPattern,
  captureTablePages,
  captureInspectedValues,
  captureScrollTiles,
  mergeInspected,
  collectValueMappings,
  collectFieldFormats,
  collectFieldNoValues,
  inspectMatchesCell,
  pinRunCatalog,
  nativeCatalogRunIds,
  requireEmptyNativeCatalog,
  tableEvidence,
};
