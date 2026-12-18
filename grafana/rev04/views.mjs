import {
  bronzeShare,
  catalog,
  reconcileSilver,
  comparisonProblem,
  comparisonReport,
  difference,
  identities,
  native,
  opsQuery,
  records,
  reportClock,
  savedAge,
  selectedContext,
} from './data.mjs';

export function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  node.className = cls;
  for (const child of children) node.append(child ?? 'Unknown');
  return node;
}

export const panel = (title, ...body) =>
  el('div', 'panel', el('div', 'head', el('h2', '', title)), ...body);
export function table(headers, rows) {
  const body = el('tbody', '');
  const node = el(
    'table',
    headers[1] === 'Run ID' ? 'catalog' : '',
    el('thead', '', el('tr', '', ...headers.map((x) => el('th', '', x)))),
    body,
  );
  for (const row of rows) body.append(el('tr', '', ...row.map((x) => el('td', '', x))));
  if (!rows.length)
    body.append(
      el('tr', '', Object.assign(el('td', 'muted', 'No records'), { colSpan: headers.length })),
    );
  return Object.assign(el('div', 'scroll', node), { tabIndex: 0 });
}

export function stats(items) {
  const node = el(
    'div',
    'stats',
    ...items.map(([label, value]) => {
      const color =
        { OK: 'ok', SUCCESS: 'ok', WARN: 'warn', FAILED: 'bad', BLOCKED: 'bad' }[
          String(value).toUpperCase()
        ] || 'muted';
      return el('div', 'stat', el('div', 'cap', label), el('strong', color, value));
    }),
  );
  node.style.setProperty('--n', items.length);
  return node;
}

export const button = (caption, onclick) => Object.assign(el('button', 'btn', caption), { onclick });
export const urlLink = (caption, href) => Object.assign(el('a', 'btn', caption), { href });
export function route(page, search) {
  const url = new URL(location.href);
  url.search = search.toString();
  url.searchParams.set('screen', String(page));
  url.hash = '';
  return url;
}

export function copyID(id) {
  if (!identities.test(id)) return 'Not selected';
  return button(id.slice(0, 8) + '…' + id.slice(-4), () => {
    const field = Object.assign(el('input', ''), { readOnly: true, value: id, size: 38 });
    const dialog = el(
      'dialog',
      '',
      el('h2', '', 'Run ID'),
      field,
      button('Copy', async (event) => {
        try {
          await navigator.clipboard.writeText(id);
          event.target.textContent = 'Copied';
        } catch {
          field.select();
          event.target.textContent = 'Ctrl+C';
        }
      }),
      button('Close', () => dialog.close()),
    );
    dialog.onclose = () => dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
    field.select();
  });
}

function pick(row, params) {
  const selection = new URLSearchParams(params);
  selection.delete('var-lookup_run_id');
  for (const [key, value] of Object.entries({
    workflow: row.workflow_id === 'N/A' ? null : row.workflow_id,
    pipeline: row.pipeline,
    run_type: row.run_type,
    run_id: row.run_id,
  })) {
    selection.set('var-' + key, value || '$__all');
  }
  return selection;
}

function instantText(value) {
  const zone = new URLSearchParams(location.search).get('timezone');
  return reportClock(value, zone === 'Asia/Baghdad' ? 'Asia/Baghdad' : 'UTC');
}

function statusBadge(value) {
  const state = String(value ?? 'Unknown');
  const color = {
    ok: 'ok',
    success: 'ok',
    warn: 'warn',
    failed: 'bad',
    incomplete: 'warn',
    blocked: 'bad',
  }[state.toLowerCase()];
  return el('span', 'pill ' + (color || 'muted'), state);
}

function explorer(rows, params, state) {
  const data = catalog(rows);
  const list = data.map((row) => {
    const choice = pick(row, params);
    const actions = el(
      'div',
      'line',
      urlLink('Overview →', route(3, choice)),
      urlLink('Replay', route(2, choice)),
    );
    return [
      row.pipeline,
      copyID(row.run_id),
      instantText(row.started_at),
      statusBadge(row.status),
      statusBadge(row.replay_readiness_status),
      actions,
    ];
  });
  const content = panel(
    'Latest 20 launches',
    table(['Pipeline', 'Run ID', 'Started ↓', 'Processing', 'Catalog replay', 'Open'], list),
    el('div', 'note', list.length + ' launches · ' + (list.length ? 'Most recent first' : 'No matches')),
    el('div', 'pad', urlLink('Reset selection', route(1, new URLSearchParams()))),
  );
  content.querySelector('.head').classList.add('space');
  content.querySelector('.head').append(el('small', 'muted', state));
  const selected = data.findIndex((r) => r.run_id === params.get('var-run_id'));
  if (selected >= 0) content.querySelectorAll('tbody tr')[selected].classList.add('selected');
  return content;
}

