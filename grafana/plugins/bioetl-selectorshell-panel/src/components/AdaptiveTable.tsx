import React, { useLayoutEffect, useMemo, useState, useSyncExternalStore } from 'react';
import type { DataFrame, Field, PanelProps } from '@grafana/data';
import { Button, Modal } from '@grafana/ui';
import { TableNG as Table } from '@grafana/ui/unstable';
import { css } from '@emotion/css';

import type { AdaptiveTableOptions } from '../adaptive-types';

const shell = css`
  width: 100%;
  height: 100%;
  font-size: 16px;
  line-height: 20px;
  & a, & button, & [role='gridcell'], & [role='columnheader'] { font-size: 16px; }
`;
const nativeShell = css`
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
`;
const compact = css`
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px;
  box-sizing: border-box;
  & table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  & th, & td { padding: 0 4px; vertical-align: top; text-align: left; overflow-wrap: anywhere; }
  & th { width: 36%; font-weight: 600; }
`;
const runComparison = css`
  overflow: auto;
  box-sizing: border-box;
  & table { width: 100%; table-layout: fixed; border-collapse: collapse; }
  & th, & td {
    padding: 6px 8px;
    text-align: left;
    vertical-align: middle;
    overflow-wrap: anywhere;
    border-bottom: 1px solid color-mix(in srgb, currentColor 18%, transparent);
  }
  & th { font-weight: 600; }
`;
const comparisonWidths = [18, 26, 10, 10, 11, 15, 10];
const summaryTable = css`
  font-size: 16px;
  line-height: 20px;
  width: 100%;
  border-collapse: collapse;
  & th, & td { padding: 2px 3px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
  & tr { border-bottom: 1px solid color-mix(in srgb, currentColor 18%, transparent); }
  & a { text-decoration: underline; }
`;
const summaryCompact = css`
  & thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
  & tbody { display: block; }
  & tr { display: flex; flex-wrap: wrap; gap: 1px 12px; padding: 3px 4px; }
  & td { padding: 0; min-width: 0; }
  & td:nth-child(3) { flex-shrink: 0; max-width: 100%; }
`;

const pager = css`
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
`;
const details = css`
  font-size: 16px;
  line-height: 24px;
  & dl { display: grid; grid-template-columns: minmax(100px, 35%) minmax(0, 1fr); gap: 8px; }
  & dt { font-weight: 600; }
  & dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
`;
const more = css`
  border: 0;
  background: transparent;
  color: inherit;
  padding: 0 4px;
  line-height: 20px;
  font-size: 16px;
  cursor: pointer;
`;
const detailNames: Record<string, string> = { run_id: 'Full Run ID', pipeline: 'Full pipeline', run_type: 'Run Type', workflow_scope: 'Workflow scope' };

function hidden(field: Field): boolean {
  return field.config.custom?.hidden === true || field.config.custom?.hideFrom?.viz === true;
}

function label(field: Field): string {
  return field.config.displayName ?? field.config.displayNameFromDS ?? field.state?.displayName ?? field.name;
}

function subscribeViewport(listener: () => void) {
  window.addEventListener('resize', listener);
  return () => window.removeEventListener('resize', listener);
}

function rawValueText(raw: unknown): string {
  if (typeof raw === 'object') {
    try { return JSON.stringify(raw) ?? 'UNKNOWN'; }
    catch { return 'UNKNOWN'; }
  }
  if (typeof raw === 'string') { return raw; }
  if (typeof raw === 'number' || typeof raw === 'bigint' || typeof raw === 'boolean' || typeof raw === 'symbol') {
    return raw.toString();
  }
  return raw === undefined ? 'undefined' : 'UNKNOWN';
}

function previewText(name: string, full: string, preview: boolean): string {
  if (preview && name === 'Context') { return full.split(' · ')[0]; }
  if (preview && name === 'Value' && full.length > 44) { return `${full.slice(0, 16)}…${full.slice(-12)}`; }
  return full;
}

function valueText(field: Field, row: number): string {
  const raw: unknown = field.values[row];
  if (raw == null) {
    return field.config.noValue ?? 'UNKNOWN';
  }
  const display = field.display?.(raw);
  return display ? `${display.prefix ?? ''}${display.text}${display.suffix ?? ''}` : rawValueText(raw);
}

