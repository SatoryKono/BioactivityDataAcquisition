import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { DataFrame, Field, FieldType, LoadingState, PanelProps } from '@grafana/data';

import { defaultOptions } from '../types';
import type { AdaptiveTableOptions } from '../adaptive-types';
import { AdaptiveTable } from './AdaptiveTable';

jest.mock('@grafana/ui', () => {
  const Modal = Object.assign(
    ({ children, title }: { children: React.ReactNode; title: string }) => <section role="dialog" aria-label={title}>{children}</section>,
    { ButtonRow: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }
  );
  return {
    useTheme2: () => ({ colors: { text: { primary: 'rebeccapurple' } } }),
    Table: ({ data }: { data: { fields: Array<{ name: string }> } }) => <div data-testid="native-table">{data.fields.map((f) => f.name).join(',')}</div>,
    Modal,
    Button: ({ children, onClick, disabled, 'aria-label': label }: React.ButtonHTMLAttributes<HTMLButtonElement>) =>
      <button onClick={onClick} disabled={disabled} aria-label={label}>{children}</button>,
  };
});
jest.mock('@grafana/ui/unstable', () => ({
  TableNG: ({ data, enablePagination }: { data: { length: number; fields: Array<{ name: string; config: { displayName?: string } }> }; enablePagination?: boolean }) => <div data-testid="native-table" data-pagination={String(enablePagination)} data-row-count={data.length}>{data.fields.map((f) => f.config.displayName ?? f.name).join(',')}</div>,
}));

const ids = [
  '29ff0c5a-c5e4-5d67-ad8c-37b492404fde',
  '24231b65-d913-5a32-bbc0-65fbfef01716',
  '7771872e-9c87-51a5-9ae9-6c07ab05eb07',
];
const names = ['Workflow', 'Pipeline', 'Provider', 'Run ID', 'Started', 'Duration', 'Overview', 'Saved Evidence', 'Data Quality', 'Replay Readiness'];

function viewport(width: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
  fireEvent(window, new Event('resize'));
}

beforeEach(() => viewport(584));

it.each([468, 1100])('uses theme text and a separate status marker at width %i', (width) => {
  viewport(1366);
  const panel = props();
  const status = panel.data.series[0].fields.find(field => field.name === 'Overview')!;
  status.values = ['success', 'failed', 'pending'];
  status.display = (value) => ({ text: String(value), numeric: NaN, color: value === 'success' ? 'green' : 'orange' });
  render(<AdaptiveTable {...panel} width={width} />);
  const text = screen.getByText('success');
  expect(text.style.color).toBe('rebeccapurple');
  expect(text.querySelector<HTMLElement>('[aria-hidden="true"]')?.style.backgroundColor).toBe('green');
  if (width === 468) { fireEvent.click(screen.getByRole('button', { name: 'Next run' })); }
  expect(screen.getByText('failed').style.color).toBe('rebeccapurple');
  expect(status.values).toEqual(['success', 'failed', 'pending']);
});

it('forwards twenty runs to the wide grid without forcing pagination and retains compact access', () => {
  const panelProps = props();
  const frame = panelProps.data.series[0];
  frame.length = 20;
  frame.fields = frame.fields.map((field) => ({
    ...field,
    values: Array.from({ length: 20 }, (_, index) => `${field.name}-${index}`),
    getLinks: undefined,
  }));
  viewport(1543);
  const options = { ...panelProps.options, footer: { enablePagination: false } };
  const view = render(<AdaptiveTable {...panelProps} width={1500} options={options} />);
  expect(screen.getByTestId('native-table')).toHaveAttribute('data-row-count', '20');
  expect(screen.getByTestId('native-table')).toHaveAttribute('data-pagination', 'false');
  viewport(584);
  view.rerender(<AdaptiveTable {...panelProps} width={550} options={options} />);
  for (let index = 0; index < 19; index++) {
    fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
  }
  expect(screen.getByText('20 / 20')).toBeInTheDocument();
  expect(screen.getByText('Workflow-19')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Next run' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Run details' }));
  expect(dialog.getByText('run_id-19')).toBeInTheDocument();
  fireEvent.click(dialog.getByRole('button', { name: 'Close' }));
  expect(screen.getByText('20 / 20')).toBeInTheDocument();
  expect(screen.getByText('Workflow-19')).toBeInTheDocument();
});