function comparison({ selected, pipeline, readSaved }) {
  const input = Object.assign(el('input', ''), { placeholder: 'Second run UUID', size: 38 });
  input.setAttribute('aria-label', 'Second run UUID');
  const scope = Object.assign(el('input', ''), { value: pipeline, size: 22 });
  scope.setAttribute('aria-label', 'Pipeline for run B');
  const result = el('div', 'pad');
  result.setAttribute('aria-live', 'polite');
  const prompt = 'Choose a different run with matching evidence.';
  result.textContent = prompt;
  let attempt = 0;
  const compare = button('Compare', async () => {
    const id = input.value.trim();
    const otherPipeline = scope.value.trim();
    if (!identities.test(id) || id === selected || !/^[a-zA-Z0-9_.-]+$/.test(otherPipeline)) {
      result.textContent = 'Enter a distinct run UUID and a pipeline';
      return;
    }
    const token = ++attempt;
    compare.disabled = true;
    result.textContent = 'Loading comparison…';
    try {
      const [a, b] = await Promise.all([
        readSaved(selected, pipeline, 'A'),
        readSaved(id, otherPipeline, 'B'),
      ]);
      if (!details.open || token !== attempt) return;
      const problem = comparisonProblem(a, b);
      if (problem) {
        result.textContent = 'Comparison unavailable · ' + problem;
        return;
      }
      const matching = b.stages.filter((stage) => a.stages.some((item) => item.stage_id === stage.stage_id));
      if (!matching.length) {
        result.textContent = 'Comparison unavailable · No matching report stages';
        return;
      }
      result.replaceChildren(
        el('div', 'note', a.pipeline + ' · ' + a.schema_version + ' · ' + a.interval + ' · ' + a.unit),
        el('div', 'line', 'B', copyID(id), instantText(b.started_at)),
        table(
          ['Stage', 'A out', 'B out', 'A − B'],
          a.stages.map((stage) => {
            const other = matching.find((item) => item.stage_id === stage.stage_id);
            return [stage.stage_id, stage.records_out, other?.records_out,
              difference(stage.records_out, other?.records_out)];
          }),
        ),
      );
    } catch (error) {
      if (details.open && token === attempt) result.textContent = error.message;
    } finally {
      if (token === attempt) compare.disabled = false;
    }
  });
  const details = el(
    'details', '', el('summary', '', 'Compare A / B'),
    el('div', 'pad', el('div', 'line', 'A', copyID(selected), pipeline),
      el('div', 'line', el('label', '', 'Run B ', input), el('label', '', 'B pipeline ', scope), compare),
      result),
  );
  details.addEventListener('toggle', () => {
    if (details.open) return;
    attempt += 1;
    compare.disabled = false;
    input.value = '';
    scope.value = pipeline;
    result.textContent = prompt;
  });
  return details;
}

const savedComparisonFields = `($report := identity; [{
  "run_id":$report.run_id,"pipeline":$report.pipeline_name,"schema_version":schema_version,
  "started_at":$report.started_at,"completed_at":$report.completed_at,"run_type":$report.run_type,
  "unit":"records","stages":$string([$map(funnel, function($row){
    {"stage_id":$row.stage_id,"records_out":$row.records_out}
  })])
}])`;

async function catalogState(model, api, params) {
  const variable = model.templating?.list.find((item) => item.name === 'run_catalog_status');
  try {
    const target = opsQuery(
      { ...variable.query.infinityQuery, refId: 'A', datasource: variable.datasource },
      params,
    );
    const now = Date.now();
    const response = await api('api/ds/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queries: [target], from: String(now - 300000), to: String(now) }),
    });
    const row = records(response.results.A)[0];
    const data = JSON.parse(row.__value ?? row.value);
    const observed = instantText(data.observed_at);
    const state = observed === 'Unknown' ? (data.state === 'unavailable' ? 'unavailable' : 'unknown') : data.state;
    return (
      'Catalog · ' +
      String(state || 'unknown').toUpperCase() +
      ' · ' +
      observed
    );
  } catch {
    return 'Catalog · UNAVAILABLE';
  }
}