function usableLink(item: { href?: string; title?: string }): boolean {
  if (!item.href || item.href.includes('${')) { return false; }
  if (item.title === 'Workflow passport') {
    // Grafana can interpolate noValue instead of absent hidden metadata.
    return /^https:\/\/github\.com\/SatoryKono\/BioactivityDataAcquisition\/blob\/main\/docs\/04-reference\/passports\/workflows\/[a-zA-Z0-9%._-]+\.md$/.test(item.href);
  }
  return true;
}

function safeField(field: Field): Field {
  const getLinks = field.getLinks;
  return getLinks ? { ...field, getLinks: (options) => getLinks(options).filter(usableLink) } : field;
}

function Value({ field, row, preview = false, allLinks = false, useLinkTitle = false }: Readonly<{
  field: Field; row: number; preview?: boolean; allLinks?: boolean; useLinkTitle?: boolean;
}>) {
  const full = valueText(field, row);
  // The full value remains in the explicit details view. Do not CSS-clip data.
  const text = previewText(label(field), full, preview);
  const colored = ['color-text', 'color-background'].includes(field.config.custom?.cellOptions?.type);
  const color = colored ? field.display?.(field.values[row])?.color : undefined;
  const links = field.getLinks?.({ valueRowIndex: row })?.filter(usableLink) ?? [];
  const link = links[0];
  return <>
    {link ? <a href={link.href} title={useLinkTitle ? link.title || full : full} target={link.target} rel="noopener noreferrer" style={{ color }}>{text}</a>
      : <span title={full} style={{ color }}>{text}</span>}
    {allLinks ? links.slice(1).map((item) => <React.Fragment key={`${item.title}:${item.href}`}>
      {' · '}<a href={item.href} target={item.target} rel="noopener noreferrer">{item.title}</a>
    </React.Fragment>) : null}
  </>;
}

function orderedRows(frame: DataFrame | undefined, sortBy: AdaptiveTableOptions['sortBy']): number[] {
  const indices = Array.from({ length: frame?.length ?? 0 }, (_, index) => index);
  const sort = sortBy?.[0];
  const field = frame?.fields.find((item) => label(item) === sort?.displayName);
  if (field && sort) {
    indices.sort((left, right) => {
      const a: unknown = field.values[left];
      const b: unknown = field.values[right];
      const cmp = typeof a === 'number' && typeof b === 'number' ? a - b : rawValueText(a).localeCompare(rawValueText(b));
      return sort.desc ? -cmp : cmp;
    });
  }
  return indices;
}

type CompactRowsProps = Readonly<{
  fields: Field[]; row: number; isRuns: boolean; isPaged: boolean; title: string;
  currentPage: number; rowCount: number;
  onPageChange: (page: number) => void; onDetails: (row: number) => void;
}>;

function CompactRows({fields, row, isRuns, isPaged, title, currentPage, rowCount, onPageChange, onDetails}: CompactRowsProps) {
  return (
        <>
          <table aria-label={isRuns ? 'Selected catalog row' : title}>
            <tbody>{fields.map((field, index) => (
              <tr key={field.name}>
                <th scope="row">{label(field)}{!isPaged && index === 0 ? (
                  <button className={more} aria-label="Open full details" title="Full details" onClick={() => onDetails(row)}>⋯</button>
                ) : null}</th>
                <td><Value field={field} row={row} preview={!isRuns} /></td>
              </tr>
            ))}</tbody>
          </table>
          {isPaged ? (
            <nav className={pager} aria-label={isRuns ? 'Catalog pagination' : 'Evidence pagination'}>
              <Button size="sm" variant="secondary" aria-label={isRuns ? 'Previous run' : 'Previous row'} disabled={currentPage === 0} onClick={() => onPageChange(currentPage - 1)}>Previous</Button>
              <span aria-live="polite">{currentPage + 1} / {rowCount}</span>
              <Button size="sm" variant="secondary" onClick={() => onDetails(row)}>Details</Button>
              <Button size="sm" variant="secondary" aria-label={isRuns ? 'Next run' : 'Next row'} disabled={currentPage === rowCount - 1} onClick={() => onPageChange(currentPage + 1)}>Next</Button>
            </nav>
          ) : null}
        </>
  );
}