it('compares twenty recent runs at the audit width with exact row actions', () => {
  viewport(1280);
  const panel = props();
  const frame = panel.data.series[0];
  const runIds = Array.from({ length: 20 }, (_, index) =>
    `${String(index).padStart(8, '0')}-c5e4-5d67-ad8c-37b492404fde`
  );
  const aliases: Record<string, [string, string]> = {
    Started: ['started_at', 'Started (browser time)'],
    Overview: ['status', 'Overview'],
    'Run ID': ['run_label', 'Run ID'],
  };
  frame.length = runIds.length;
  frame.fields = frame.fields.map((field) => ({
    ...field,
    name: aliases[field.name]?.[0] ?? field.name,
    config: { ...field.config, displayName: aliases[field.name]?.[1] ?? field.name },
    values: runIds.map((uuid, index) => {
      if (field.name === 'run_id') { return uuid; }
      if (field.name === 'Run ID') { return uuid.slice(0, 8); }
      if (field.name === 'Started') { return 1000 + index; }
      if (field.name === 'pipeline') { return `chembl_pipeline_${index}`; }
      if (field.name === 'run_type') { return 'backfill'; }
      return 'success';
    }),
    getLinks: field.name === 'Overview' ? (({ valueRowIndex }: { valueRowIndex: number }) => [
      { href: `/d/bioetl-overview-v2/3-run-overview?var-run_id=${runIds[valueRowIndex]}`, title: 'Open Run Overview', target: '_self' },
    ]) as Field['getLinks'] : undefined,
  }));
  const options = { ...panel.options, sortBy: [{ displayName: 'Started (browser time)', desc: true }] };
  render(<AdaptiveTable {...panel} width={1238} options={options} />);

  const table = screen.getByRole('table', { name: 'Compare recent runs' });
  const rows = within(table).getAllByRole('row').slice(1);
  expect(rows).toHaveLength(20);
  const pipelineCell = within(rows[0]).getAllByRole('cell')[1];
  expect(pipelineCell.textContent).toBe('chembl_pipeline_19');
  expect(pipelineCell.querySelectorAll('wbr')).toHaveLength(2);
  expect(rows[19]).toHaveTextContent('chembl_pipeline_0');
  expect(rows[4]).toHaveTextContent('1015');
  expect(rows[4]).toHaveTextContent('success');
  expect(within(rows[4]).getByRole('link', { name: 'Open Run Overview' })).toHaveAttribute(
    'href', `/d/bioetl-overview-v2/3-run-overview?var-run_id=${runIds[15]}`
  );
  fireEvent.click(within(rows[4]).getByRole('button', { name: 'Details for 00000015' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(runIds[15])).toBeInTheDocument();
  expect(dialog.getByText('backfill')).toBeInTheDocument();
  expect(screen.queryByRole('navigation', { name: 'Catalog pagination' })).not.toBeInTheDocument();
});

it.each([
  [1280, 799, 'runs', 'compact'],
  [1023, 1238, 'runs', 'compact'],
  [1280, 800, 'runs', 'comparison'],
  [1280, 860, 'runs', 'comparison'],
  [1366, 1280, 'runs', 'wide'],
  [1280, 1238, 'rows', 'compact'],
] as const)('uses the expected mode at viewport %i and panel width %i for %s', (screenWidth, width, viewMode, mode) => {
  viewport(screenWidth);
  const panel = props();
  const view = render(<AdaptiveTable {...panel} width={width} options={{ ...panel.options, viewMode }} />);
  expect(view.container.querySelector('[data-bioetl-adaptive-table]')).toHaveAttribute('data-bioetl-adaptive-table', mode);
});

it('keeps comparison mode when a vertical scrollbar reduces the available content width', () => {
  viewport(1280);
  const original = window.ResizeObserver;
  let measure: ResizeObserverCallback | undefined;
  const observer = {
    observe: jest.fn(),
    unobserve: jest.fn(),
    disconnect: jest.fn(),
  };
  window.ResizeObserver = jest.fn((callback: ResizeObserverCallback) => {
    measure = callback;
    return observer;
  });
  try {
    const view = render(<AdaptiveTable {...props()} width={800} />);
    const table = view.container.querySelector('[data-bioetl-adaptive-table]');
    Object.defineProperties(table, {
      offsetWidth: { value: 800 },
      clientWidth: { value: 785 },
      clientHeight: { value: 340 },
    });
    act(() => measure?.([], observer));
    expect(table).toHaveAttribute('data-bioetl-adaptive-table', 'comparison');
    expect(screen.getByRole('table', { name: 'Compare recent runs' })).toBeInTheDocument();
  } finally {
    window.ResizeObserver = original;
  }
});

function props(): PanelProps<AdaptiveTableOptions> {
  const frame: DataFrame = {
    length: ids.length,
    fields: [
      ...names.map((name) => ({
        name,
        type: 'string' as FieldType,
        config: {},
        values: name === 'Run ID' ? ids.map((id) => id.slice(0, 8)) : [`${name} one`, `${name} two`, `${name} three`],
      })),
      { name: 'run_id', type: 'string' as FieldType, values: ids, config: { custom: { hidden: true } } },
      { name: 'pipeline', type: 'string' as FieldType, values: ['chembl_assay', 'chembl_assay', 'chembl_assay'], config: { custom: { hidden: true } } },
      { name: 'run_type', type: 'string' as FieldType, values: ['backfill', 'backfill', 'backfill'], config: { custom: { hidden: true } } },
    ],
  };
  frame.fields.find((f) => f.name === 'Run ID')!.getLinks = (({ valueRowIndex }: { valueRowIndex: number }) => [
    { href: `/d/run?var-run_id=${ids[valueRowIndex]}`, title: 'Select this run', target: '_self' },
    { href: `/report/${ids[valueRowIndex]}`, title: 'Open report', target: '_self' },
  ]) as Field['getLinks'];
  return {
    title: 'Inspect Recent Runs',
    data: { state: 'Done' as LoadingState, series: [frame] },
    options: { ...defaultOptions, viewMode: 'runs' },
    width: 468,
    height: 340,
    replaceVariables: () => 'scope-a',
    fieldConfig: { defaults: {}, overrides: [] },
  } as unknown as PanelProps<AdaptiveTableOptions>;
}

it.each([683, 960])('keeps compact row actions bound to the displayed run at %i CSS pixels', async (width) => {
  viewport(width);
  const panel = props();
  panel.replaceVariables = () => `workflow|chembl_assay|backfill|${ids[2]}`;
  panel.options.compactFields = ['Overview', 'Started (browser time)', 'Pipeline', 'Run ID'];
  const fields = panel.data.series[0].fields;
  fields.find((field) => field.name === 'Started')!.config.displayName = 'Started (browser time)';
  const destinations: Record<string, Array<{ uid: string; title: string; viewPanel?: string }>> = {
    'Run ID': [
      { uid: 'bioetl-run-explorer-v1', title: 'Select this run' },
      { uid: 'bioetl-control-plane-v1', title: 'Saved Evidence', viewPanel: '9418' },
      { uid: 'bioetl-dq-v2', title: 'Open Data Quality' },
    ],
    Overview: [{ uid: 'bioetl-overview-v2', title: 'Open Run Overview' }],
    'Replay Readiness': [{ uid: 'bioetl-control-plane-v1', title: 'Open Replay Readiness' }],
  };
  for (const [name, targets] of Object.entries(destinations)) {
    const field = fields.find((item) => item.name === name)!;
    field.getLinks = (({ valueRowIndex }: { valueRowIndex: number }) => targets.map(({ uid, title, viewPanel }) => ({
      title,
      href: `/d/${uid}?var-run_id=${ids[valueRowIndex]}&var-pipeline=chembl_assay&var-workflow=workflow&var-run_type=backfill&from=now-5m&to=now${viewPanel ? `&viewPanel=${viewPanel}` : ''}`,
      target: '_self',
    }))) as Field['getLinks'];
  }
  render(<AdaptiveTable {...panel} width={width} />);
  for (const [index, suffix] of ['one', 'two'].entries()) {
    if (index) {
      fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
    }
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    const dialog = within(await screen.findByRole('dialog'));
    for (const [name, uid] of [
      [`Overview ${suffix}`, 'bioetl-overview-v2'],
      ['Saved Evidence', 'bioetl-control-plane-v1'],
      ['Open Data Quality', 'bioetl-dq-v2'],
      [`Replay Readiness ${suffix}`, 'bioetl-control-plane-v1'],
    ]) {
      const link = dialog.getByRole('link', { name });
      const url = new URL(link.getAttribute('href')!, 'https://example.org');
      expect(url.pathname).toBe(`/d/${uid}`);
      expect(url.searchParams.getAll('var-run_id')).toEqual([ids[index]]);
      expect(url.searchParams.get('viewPanel')).toBe(name === 'Saved Evidence' ? '9418' : null);
      expect(link.tabIndex).toBe(0);
      link.focus();
      expect(link).toHaveFocus();
    }
    fireEvent.click(dialog.getByRole('button', { name: 'Close' }));
  }
});

it('keeps complete provider-qualified pipelines and links across compact catalog pages', () => {
  viewport(683);
  const panel = props();
  panel.options.compactFields = ['Pipeline', 'Run ID', 'Overview'];
  const pipelines = ['chembl_publication', 'pubmed_publication', 'openalex_publication',
    'crossref_publication', 'chembl_publication_publication', 'chembl_publication_similarity'];
  const frame = panel.data.series[0];
  const uuids = pipelines.map((_, row) => `0000000${row}-c5e4-5d67-ad8c-37b492404fde`);
  const overviewUrl = (row: number) =>
    `/d/bioetl-overview-v2/3-run-overview?var-pipeline=${pipelines[row]}&var-run_id=${uuids[row]}`;
  frame.length = pipelines.length;
  for (const field of frame.fields) {
    field.getLinks = undefined;
    field.values = pipelines.map((pipeline, row) => {
      if (field.name === 'pipeline' || field.name === 'Pipeline') { return pipeline; }
      if (field.name === 'run_id') { return uuids[row]; }
      if (field.name === 'Run ID') { return uuids[row].slice(0, 8); }
      return 'success';
    });
    if (field.name === 'Pipeline') {
      field.name = 'pipeline_label';
      field.config.displayName = 'Pipeline';
    }
    if (field.name === 'Overview') {
      field.getLinks = (({ valueRowIndex }: { valueRowIndex: number }) => [
        { href: overviewUrl(valueRowIndex), title: 'Open Run Overview', target: '_self' },
      ]) as Field['getLinks'];
    }
  }
  render(<AdaptiveTable {...panel} width={567} />);
  for (const [index, pipeline] of pipelines.entries()) {
    if (index > 0) { fireEvent.click(screen.getByRole('button', { name: 'Next run' })); }
    const cell = screen.getByRole('rowheader', { name: 'Pipeline' }).nextElementSibling!;
    expect(cell.textContent).toBe(pipeline);
    expect(cell.querySelectorAll('wbr')).toHaveLength(pipeline.split('_').length - 1);
    for (const br of cell.querySelectorAll('wbr')) {
      expect(br.previousSibling?.textContent).toMatch(/_$/);
    }
    expect(screen.getByRole('link', { name: 'Open Run Overview' })).toHaveAttribute('href', overviewUrl(index));
  }
  expect(screen.getByRole('button', { name: 'Next run' })).toBeDisabled();
  expect(frame.fields.find(field => field.name === 'pipeline')!.values).toEqual(pipelines);
});

it('keeps all ten fields and every returned run accessible without widening the compact view', () => {
  render(<AdaptiveTable {...props()} />);
  const table = screen.getByRole('table', { name: 'Selected catalog row' });
  for (const name of names) {
    expect(within(table).getByRole('rowheader', { name })).toBeInTheDocument();
  }
  expect(screen.getByRole('link', { name: `Select this run ${ids[0]}` })).toHaveAttribute('href', `/d/run?var-run_id=${ids[0]}`);
  expect(screen.getByRole('button', { name: 'Previous run' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
  fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
  expect(screen.getByText('3 / 3')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Next run' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const modal = screen.getByRole('dialog', { name: 'Run details' });
  expect(within(modal).getByText(ids[2])).toBeInTheDocument();
  expect(within(modal).getByText('backfill')).toBeInTheDocument();
  expect(within(modal).getByText('Full pipeline')).toBeInTheDocument();
  expect(within(modal).getByText('chembl_assay')).toBeInTheDocument();
  expect(within(modal).getByRole('link', { name: `Select this run ${ids[2]}` })).toHaveAttribute('href', `/d/run?var-run_id=${ids[2]}`);
  expect(within(modal).getByRole('link', { name: 'Open report' })).toHaveAttribute('href', `/report/${ids[2]}`);
});

it('shows report identity and status source in run Details', () => {
  const panel = props();
  const frame = panel.data.series[0];
  frame.fields.push(
    { name: 'report_label', type: 'string' as FieldType, config: { custom: { hidden: true } }, values: ['REPORT IDENTITY MISMATCH', 'Open report', 'Open report'] },
    { name: 'status_source', type: 'string' as FieldType, config: { custom: { hidden: true } }, values: ['identity_mismatch', 'report_identity', 'report_identity'] },
    { name: 'identity_check', type: 'string' as FieldType, config: { custom: { hidden: true } }, values: ['identity_mismatch', 'ok', 'ok'] },
  );
  render(<AdaptiveTable {...panel} />);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const modal = screen.getByRole('dialog', { name: 'Run details' });
  expect(within(modal).getByText('REPORT IDENTITY MISMATCH')).toBeInTheDocument();
  expect(within(modal).getAllByText('identity_mismatch')).toHaveLength(2);
});

it.each([true, false])('separates selecting a run from the report action when report available=%s', (available) => {
  viewport(662);
  const panel = props();
  const frame = panel.data.series[0];
  const runField = frame.fields.find((field) => field.name === 'Run ID')!;
  runField.getLinks = () => [
    { href: `/d/run?var-run_id=${ids[0]}`, title: 'Select this run', target: '_self', origin: runField },
    { href: `/report/${ids[0]}`, title: available ? 'Open report' : 'REPORT MISSING', target: '_self', origin: runField },
  ];
  render(<AdaptiveTable {...panel} width={600} />);
  const selection = screen.getByRole('link', { name: `Select this run ${ids[0]}` });
  expect(selection).toHaveAttribute('href', `/d/run?var-run_id=${ids[0]}`);
  selection.focus();
  expect(selection).toHaveFocus();
  expect(selection).toHaveAttribute('data-run-id', ids[0]);
  expect(selection).toHaveAttribute('title', `Select this run · ${ids[0]}`);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Run details' }));
  if (available) {
    expect(dialog.getByRole('link', { name: 'Open report' })).toHaveAttribute('href', `/report/${ids[0]}`);
  } else {
    expect(dialog.getByText('REPORT MISSING — final report unavailable')).toBeInTheDocument();
    expect(dialog.queryByRole('link', { name: 'Open report' })).not.toBeInTheDocument();
    expect(dialog.getByRole('link', { name: 'Check report availability' })).toHaveAttribute('href', `/report/${ids[0]}`);
  }
});

it('keeps a 1920-pixel display at 200 percent zoom readable at 960 CSS pixels', () => {
  viewport(960);
  render(<AdaptiveTable {...props()} width={628} />);
  expect(screen.getByRole('table', { name: 'Selected catalog row' })).toBeInTheDocument();
  expect(screen.getAllByRole('rowheader')).toHaveLength(10);
  expect(screen.queryByTestId('native-table')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(within(screen.getByRole('dialog')).getByText(ids[0])).toBeInTheDocument();
});

it('returns to the native table at a wide size without dropping fields or identity metadata', () => {
  const panelProps = props();
  const view = render(<AdaptiveTable {...panelProps} />);
  viewport(1920);
  view.rerender(<AdaptiveTable {...panelProps} width={1500} />);
  const table = screen.getByTestId('native-table');
  for (const name of names) {
    expect(table).toHaveTextContent(name);
  }
  expect(table).not.toHaveTextContent('run_id');
  expect(table).not.toHaveTextContent('run_type');
  expect(panelProps.data.series[0].fields.find((field) => field.name === 'run_id')?.values).toEqual(ids);
  expect(panelProps.data.series[0].fields.find((field) => field.name === 'Run ID')?.getLinks?.({ valueRowIndex: 2 })[0].href).toBe(`/d/run?var-run_id=${ids[2]}`);
  expect(screen.queryByRole('navigation', { name: 'Catalog pagination' })).not.toBeInTheDocument();
});

it('keeps a desktop panel constrained by the navigation menu readable', () => {
  viewport(1366);
  const panelProps = props();
  render(<AdaptiveTable {...panelProps} width={784} options={{ ...panelProps.options, compactFields: ['Provider', 'Pipeline', 'Run ID', 'Overview'] }} />);
  expect(screen.getAllByRole('rowheader')).toHaveLength(4);
  expect(screen.queryByTestId('native-table')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(within(screen.getByRole('dialog')).getByText(ids[1])).toBeInTheDocument();
  expect(within(screen.getByRole('dialog')).getByText('Saved Evidence')).toBeInTheDocument();
});

it('uses explicitly requested hidden metadata in the compact summary without revealing wide columns', () => {
  viewport(1366);
  const panelProps = props();
  const provider = panelProps.data.series[0].fields.find((field) => field.name === 'Provider')!;
  provider.config.custom = { hidden: true };
  const options = { ...panelProps.options, compactFields: ['Provider', 'Pipeline', 'Run ID', 'Overview'] };
  const view = render(<AdaptiveTable {...panelProps} width={799} options={options} />);
  expect(screen.getByRole('rowheader', { name: 'Provider' })).toBeInTheDocument();
  expect(screen.getByText('Provider one')).toBeInTheDocument();
  expect(screen.queryByText('UNKNOWN · Required fields unavailable')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
  expect(screen.getByText('Provider two')).toBeInTheDocument();
  viewport(1920);
  view.rerender(<AdaptiveTable {...panelProps} width={1500} options={options} />);
  expect(screen.getByTestId('native-table')).not.toHaveTextContent('Provider');
  expect(provider.config.custom.hidden).toBe(true);
});

it('keeps a genuinely missing required Provider unavailable at the desktop compact boundary', () => {
  viewport(1366);
  const panelProps = props();
  panelProps.data.series[0].fields = panelProps.data.series[0].fields.filter((field) => field.name !== 'Provider');
  render(<AdaptiveTable {...panelProps} width={799}
    options={{ ...panelProps.options, compactFields: ['Provider', 'Pipeline', 'Run ID', 'Overview'] }} />);
  expect(screen.getByText('UNKNOWN · Required fields unavailable')).toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it.each(['displayName', 'displayNameFromDS'] as const)('uses Grafana %s labels and keeps hidden identity out of the summary', (property) => {
  const panelProps = props();
  const frame = panelProps.data.series[0];
  frame.fields[0].config[property] = 'Workflow';
  frame.fields[0].name = 'workflow_id';
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getByRole('rowheader', { name: 'Workflow' })).toBeInTheDocument();
  expect(screen.queryByRole('rowheader', { name: 'workflow_id' })).not.toBeInTheDocument();
  expect(screen.queryByRole('rowheader', { name: 'run_id' })).not.toBeInTheDocument();
});

it('retains datasource aliases in the wide grid without renaming its raw identity fields', () => {
  viewport(1920);
  const panelProps = props();
  const field = panelProps.data.series[0].fields[0];
  field.name = 'workflow_id';
  field.config.displayNameFromDS = 'Workflow';
  render(<AdaptiveTable {...panelProps} width={1500} />);
  expect(screen.getByTestId('native-table')).toHaveTextContent('Workflow');
  expect(screen.getByTestId('native-table')).not.toHaveTextContent('workflow_id');
  expect(field.name).toBe('workflow_id');
  expect(field.config.displayName).toBeUndefined();
});

it('clears an old page and full detail when the dashboard scope changes', () => {
  const panelProps = props();
  const view = render(<AdaptiveTable {...panelProps} />);
  fireEvent.click(screen.getByRole('button', { name: 'Next run' }));
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  view.rerender(<AdaptiveTable {...panelProps} replaceVariables={() => 'scope-b'} />);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByText('1 / 3')).toBeInTheDocument();
});

it('keeps Details open when a replacement frame retains the same row', () => {
  const panel = props();
  const frame = panel.data.series[0];
  const view = render(<AdaptiveTable {...panel} />);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const details = screen.getByRole('dialog');
  const snapshot = details.textContent;
  const duplicate = { ...frame, fields: frame.fields.map((field) => ({ ...field, values: [...field.values] })) };
  view.rerender(<AdaptiveTable {...panel} data={{ ...panel.data, series: [duplicate] }} />);
  expect(screen.getByRole('dialog')).toBe(details);
  expect(details.textContent).toBe(snapshot);
});

it('closes details when evidence without run_id is replaced or reordered', () => {
  const panel = props();
  panel.options = { ...panel.options, viewMode: 'rows' };
  const frame: DataFrame = { length: 2, fields: [{
    name: 'Signal', type: 'string' as FieldType, config: {}, values: ['lag', 'backlog'],
  }] };
  const view = render(<AdaptiveTable {...panel} data={{ ...panel.data, series: [frame] }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(within(screen.getByRole('dialog')).getByText('lag')).toBeInTheDocument();
  const refreshed = { ...frame, fields: frame.fields.map((field) => ({ ...field, values: ['backlog', 'lag'] })) };
  view.rerender(<AdaptiveTable {...panel} data={{ ...panel.data, series: [refreshed] }} />);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByText('backlog')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(within(screen.getByRole('dialog')).getByText('backlog')).toBeInTheDocument();
  view.rerender(<AdaptiveTable {...panel} data={{ ...panel.data, series: [frame] }} />);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('replaces previous successful data with a visible source error and removes old details', () => {
  const panelProps = props();
  const view = render(<AdaptiveTable {...panelProps} />);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  view.rerender(<AdaptiveTable {...panelProps} data={{ ...panelProps.data, state: 'Error' as LoadingState, errors: [{ message: 'backend unavailable' }] }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('Source unavailable · backend unavailable');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('keeps empty results distinct from a successful state and from a loading request', () => {
  const panelProps = props();
  const view = render(<AdaptiveTable {...panelProps} data={{ ...panelProps.data, series: [] }} />);
  expect(screen.getByText('UNKNOWN · No matching data')).toBeInTheDocument();
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  view.rerender(<AdaptiveTable {...panelProps} data={{ ...panelProps.data, state: 'Loading' as LoadingState }} />);
  expect(screen.getByRole('status')).toHaveTextContent('Loading');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

it('reports a failed request even when Grafana provides no error details', () => {
  const panelProps = props();
  render(<AdaptiveTable {...panelProps} data={{ ...panelProps.data, state: 'Error' as LoadingState, errors: undefined }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('Source unavailable · Query failed');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

it('does not count a valid-empty sentinel as a launch or offer actions for a missing identity', () => {
  const panelProps = props();
  const frame = panelProps.data.series[0];
  frame.length = 1;
  for (const field of frame.fields) {
    field.values = [field.name === 'Pipeline' ? 'VALID EMPTY' : ''];
  }
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getByText('VALID EMPTY · No matching launches')).toBeInTheDocument();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
});

it('reports a source identity mismatch on an empty catalog', () => {
  const panel = props();
  panel.data.series[0] = {
    length: 1,
    fields: [
      { name: 'catalog_label', type: 'string' as FieldType, config: { displayName: 'Pipeline' }, values: ['VALID EMPTY'] },
      { name: 'index_label', type: 'string' as FieldType, config: { displayName: 'Overview' }, values: ['SOURCE IDENTITY MISMATCH'] },
    ],
  };
  render(<AdaptiveTable {...panel} />);
  expect(screen.getByRole('status')).toHaveTextContent('SOURCE IDENTITY MISMATCH · No matching launches');
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('retains a matching launch and displays an independent source identity warning', () => {
  const panel = props();
  panel.data.series[0].fields.push({
    name: 'report_label',
    type: 'string' as FieldType,
    config: {},
    values: Array(panel.data.series[0].length).fill('SOURCE IDENTITY MISMATCH · Open report'),
  });
  render(<AdaptiveTable {...panel} />);
  expect(screen.getByRole('status')).toHaveTextContent('SOURCE IDENTITY MISMATCH');
  expect(screen.getByRole('table')).toBeInTheDocument();
});

describe.each([[662, 600], [1280, 1050], [1920, 1550]])('catalog refresh status at viewport %i', (screenWidth, width) => {
  const at = '2026-12-21T12:00:00+00:00';

  it('shows the stale empty sentinel and its timestamp without run actions', () => {
    viewport(screenWidth);
    const panel = props();
    panel.data.series[0] = {
      length: 1,
      fields: [
        { name: 'catalog_label', type: 'string' as FieldType, config: { displayName: 'Pipeline' }, values: ['STALE · REFRESH FAILED'] },
        { name: 'index_label', type: 'string' as FieldType, config: { displayName: 'Overview' }, values: [`Last success ${at}`] },
      ],
    };
    render(<AdaptiveTable {...panel} width={width} />);
    expect(screen.getByRole('status')).toHaveTextContent(`STALE · REFRESH FAILED · Last success ${at}`);
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('retains the timestamp with an existing run and clears it on successful refresh', () => {
    viewport(screenWidth);
    const panel = props();
    const frame = panel.data.series[0];
    frame.length = 1;
    frame.fields = frame.fields.map((field) => ({ ...field, values: [field.values[0]] }));
    const pipeline = frame.fields.find((field) => field.name === 'Pipeline')!;
    pipeline.values = ['STALE · chembl_assay'];
    const metadata: Field = {
      name: 'report_label', type: 'string' as FieldType, config: { custom: { hidden: true } },
      values: [`REFRESH FAILED · Last success ${at} · Open report`],
    };
    frame.fields.push(metadata);
    const view = render(<AdaptiveTable {...panel} width={width} />);
    expect(screen.getByRole('status')).toHaveTextContent(`STALE · REFRESH FAILED · Last success ${at}`);
    if (screenWidth < 1366) {
      expect(screen.getByText('STALE · chembl_assay')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: `Select this run ${ids[0]}` })).toHaveAttribute('href', `/d/run?var-run_id=${ids[0]}`);
    }
    const freshFrame = {
      ...frame,
      fields: frame.fields.map((field) => field === pipeline
        ? { ...field, values: ['chembl_assay'] }
        : field === metadata ? { ...field, values: ['Open report'] } : field),
    };
    view.rerender(<AdaptiveTable {...panel} data={{ ...panel.data, series: [freshFrame] }} width={width} />);
    expect(screen.queryByText(/STALE · REFRESH FAILED/)).not.toBeInTheDocument();
  });
});

describe.each([683, 1920])('run index at viewport %i', (width) => {
  it.each(['TREE_MISSING', 'LAYOUT_UNHEALTHY', 'IDENTITY_UNHEALTHY'])('retains %s without offering an action', (reason) => {
    viewport(width);
    const panelProps = props();
    const frame = panelProps.data.series[0];
    frame.length = 1;
    for (const field of frame.fields) {
      field.values = [field.name === 'Overview' || field.name === 'Pipeline' ? reason : ''];
    }
    render(<AdaptiveTable {...panelProps} width={width} />);
    expect(screen.getByRole('alert')).toHaveTextContent(reason);
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});

it('keeps secondary evidence in details when the compact summary selects fewer fields', () => {
  const panelProps = props();
  panelProps.options = { ...panelProps.options, viewMode: 'rows', compactFields: ['Pipeline', 'Overview'] };
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getAllByRole('rowheader')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Next row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const modal = screen.getByRole('dialog', { name: 'Full context' });
  expect(within(modal).getByText('Saved Evidence')).toBeInTheDocument();
  expect(within(modal).getByText(ids[1])).toBeInTheDocument();
  expect(within(modal).getByRole('link', { name: 'Open report' })).toHaveAttribute('href', `/report/${ids[1]}`);
});

it.each([['Signal', 'Object'], ['Signal']])('retains hidden ranked-suspect metadata in row Details: %p', (...compactFields) => {
  const panel = props();
  panel.id = 2010;
  panel.options = { ...panel.options, viewMode: 'rows', compactFields };
  const metadata: Record<string, string> = { Pipeline: 'chembl_activity', Provider: 'chembl', Domain: 'provider' };
  panel.data.series[0] = { length: 1, fields: ['Signal', 'Object', ...Object.keys(metadata)].map((name) => ({
    name, type: 'string' as FieldType,
    config: { custom: { hidden: name in metadata } },
    values: [metadata[name] ?? name + ' value'],
  })) };
  render(<AdaptiveTable {...panel} />);
  expect(screen.getAllByRole('rowheader')).toHaveLength(compactFields.length);
  expect(screen.queryByText('chembl_activity')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const dialog = screen.getByRole('dialog', { name: 'Full context' });
  for (const [name, value] of Object.entries(metadata)) {
    expect(within(dialog).getByText(name)).toBeInTheDocument();
    expect(within(dialog).getByText(value)).toBeInTheDocument();
  }
});

it('uses wide comparison for current evidence and keeps routing keys out of compact details', () => {
  const panel = props();
  const rows = panel.data.series[0];
  rows.fields.push({ name: 'history_key', type: 'string' as FieldType,
    config: { custom: { hidden: true } }, values: ids.map(id => 'history:' + id) });
  panel.options = { ...panel.options, viewMode: 'rows', compactFields: ['Pipeline', 'Overview'],
    compactViewportOnly: true, hiddenDetailFields: ['history_key'] };
  viewport(1280);
  render(<AdaptiveTable {...panel} width={975} />);
  const wide = screen.getByTestId('native-table');
  expect(wide).toHaveAttribute('data-row-count', '3');
  expect(wide).toHaveAttribute('data-pagination', 'false');
  expect(wide).not.toHaveTextContent('history_key');
  viewport(640);
  expect(screen.getAllByRole('rowheader')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(screen.getByRole('dialog')).not.toHaveTextContent('history_key');
});

it('reports an incomplete required summary rather than rendering partial success', () => {
  const panelProps = props();
  panelProps.options = { ...panelProps.options, viewMode: 'rows', compactFields: ['Pipeline', 'Missing required status'] };
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getByText('UNKNOWN · Required fields unavailable')).toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('shows complete object values instead of an object placeholder', () => {
  const panelProps = props();
  panelProps.data.series[0].fields.find((field) => field.name === 'Pipeline')!.values[0] = { name: 'pipeline-a', stages: ['bronze', 'silver'] };
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getByText('{"name":"pipeline-a","stages":["bronze","silver"]}')).toBeInTheDocument();
  expect(screen.queryByText('[object Object]')).not.toBeInTheDocument();
});

it('keeps a nonserializable value unknown without crashing the remaining record', () => {
  const panelProps = props();
  const cyclic: Record<string, unknown> = {};
  cyclic.self = cyclic;
  panelProps.data.series[0].fields.find((field) => field.name === 'Pipeline')!.values[0] = cyclic;
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getByText('UNKNOWN')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: `Select this run ${ids[0]}` })).toHaveAttribute('href', `/d/run?var-run_id=${ids[0]}`);
});

it.each([
  [123, '123'],
  [false, 'false'],
  [BigInt(23), '23'],
  [Symbol('value'), 'Symbol(value)'],
])('retains the primitive cell value %p as %s', (value, text) => {
  const panelProps = props();
  panelProps.data.series[0].fields.find((field) => field.name === 'Pipeline')!.values[0] = value;
  render(<AdaptiveTable {...panelProps} />);
  expect(screen.getByText(text as string)).toBeInTheDocument();
});

it('keeps DQ status and its full reason accessible at 200 percent CSS width', () => {
  viewport(683);
  const panel = props();
  panel.options = { ...panel.options, viewMode: 'record', compactFields: ['Processing', 'Overall verdict', 'Trust'] };
  panel.data.series[0] = { length: 1, fields: ['Processing', 'Overall verdict', 'Trust', 'Reason'].map((name) => ({
    name, type: 'string' as FieldType, config: {}, values: [name === 'Processing' ? 'SUCCESS' : name === 'Reason' ? 'Saved run evidence; CURRENT coverage is separate' : 'OK'],
  })) };
  render(<AdaptiveTable {...panel} width={585} height={170} />);
  expect(screen.getByRole('rowheader', { name: 'Overall verdict' })).toBeInTheDocument();
  expect(screen.getByText('SUCCESS')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Open full details' }));
  expect(within(screen.getByRole('dialog')).getByText('Saved run evidence; CURRENT coverage is separate')).toBeInTheDocument();
});

it.each([1484, 683])('provides an explicit long-reason action and restores focus at width %i', (width) => {
  viewport(width);
  const panel = props();
  const reasons = ['Runtime: no ledger', 'Control Plane: no manifest', 'Data Quality: absent checks',
    'Provider: no observation', 'Gold: unknown counts', 'Workflow: no saved result'].join('; ');
  panel.options = { ...panel.options, viewMode: 'record', compactFields: ['Data Quality', 'DQ reason'],
    reasonDetailFields: ['DQ reason', 'Run reason'] };
  panel.data.series[0] = { length: 1, fields: [
    { name: 'Data Quality', type: 'string' as FieldType, config: {}, values: ['INCOMPLETE'] },
    { name: 'DQ reason', type: 'string' as FieldType, config: {}, values: ['Missing journal'] },
    { name: 'Run reason', type: 'string' as FieldType, config: {}, values: [reasons] },
  ] };
  render(<AdaptiveTable {...panel} width={width - 80} height={190} />);
  const action = screen.getByRole('button', { name: 'Read full reasons' });
  action.focus();
  fireEvent.click(action);
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(reasons)).toBeInTheDocument();
  expect(dialog.getByText('Missing journal')).toBeInTheDocument();
  fireEvent.click(dialog.getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(action).toHaveFocus();
});

it.each([1484, 683])('does not add a full-reason action for short explanations at width %i', (width) => {
  viewport(width);
  const panel = props();
  panel.options = { ...panel.options, viewMode: 'record', compactFields: ['DQ reason'],
    reasonDetailFields: ['DQ reason', 'Run reason'] };
  panel.data.series[0] = { length: 1, fields: ['DQ reason', 'Run reason'].map((name) => ({
    name, type: 'string' as FieldType, config: {}, values: ['Processing completed'],
  })) };
  render(<AdaptiveTable {...panel} width={width - 80} height={190} />);
  expect(screen.queryByRole('button', { name: 'Read full reasons' })).not.toBeInTheDocument();
});

it.each([
  ['https://github.com/SatoryKono/BioactivityDataAcquisition/UNKNOWN%20required%20evidence', false],
  ['', false],
  ['https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/docs/04-reference/passports/workflows/chembl.md', true],
])('filters missing passport action and retains full hidden metadata: %s', (href, valid) => {
  const panel = props();
  const frame = panel.data.series[0];
  for (const field of frame.fields) {
    if (['Workflow', 'Provider', 'Duration', 'Saved Evidence', 'Data Quality'].includes(field.name)) {
      field.config.custom = { hidden: true };
    }
  }
  frame.fields.find((field) => field.name === 'Run ID')!.getLinks = (({ valueRowIndex }: { valueRowIndex: number }) => [
    { href: '/d/run?var-run_id=' + ids[valueRowIndex], title: 'Select this run', target: '_self' },
    { href, title: 'Workflow passport', target: '_blank' },
  ]) as Field['getLinks'];
  panel.options.compactFields = ['Provider', 'Pipeline', 'Run ID', 'Overview'];
  render(<AdaptiveTable {...panel} />);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText('Duration one')).toBeInTheDocument();
  const passport = within(dialog).queryByRole('link', { name: 'Workflow passport' });
  if (valid) { expect(passport).toHaveAttribute('href', href); }
  else { expect(passport).not.toBeInTheDocument(); }
  expect(within(dialog).getByRole('link', { name: `Select this run ${ids[0]}` })).toHaveAttribute('href', '/d/run?var-run_id=' + ids[0]);
});

it('keeps the primary Overview action and copyable UTC start in the narrow catalog', () => {
  const panel = props();
  const fields = panel.data.series[0].fields;
  const started = fields.find((field) => field.name === 'Started')!;
  const sourceTime = '2026-12-08T16:05:29.021118+03:00';
  started.config.displayName = 'Started (browser time)';
  started.values[0] = Date.parse(sourceTime);
  fields.push({
    name: 'started_at_iso', type: 'string' as FieldType, values: [sourceTime],
    config: { custom: { hidden: true } },
  });
  const overview = fields.find((field) => field.name === 'Overview')!;
  overview.getLinks = () => [{ href: '/d/overview?var-run_id=' + ids[0], title: 'Open Run Overview', target: '_self', origin: overview }];
  panel.options.compactFields = ['Started (browser time)', 'Pipeline', 'Run ID', 'Overview'];

  render(<AdaptiveTable {...panel} />);
  expect(screen.getByRole('link', { name: 'Open Run Overview' }))
    .toHaveAttribute('href', '/d/overview?var-run_id=' + ids[0]);
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Run details' }));
  expect(dialog.getByText('Started (UTC)')).toBeInTheDocument();
  expect(dialog.getByText('2026-12-08T13:05:29.021118Z')).toBeInTheDocument();
});