export async function reports({ api, model, screen, params, root }) {
  const execute = async (target, selection) => {
    const query = opsQuery(target, selection);
    const now = Date.now();
    const response = await api('api/ds/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queries: [query], from: String(now - 300000), to: String(now) }),
    });
    return records(response.results[query.refId]);
  };
  const targetFor = (dashboard, id) => {
    const definition = dashboard.panels.find((p) => p.id === id);
    const target = definition?.targets?.[0] ?? definition?.options?.currentView?.queries?.[0];
    if (!target) throw new Error('Missing report model');
    return target;
  };
  const read = (id) => execute(targetFor(model, id), params);
  const selectedId = params.get('var-run_id');
  const lookupCatalogReplay = async () => {
    try {
      const { dashboard } = await api('api/dashboards/uid/bioetl-run-explorer-v1');
      const lookup = new URLSearchParams(params);
      lookup.set('var-lookup_run_id', selectedId);
      const data = catalog(await execute(targetFor(dashboard, 3010), lookup));
      return data.find((row) => row.run_id === selectedId)?.replay_readiness_status;
    } catch {
      return 'Unavailable';
    }
  };
  const readSaved = async (id, pipeline, side) => {
    try {
      if (!/^[a-zA-Z0-9_.-]+$/.test(pipeline)) throw new Error('Pipeline unavailable');
      const selection = new URLSearchParams({ 'var-run_id': id, 'var-pipeline': pipeline });
      const target = {
        ...targetFor(model, 9002),
        url: '/ops/observability/pipeline-run-report?pipeline=${pipeline:percentencode}&run_id=${run_id:percentencode}',
        root_selector: savedComparisonFields,
      };
      const [row] = await execute(target, selection);
      return comparisonReport(row, id, pipeline);
    } catch (error) {
      throw new Error('Run ' + side + ' · ' + error.message);
    }
  };
  const catalogStatus = catalogState(model, api, params);
  if (screen === 1) {
    const [rows, state] = await Promise.all([read(3010), catalogStatus]);
    return [explorer(rows, params, state)];
  }
  const selected = selectedId;
  if (!identities.test(selected))
    return [panel('Choose a run', el('div', 'pad', urlLink('Open catalog', route(1, params))))];
  const target = targetFor(model, { 2: 9418, 3: 9002, 4: 9406 }[screen]);
  if (screen === 2) {
    // Project the saved Run verdict from the same response as Trust and readiness.
    const projection = "($saved := presentation_summary[0]; $map(" + target.root_selector +
      ", function($row){$merge([$row, {'run_verdict': $saved.run_id = $row.run_id ? $saved.verdict : null}])}))";
    const [rows, state, catalogReplay] = await Promise.all([
      execute({ ...target, root_selector: projection }, params), catalogStatus, lookupCatalogReplay(),
    ]);
    return replayReport({ rows, state, catalogReplay, selected, params });
  }
  const [rows, state] = await Promise.all([execute(target, params), catalogStatus]);
  const part = (name) => rows.filter((x) => x._bioetl_frame === name);
  const context = selectedContext(rows, screen, selected);
  const domains = part('domains');
  const first = domains[0] || {};
  const qualityStatus = part('status')[0];
  const trust = first.saved_trust ?? qualityStatus?.saved_trust ?? context.trust_status;
  const verdict = first.run_verdict ?? context.verdict;
  const processing = first.run_execution || context.execution_state || context.processing_status;
  const stages = part('stages');
  const savedAt = context.saved_assessment_at || context.evidence_observed_at;
  const provenance = () => el(
    'div', 'note', el('span', '', state),
    el('div', '', 'Saved report · ' + instantText(savedAt) + ' · ' + savedAge(savedAt, Date.now())),
  );
  const identity = panel(
    'Run identity',
    provenance(),
    table(
      ['Field', 'Value'],
      [['Run ID', copyID(selected)], ...part('identity').filter((r) => r.parameter !== 'Run ID')
        .map((r) => [r.parameter, r.value])],
    ),
  );
  const domainPanel = panel(
    'Run domains',
    table(
      ['Domain', 'Status', 'Reason'],
      domains.map((r) => [r.domain, r.verdict || r.status, r.reason_display || r.reason]),
    ),
  );
  const evidence = el(
    'details',
    '',
    el('summary', '', 'Saved run evidence · stages and domains'),
    panel(
      'Stages',
      table(
        ['Stage', 'Records in', 'Records out', 'Tracking'],
        stages.map((r) => [r.stage_id, r.records_in, r.records_out, r.tracking]),
      ),
    ),
    domainPanel,
  );
  const summary = stats([
    ['Processing', processing],
    ['Trust', trust],
    ['Run verdict', verdict],
  ]);
  if (screen === 3) {
    const aggregate = new URLSearchParams(params);
    aggregate.delete('var-run_id');
    aggregate.delete('var-lookup_run_id');
    const links = [9605, 9606, 2005, 9002, 9480, 9481, 9482, 9483].map((id) =>
      urlLink(
        model.panels.find((p) => p.id === id)?.title.split(' · ')[0] || String(id),
        native(root, 3, [9605, 9606, 2005].includes(id) ? aggregate : params, id),
      ),
    );
    return [
      panel('Selected run', summary, el('div', 'note', first.run_reason_brief || context.context)),
      el('div', 'grid', identity, domainPanel.cloneNode(true)),
      el('div', 'panel pad line', ...links),
      comparison({
        selected,
        pipeline: part('identity').find((row) => row.parameter === 'Pipeline')?.value ?? first.pipeline,
        readSaved,
      }),
      evidence,
    ];
  }
  const balance = await read(9403);
  const bronze = balance.find((row) => row.parameter === '01 Bronze');
  const output = balance.map((row) => {
    const layer = String(row.parameter).replace(/^\d+ /, '');
    const stage = stages.find((s) => s.stage_id?.toLowerCase() === layer.toLowerCase());
    let share = bronzeShare(row.percentage, bronze?.value);
    if (typeof share === 'number') {
      const bar = el('i', layer === 'Silver' ? 'low' : '');
      bar.style.width = share + '%';
      share = el('span', '', el('span', 'bar', bar), share.toFixed(1) + '%');
    }
    return [layer, stage?.records_in, stage?.records_out, row.value, row.quarantined, share];
  });
  const silverStage = stages.find((s) => s.stage_id?.toLowerCase() === 'silver');
  const pipelineVal = part('identity').find((r) => r.parameter === 'Pipeline')?.value ?? first.pipeline ?? '';
  const expectedScope = {
    run_id: selected,
    pipeline: String(pipelineVal),
    interval: String(silverStage?.interval ?? ''),
    unit: String(silverStage?.unit ?? ''),
    population: String(silverStage?.population ?? ''),
  };
  const delta = reconcileSilver(stages, balance, expectedScope);
  const quality = domains.find((r) => /data quality/i.test(r.domain));
  return [
    panel(
      'Quality and execution',
      stats([
        ['Data Quality', quality?.verdict || quality?.status],
        ['Run verdict', verdict],
        ['Processing', processing],
        ['Trust', trust],
      ]),
    ),
    panel(
      'Processed records',
      table(
        ['Layer', 'Stage in', 'Stage out', 'Ledger output', 'Quarantined', 'Share of Bronze'],
        output,
      ),
    ),
    el(
      'div',
      'notice space',
      delta === null
        ? 'Silver comparison unavailable · Check run, record scope, and source counts.'
        : 'Silver · stage out − ledger valid = ' +
            delta +
            ' · verify the cause before inferring loss.',
      button('View evidence ↓', () => {
        evidence.open = true;
        evidence.querySelector('summary').focus();
        evidence.scrollIntoView();
      }),
    ),
    evidence,
    provenance(),
  ];
}