function SummaryRows({ fields, rows, title, compact }: Readonly<{
  fields: Field[]; rows: number[]; title: string; compact: boolean;
}>) {
  return (
    <table role="table" aria-label={title} className={compact ? `${summaryTable} ${summaryCompact}` : summaryTable}
      data-bioetl-incident-summary={compact ? 'compact' : 'wide'}>
      <thead role="rowgroup">
        <tr role="row">{fields.map((field) => <th role="columnheader" scope="col" key={field.name}>{label(field)}</th>)}</tr>
      </thead>
      <tbody role="rowgroup">
        {rows.map((row) => (
          <tr role="row" key={row}>
            {fields.map((field) => <td role="cell" key={field.name}><Value field={field} row={row} useLinkTitle /></td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RunComparison({ frame, rows, onDetails }: Readonly<{
  frame: DataFrame; rows: number[]; onDetails: (row: number) => void;
}>) {
  const find = (name: string) => frame.fields.find((field) => field.name === name || label(field) === name);
  const started = find('Started (browser time)') ?? find('Started');
  const pipeline = find('pipeline') ?? find('Pipeline');
  const runType = find('run_type');
  const overview = find('Overview');
  const id = find('Run ID');
  const display = (field: Field | undefined, row: number) => field ? valueText(field, row) : 'UNKNOWN';

  return (
    <table aria-label="Compare recent runs">
      <colgroup>{comparisonWidths.map((width, index) => <col key={index} style={{ width: `${width}%` }} />)}</colgroup>
      <thead>
        <tr>
          <th scope="col">{started ? label(started) : 'Started'}</th>
          <th scope="col">Pipeline</th>
          <th scope="col">Run Type</th>
          <th scope="col">Result</th>
          <th scope="col">Run ID</th>
          <th scope="col">Overview</th>
          <th scope="col">Details</th>
        </tr>
      </thead>
      <tbody>{rows.map((row) => {
        const overviewLink = overview?.getLinks?.({ valueRowIndex: row })?.[0];
        const resultColor = overview?.display?.(overview.values[row])?.color;
        const runLabel = display(id, row);
        return (
          <tr key={row}>
            <td>{display(started, row)}</td>
            <td>{display(pipeline, row)}</td>
            <td>{display(runType, row)}</td>
            <td style={{ color: resultColor }}>{display(overview, row)}</td>
            <td>{id ? <Value field={id} row={row} /> : runLabel}</td>
            <td>{overviewLink && <a href={overviewLink.href} target={overviewLink.target} rel="noopener noreferrer">Open Overview</a>}</td>
            <td><Button size="sm" variant="secondary" aria-label={`Details for ${runLabel}`} onClick={() => onDetails(row)}>Details</Button></td>
          </tr>
        );
      })}</tbody>
    </table>
  );
}

function queryStatus(data: PanelProps<AdaptiveTableOptions>['data']): React.ReactNode {
  if (data.state === 'Error' || (data.errors?.length ?? 0) > 0) {
    return <div className={shell} role="alert">Source unavailable · {data.errors?.[0]?.message ?? 'Query failed'}</div>;
  }
  if (data.state === 'Loading' || data.state === 'NotStarted') {
    return <output className={shell} style={{ display: 'block' }}>Loading…</output>;
  }
  return null;
}

function RunDetails({fields, row, isRuns, onDismiss}: Readonly<{
  fields: Field[]; row: number | null; isRuns: boolean; onDismiss: () => void;
}>) {
  if (row === null) { return null; }
  return (
    <Modal title={isRuns ? 'Run details' : 'Full context'} isOpen onDismiss={onDismiss}>
      <div className={details}>
        <dl>{fields.map((field) => (
          <React.Fragment key={field.name}>
            <dt>{detailNames[field.name] ?? label(field)}</dt>
            <dd><Value field={field} row={row} allLinks /></dd>
          </React.Fragment>
        ))}</dl>
      </div>
      <Modal.ButtonRow><Button onClick={onDismiss}>Close</Button></Modal.ButtonRow>
    </Modal>
  );
}

function hasRunIdentity(frame: DataFrame): boolean {
  return Boolean(frame.fields.find((field) => field.name === 'run_id')?.values.some(
    (value) => typeof value === 'string' && value !== '' && value !== '-',
  ));
}

function runsCatalogStatus(frame: DataFrame, isRuns: boolean): React.ReactNode {
  if (!isRuns || hasRunIdentity(frame)) {
    return null;
  }
  const pipeline = frame.fields.find((field) => label(field) === 'Pipeline')?.values[0];
  if (pipeline === 'VALID EMPTY') {
    return <div className={shell}>VALID EMPTY · No matching launches</div>;
  }
  const status = frame.fields.find((field) => field.name === 'status' || label(field) === 'Overview')?.values[0];
  const indexErrors: Record<string, string> = {
    TREE_MISSING: 'Run report directory is missing',
    LAYOUT_UNHEALTHY: 'Run report directory layout is invalid',
    IDENTITY_UNHEALTHY: 'Run report source identity does not match',
  };
  if (typeof status === 'string' && Object.hasOwn(indexErrors, status)) {
    return <div className={shell} role="alert">{status} · {indexErrors[status]}</div>;
  }
  return <div className={shell}>UNKNOWN · No run identity</div>;
}

function resolveSummaryFields(
  frame: DataFrame,
  fields: Field[],
  compactFields: AdaptiveTableOptions['compactFields'],
): Field[] {
  if (!compactFields) {
    return fields;
  }
  return compactFields
    .map((name) => frame.fields.find((field) => label(field) === name))
    .filter((field): field is Field => Boolean(field));
}

function selectDetailFields(
  frame: DataFrame,
  fields: Field[],
  viewMode: AdaptiveTableOptions['viewMode'],
  isRuns: boolean,
): Field[] {
  const identityNames = new Set(['run_id', 'pipeline', 'run_type', 'workflow_scope']);
  const runExtraLabels = new Set(['Workflow', 'Provider', 'Duration', 'Saved Evidence', 'Data Quality']);
  return frame.fields.filter((field) =>
    viewMode === 'rows'
    || fields.includes(field)
    || identityNames.has(field.name)
    || (isRuns && runExtraLabels.has(label(field)))
  );
}

function unchangedRow(before: DataFrame, after: DataFrame, row: number): boolean {
  return row < after.length && before.fields.length === after.fields.length
    && before.fields.every((field, index) => {
      const next = after.fields[index];
      return field.name === next.name && field.type === next.type && label(field) === label(next)
        && Object.is(field.values[row], next.values[row]);
    });
}

type TableMode = 'comparison' | 'compact' | 'wide';

const tableClassName: Record<TableMode, string> = {
  comparison: `${shell} ${runComparison}`,
  compact: `${shell} ${compact}`,
  wide: nativeShell,
};

function tableMode(isRuns: boolean, isPaged: boolean, viewport: number, width: number): TableMode {
  if (isRuns && viewport >= 1024 && width >= 960 && width < 1280) {
    return 'comparison';
  }
  if (viewport < 1024 || (isPaged && width < 1280)) {
    return 'compact';
  }
  return 'wide';
}

function useDetailSelection(rawFrame: DataFrame | undefined) {
  const [selection, setSelection] = useState<{ frame: DataFrame | undefined; row: number | null }>({ frame: rawFrame, row: null });
  let detailRow = selection.row;
  if (selection.frame !== rawFrame) {
    // Identical evidence can be reissued as a new frame while Details is open.
    // A changed row or field must clear the selection before the frame renders.
    if (!selection.frame || !rawFrame || detailRow === null
        || !unchangedRow(selection.frame, rawFrame, detailRow)) {
      detailRow = null;
    }
    setSelection({ frame: rawFrame, row: detailRow });
  }
  const selectRow = (row: number | null) => setSelection({ frame: rawFrame, row });
  return { detailRow, selectRow };
}

function useTableBounds() {
  const [host, setHost] = useState<HTMLDivElement | null>(null);
  const [bounds, setBounds] = useState<{ width: number; height: number; borderWidth: number } | null>(null);
  useLayoutEffect(() => {
    if (!host || typeof ResizeObserver === 'undefined') { return; }
    const observer = new ResizeObserver(() => {
      if (host.clientWidth && host.clientHeight) {
        setBounds({ width: host.clientWidth, height: host.clientHeight, borderWidth: host.offsetWidth });
      }
    });
    observer.observe(host);
    return () => observer.disconnect();
  }, [host]);
  return { setHost, bounds };
}

const AdaptiveTableView: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  const { data, width, height, options, fieldConfig, timeRange } = props;
  const rawFrame = data.series.find((item) => item.length > 0);
  const [page, setPage] = useState(0);
  const { detailRow, selectRow } = useDetailSelection(rawFrame);
  const { setHost, bounds } = useTableBounds();
  const viewport = useSyncExternalStore(subscribeViewport, () => window.innerWidth, () => 1920);
  const frame = useMemo(() => rawFrame ? {
    ...rawFrame, fields: rawFrame.fields.map(safeField),
  } : undefined, [rawFrame]);
  const fields = useMemo(() => frame?.fields.filter((field) => !hidden(field)) ?? [], [frame]);
  const displayFrame = useMemo(() => frame ? {
    ...frame,
    fields: fields.map((field) => ({
      ...field,
      config: { ...field.config, displayName: label(field) },
      state: { ...field.state, displayName: label(field) },
    })),
  } : undefined, [frame, fields]);

  const rowOrder = useMemo(() => orderedRows(frame, options.sortBy), [frame, options.sortBy]);
  const currentPage = Math.min(page, Math.max(0, rowOrder.length - 1));
  const row = rowOrder[currentPage] ?? 0;
  const isRuns = options.viewMode === 'runs';
  // The docked menu can constrain a desktop panel below the readable ten-column width.
  const isPaged = isRuns || options.viewMode === 'rows';
  // The comparison grid can gain a vertical scrollbar. Its border box stays stable.
  const layoutWidth = isRuns ? bounds?.borderWidth : bounds?.width;
  const mode = tableMode(isRuns, isPaged, viewport, layoutWidth ?? width);

  // Supported Grafana versions expose query details through errors. A failed
  // request remains unavailable even when no details accompany its state.
  const status = queryStatus(data);
  if (status !== null) { return status; }
  if (!frame || fields.length === 0) {
    return <div className={shell}>UNKNOWN · No matching data</div>;
  }
  const catalogStatus = runsCatalogStatus(frame, isRuns);
  if (catalogStatus !== null) { return catalogStatus; }
  // Explicit compact summaries may use metadata hidden from the wide table.
  const summaryFields = resolveSummaryFields(frame, fields, options.compactFields);
  const isSummary = options.viewMode === 'summary';
  if ((isSummary || mode === 'compact') && options.compactFields && summaryFields.length !== options.compactFields.length) {
    return <div className={shell}>UNKNOWN · Required fields unavailable</div>;
  }

  if (isSummary) {
    return <SummaryRows fields={summaryFields} rows={rowOrder} title={props.title} compact={(layoutWidth ?? width) < 640} />;
  }

  let table: React.ReactNode;
  if (mode === 'comparison') {
    table = <RunComparison frame={frame} rows={rowOrder} onDetails={selectRow} />;
  } else if (mode === 'compact') {
    table = (
      <CompactRows fields={summaryFields} row={row} isRuns={isRuns} isPaged={isPaged}
        title={props.title} currentPage={currentPage} rowCount={rowOrder.length}
        onPageChange={setPage} onDetails={selectRow} />
    );
  } else {
    table = (
      <Table
        data={displayFrame as DataFrame}
        // PanelProps include the host border. Size the grid from the actual
        // content box, retaining its one-pixel border on each side.
        width={Math.max(0, (bounds?.width ?? width) - 2)}
        height={Math.max(0, (bounds?.height ?? height) - 2)}
        fieldConfig={fieldConfig}
        enablePagination={(isPaged && !isRuns) || options.enablePagination === true || options.footer?.enablePagination === true}
        cellHeight={options.cellHeight}
        noHeader={options.showHeader === false}
        sortBy={options.sortBy}
        noPanelPadding
        contentAwareWidthsEnabled
        preventHorizontalOverflow
        timeRange={timeRange}
      />
    );
  }

  const detailFields = selectDetailFields(frame, fields, options.viewMode, isRuns);
  return (
    <div ref={setHost} className={tableClassName[mode]} data-bioetl-adaptive-table={mode}>
      {table}
      <RunDetails fields={detailFields} row={detailRow} isRuns={isRuns}
        onDismiss={() => selectRow(null)} />
    </div>
  );
};

export const AdaptiveTable: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  const scope = props.replaceVariables('${workflow}|${pipeline}|${run_type}|${run_id}');
  const frame = props.data.series.find((item) => item.length > 0);
  const identities = frame?.fields.find((field) => field.name === 'run_id')?.values.join('|') ?? '';
  // A new scope or request state cannot retain an open detail from an old run.
  return <AdaptiveTableView key={`${scope}|${identities}|${props.data.state}`} {...props} />;
};