function replayReport({ rows, state, catalogReplay, selected, params }) {
  const current = selectedContext(rows, 2, selected);
  const readiness = rows.find((row) => row._bioetl_frame === 'replay_readiness' && row.run_id === selected);
  const checks = rows.filter((row) => row._bioetl_frame === 'replay_checks');
  const trustPanel = panel('Selected-run trust',
    stats([['Processing', current.processing_status], ['Trust', current.trust_status],
      ['Run verdict', current.run_verdict]]),
    el('div', 'note', current.reasons_display || current.trust_action_note),
  );
  trustPanel.id = 'trust';
  trustPanel.tabIndex = -1;
  const trustLink = urlLink('Inspect Trust ↓', '#trust');
  trustLink.addEventListener('click', () => trustPanel.focus());
  return [
    el('div', 'grid',
      panel('Catalog replay', stats([['Catalog verdict', catalogReplay]]), el('div', 'note', state)),
      panel('Exact replay', el('div', 'pad',
        readiness?.status_display || readiness?.verdict || 'Unverified',
        ' · ', readiness?.explanation || 'No verified manifest or checkpoint',
      ), el('div', 'pad line', trustLink, urlLink('Run overview →', route(3, params)))),
    ),
    trustPanel,
    panel('Exact replay checks', table(['Check', 'Result', 'Reason', 'Reference'],
      checks.map((row) => [row.code || row.check_id || row.step_id, row.result, row.reason, row.evidence_ref]))),
  ];
}
