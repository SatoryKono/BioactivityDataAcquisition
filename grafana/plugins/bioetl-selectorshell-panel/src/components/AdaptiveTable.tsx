import React, { useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { DataFrame, Field, PanelProps } from '@grafana/data';
import { Button, Modal, useTheme2 } from '@grafana/ui';
import { TableNG as Table } from '@grafana/ui/unstable';
import { css } from '@emotion/css';

import type { AdaptiveTableOptions } from '../adaptive-types';

const shell = css`
  width: 100%;
  height: 100%;
  font-size: 16px;
  line-height: 20px;
  & a, & button, & [role='gridcell'], & [role='columnheader'] { font-size: 16px; }
  & a:focus-visible, & button:focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 2px;
  }
`;
const nativeShell = css`
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
`;
const catalogNoticeStyle = css`
  display: block;
  flex: 0 0 auto;
  padding: 2px 4px;
  overflow-wrap: anywhere;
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
  box-sizing: border-box;
  & table { width: 100%; table-layout: fixed; border-collapse: collapse; }
  & th, & td {
    padding: 3px 6px;
    text-align: left;
    vertical-align: middle;
    overflow-wrap: anywhere;
    border-bottom: 1px solid color-mix(in srgb, currentColor 18%, transparent);
  }
  & th { font-weight: 600; }
  & tbody tr { height: 42px; }
`;
// Let the pipeline column use the remaining width and wrap at its word breaks.
const comparisonWidths = ['23%', 'auto', '110px', '128px', '132px', '85px'];
const runToken = css`
  white-space: nowrap;
  overflow-wrap: normal;
`;
const runIdentityLink = css`
  position: relative;
  &:focus-visible::after {
    content: attr(data-run-id);
    position: absolute;
    pointer-events: none;
    z-index: 5;
    top: 100%;
    left: 0;
    width: max-content;
    max-width: min(70vw, 42ch);
    padding: 4px;
    white-space: normal;
    overflow-wrap: anywhere;
    background: Canvas;
    color: CanvasText;
    border: 1px solid currentColor;
  }
`;
const RUN_COMPARISON_MIN_WIDTH = 800;

const compactResult = css`display: flex; flex-wrap: wrap; gap: 0 6px;`;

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
  border: 1px solid transparent;
  background: transparent;
  color: inherit;
  min-width: 24px;
  min-height: 24px;
  width: 24px;
  height: 24px;
  padding: 0;
  margin-left: 4px;
  border-radius: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  line-height: 1;
  font-size: 16px;
  vertical-align: middle;
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, currentColor 12%, transparent);
  }
  &:focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 2px;
  }
`;
const reasonButton = css`
  color: inherit;
  background: transparent;
  border: 1px solid currentColor;
  border-radius: 4px;
  padding: 2px 6px;
  min-height: 24px;
  cursor: pointer;
  font-size: 16px;
  line-height: 20px;
  white-space: normal;
  &:focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 2px;
  }
`;
const reasonActionBar = css`display: flex; align-items: center; min-height: 32px; padding: 2px 4px; box-sizing: border-box;`;
const REASON_ACTION_HEIGHT = 32;
const LONG_REASON_CHARACTERS = 80;
const detailNames: Record<string, string> = { run_id: 'Full Run ID', pipeline: 'Full pipeline', run_type: 'Run Type', workflow_scope: 'Workflow scope' };

function ReasonDetailsButton({row, onOpen}: Readonly<{
  row: number; onOpen: (row: number, opener: HTMLButtonElement) => void;
}>) {
  return (
    <button className={reasonButton} aria-label="Read full reasons" onClick={(event) => onOpen(row, event.currentTarget)}>
      Full reasons
    </button>
  );
}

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

// A soft break preserves the canonical identifier in copied text and links.
function pipelineText(value: string) {
  const [first, ...rest] = value.split('_');
  let prefix = first;
  const text: React.ReactNode[] = [first];
  for (const part of rest) {
    prefix += `_${part}`;
    text.push(<React.Fragment key={prefix}>_<wbr />{part}</React.Fragment>);
  }
  return text;
}

type FieldLink = ReturnType<NonNullable<Field['getLinks']>>[number];

function ValueDetailLinks({links, selectsRun}: Readonly<{links: FieldLink[]; selectsRun: boolean}>) {
  const hasReportLink = links.some((item) => /Open report|REPORT MISSING/.test(item.title ?? ''));
  return <>
    {links.slice(1).map((item) => <React.Fragment key={`${item.title}:${item.href}`}>
      {' · '}{selectsRun && item.title?.includes('REPORT MISSING') ? <><span>REPORT MISSING — final report unavailable</span>{' · '}
        <a href={item.href} target={item.target} rel="noopener noreferrer">Check report availability</a></> :
        <a href={item.href} target={item.target} rel="noopener noreferrer">{item.title}</a>}
    </React.Fragment>)}
    {selectsRun && !hasReportLink && <span> · Final report unavailable</span>}
  </>;
}

function Value({ field, row, preview = false, allLinks = false, wrapPipeline = false, fullRunId }: Readonly<{
  field: Field; row: number; preview?: boolean; allLinks?: boolean; wrapPipeline?: boolean; fullRunId?: string;
}>) {
  const theme = useTheme2();
  const full = valueText(field, row);
  // The full value remains in the explicit details view. Do not CSS-clip data.
  const text = wrapPipeline ? pipelineText(full) : previewText(label(field), full, preview);
  const colored = ['color-text', 'color-background'].includes(field.config.custom?.cellOptions?.type);
  const color = colored ? field.display?.(field.values[row])?.color : undefined;
  const links = field.getLinks?.({ valueRowIndex: row })?.filter(usableLink) ?? [];
  const link = links[0];
  const selectsRun = Boolean(fullRunId) && label(field) === 'Run ID' && link?.title === 'Select this run';
  const linkAttributes = selectsRun ? {
    title: `Select this run · ${fullRunId}`, 'aria-label': `Select this run ${fullRunId}`,
    'data-run-id': fullRunId, className: runIdentityLink,
  } : {title: full};
  const dot = color ? (
    <span
      aria-hidden="true"
      style={{
        display: 'inline-block',
        width: 8,
        height: 8,
        marginRight: 4,
        borderRadius: '50%',
        backgroundColor: color,
      }}
    />
  ) : null;
  return <>
    {link ? (
      <a href={link.href} {...linkAttributes} target={link.target} rel="noopener noreferrer">
        {dot}{text}
      </a>
    ) : (
      <span title={full} style={color ? { color: theme.colors.text.primary } : undefined}>
        {dot}{text}
      </span>
    )}
    {allLinks && <ValueDetailLinks links={links} selectsRun={selectsRun} />}
  </>;
}

function RunStatus({ field, row }: Readonly<{ field?: Field; row: number }>) {
  const theme = useTheme2();
  const raw = field?.values[row];
  const color = raw == null ? undefined : field?.display?.(raw)?.color;
  return (
    <span style={{ color: theme.colors.text.primary }}>
      {color && <span aria-hidden="true" style={{
        display: 'inline-block', width: 8, height: 8, marginRight: 4, borderRadius: '50%', backgroundColor: color,
      }} />}
      {field ? valueText(field, row) : 'UNKNOWN'}
    </span>
  );
}

function OverviewAction({ field, row }: Readonly<{ field?: Field; row: number }>) {
  const link = field?.getLinks?.({ valueRowIndex: row })?.[0];
  return link ? <a href={link.href} target={link.target} rel="noopener noreferrer">{link.title || 'Open Run Overview'}</a> : null;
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
  onReasonDetails?: (row: number, opener: HTMLButtonElement) => void;
  fullRunId?: string;
}>;

function CompactRows({fields, row, isRuns, isPaged, title, currentPage, rowCount, onPageChange, onDetails, onReasonDetails, fullRunId}: CompactRowsProps) {
  const detailAction = onReasonDetails
    ? <ReasonDetailsButton row={row} onOpen={onReasonDetails} />
    : <button className={more} aria-label="Open full details" title="Full details" onClick={() => onDetails(row)}>⋯</button>;
  return (
        <>
          <table aria-label={isRuns ? 'Selected catalog row' : title}>
            <tbody>{fields.map((field, index) => (
              <tr key={field.name}>
                <th scope="row">{label(field)}{!isPaged && index === 0 && detailAction}</th>
                <td>{isRuns && label(field) === 'Overview'
                  ? <div className={compactResult}><RunStatus field={field} row={row} /><OverviewAction field={field} row={row} /></div>
                  : <Value field={field} row={row} preview={!isRuns} wrapPipeline={isRuns && label(field) === 'Pipeline'} fullRunId={fullRunId} />}</td>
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

function RunComparison({ frame, rows, onDetails }: Readonly<{
  frame: DataFrame; rows: number[]; onDetails: (row: number) => void;
}>) {
  const find = (name: string) => frame.fields.find((field) => field.name === name || label(field) === name);
  const started = find('Started (browser time)') ?? find('Started');
  const visiblePipeline = frame.fields.find((field) => field.name === 'pipeline_label' || field.name === 'catalog_label')
    ?? find('Pipeline');
  const pipeline = visiblePipeline?.values.some((value) => typeof value === 'string' && value.startsWith('STALE · '))
    ? visiblePipeline : find('pipeline') ?? visiblePipeline;
  const overview = find('Overview');
  const id = find('Run ID');
  const display = (field: Field | undefined, row: number) => field ? valueText(field, row) : 'UNKNOWN';

  return (
    <table aria-label="Compare recent runs">
      <colgroup>{comparisonWidths.map((width, index) => <col key={index} style={{ width }} />)}</colgroup>
      <thead>
        <tr>
          <th scope="col">{started ? label(started) : 'Started'}</th>
          <th scope="col">Pipeline</th>
          <th scope="col" className={runToken}>Run ID</th>
          <th scope="col" className={runToken}>Processing</th>
          <th scope="col">Overview</th>
          <th scope="col">Details</th>
        </tr>
      </thead>
      <tbody>{rows.map((row) => {
        const runLabel = display(id, row);
        return (
          <tr key={row}>
            <td>{display(started, row)}</td>
            <td>{pipelineText(display(pipeline, row))}</td>
            <td className={runToken}>{id ? <Value field={id} row={row} fullRunId={fullRunIdentity(frame.fields, row)} /> : runLabel}</td>
            <td className={runToken}><RunStatus field={overview} row={row} /></td>
            <td><OverviewAction field={overview} row={row} /></td>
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

function exactUtcStart(raw: unknown, converted: unknown): string | undefined {
  const value = typeof raw === 'string' && raw ? raw : converted;
  if (typeof value !== 'string' && typeof value !== 'number') { return undefined; }
  const date = new Date(value);
  if (!Number.isFinite(date.valueOf())) { return undefined; }
  const utc = date.toISOString();
  if (typeof raw !== 'string') { return utc; }
  const fraction = /T\d{2}:\d{2}:\d{2}(\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/i.exec(raw);
  return fraction ? `${utc.slice(0, 19)}${fraction[1] ?? ''}Z` : utc;
}

function RunDetails({fields, row, isRuns, onDismiss}: Readonly<{
  fields: Field[]; row: number | null; isRuns: boolean; onDismiss: () => void;
}>) {
  if (row === null) { return null; }
  const originalStart = fields.find((field) => field.name === 'started_at_iso');
  const started = fields.find((field) => label(field) === 'Started (browser time)')?.values[row];
  const utc = isRuns ? exactUtcStart(originalStart?.values[row], started) : undefined;
  return (
    <Modal title={isRuns ? 'Run details' : 'Full context'} isOpen onDismiss={onDismiss}>
      <div className={details}>
        <dl>{fields.filter((field) => field !== originalStart).map((field) => (
          <React.Fragment key={field.name}>
            <dt>{detailNames[field.name] ?? label(field)}</dt>
            <dd><Value field={field} row={row} allLinks fullRunId={isRuns ? fullRunIdentity(fields, row) : undefined} /></dd>
          </React.Fragment>
        ))}
          {utc && <><dt>Started (UTC)</dt><dd><code>{utc}</code></dd></>}
        </dl>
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

function fullRunIdentity(fields: Field[], row: number): string | undefined {
  const value = fields.find((field) => field.name === 'run_id')?.values[row];
  return typeof value === 'string' && value && value !== '-' ? value : undefined;
}

function staleCatalogNotice(frame: DataFrame): string | undefined {
  const catalog = frame.fields.find((field) => field.name === 'catalog_label')
    ?? frame.fields.find((field) => label(field) === 'Pipeline');
  const sourceMismatch = 'SOURCE IDENTITY MISMATCH';
  const sourceNotice = frame.fields.find((field) => field.name === 'report_label')?.values.find(
    (value) => typeof value === 'string' && value.startsWith(sourceMismatch),
  );
  const indexLabel = frame.fields.find((field) => field.name === 'index_label')?.values[0];
  if (typeof sourceNotice === 'string') {
    const refreshFailure = sourceNotice.split(' · ').slice(1, 3);
    return refreshFailure[0] === 'REFRESH FAILED' ? `${sourceMismatch} · ${refreshFailure.join(' · ')}` : sourceMismatch;
  }
  if (typeof indexLabel === 'string' && indexLabel.startsWith(sourceMismatch)) {
    return catalog?.values[0] === 'STALE · REFRESH FAILED' ? indexLabel : `${sourceMismatch} · No matching launches`;
  }
  const emptyStale = catalog?.values[0] === 'STALE · REFRESH FAILED';
  if (emptyStale) {
    const index = frame.fields.find((field) => field.name === 'index_label')
      ?? frame.fields.find((field) => label(field) === 'Overview');
    const lastSuccess = index?.values[0];
    if (typeof lastSuccess === 'string' && lastSuccess) {
      return `STALE · REFRESH FAILED · ${lastSuccess}`;
    }
    return 'STALE · REFRESH FAILED';
  }
  // The projection keeps refresh provenance in report_label even when it is
  // hidden from the table. Do not infer freshness from the run identity.
  const notice = frame.fields.find((field) => field.name === 'report_label')?.values.find(
    (value) => typeof value === 'string' && value.startsWith('REFRESH FAILED · Last success '),
  );
  return typeof notice === 'string' ? `STALE · ${notice.split(' · ', 2).join(' · ')}` : undefined;
}

function runsCatalogStatus(frame: DataFrame, isRuns: boolean, staleNotice?: string): React.ReactNode {
  if (!isRuns || hasRunIdentity(frame)) {
    return null;
  }
  if (staleNotice) {
    return <output className={shell} style={{ display: 'block' }}>{staleNotice}</output>;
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
  hiddenDetailFields: readonly string[] = [],
): Field[] {
  const identityNames = new Set([
    'run_id', 'pipeline', 'run_type', 'workflow_scope', 'started_at_iso',
    'report_label', 'status_source', 'identity_check',
  ]);
  const runExtraLabels = new Set(['Workflow', 'Provider', 'Duration', 'Saved Evidence', 'Data Quality']);
  return frame.fields.filter((field) =>
    !hiddenDetailFields.includes(field.name) && (
      viewMode === 'rows'
      || fields.includes(field)
      || identityNames.has(field.name)
      || (isRuns && runExtraLabels.has(label(field)))
    )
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
  if (isRuns && viewport >= 1024 && width >= RUN_COMPARISON_MIN_WIDTH && width < 1280) {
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

function useReasonDetails(detailRow: number | null, selectRow: (row: number | null) => void) {
  const opener = useRef<HTMLButtonElement | null>(null);
  useLayoutEffect(() => {
    if (detailRow === null && opener.current) {
      opener.current.focus();
      opener.current = null;
    }
  }, [detailRow]);
  return (row: number, button: HTMLButtonElement) => {
    opener.current = button;
    selectRow(row);
  };
}

function extendedReasonAvailable(
  fields: Field[], reasonFields: string[] | undefined, row: number, isPaged: boolean
): boolean {
  return !isPaged && fields.some((field) =>
    reasonFields?.includes(label(field)) && valueText(field, row).length > LONG_REASON_CHARACTERS
  );
}

type WideTableProps = Readonly<{
  panel: PanelProps<AdaptiveTableOptions>;
  frame: DataFrame;
  bounds: {width: number; height: number} | null;
  showReason: boolean;
  staleNotice?: string;
  row: number;
  openReasonDetails: (row: number, button: HTMLButtonElement) => void;
  compactOnPanelWidth: boolean;
  isRuns: boolean;
}>;

function WideTable({panel, frame, bounds, showReason, staleNotice, row, openReasonDetails, compactOnPanelWidth, isRuns}: WideTableProps) {
  const {width, height, options, fieldConfig, timeRange} = panel;
  const reservedHeight = (showReason ? REASON_ACTION_HEIGHT : 0) + (staleNotice ? 24 : 0);
  return (
    <>
      {showReason && (
        <div className={reasonActionBar}>
          <ReasonDetailsButton row={row} onOpen={openReasonDetails} />
        </div>
      )}
      <Table
        data={frame}
        // PanelProps include the host border. Size the grid from the actual
        // content box, retaining its one-pixel border on each side.
        width={Math.max(0, (bounds?.width ?? width) - 2)}
        height={Math.max(0, (bounds?.height ?? height) - 2 - reservedHeight)}
        fieldConfig={fieldConfig}
        enablePagination={(compactOnPanelWidth && !isRuns) || options.enablePagination === true || options.footer?.enablePagination === true}
        cellHeight={options.cellHeight}
        noHeader={options.showHeader === false}
        sortBy={options.sortBy}
        noPanelPadding
        contentAwareWidthsEnabled
        preventHorizontalOverflow
        timeRange={timeRange}
      />
    </>
  );
}

function resolveTableLayout(
  options: AdaptiveTableOptions,
  bounds: {width: number; borderWidth: number} | null,
  viewport: number,
  width: number
) {
  const isRuns = options.viewMode === 'runs';
  // The docked menu can constrain a desktop panel below the readable ten-column width.
  const isPaged = isRuns || options.viewMode === 'rows';
  // The comparison grid can gain a vertical scrollbar. Its border box stays stable.
  const layoutWidth = isRuns ? bounds?.borderWidth : bounds?.width;
  const compactOnPanelWidth = isPaged && !options.compactViewportOnly;
  const mode = tableMode(isRuns, compactOnPanelWidth, viewport, layoutWidth ?? width);
  return {isRuns, isPaged, compactOnPanelWidth, mode};
}

const AdaptiveTableView: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  const { data, width, options } = props;
  const rawFrame = data.series.find((item) => item.length > 0);
  const [page, setPage] = useState(0);
  const { detailRow, selectRow } = useDetailSelection(rawFrame);
  const openReasonDetails = useReasonDetails(detailRow, selectRow);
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
  const {isRuns, isPaged, compactOnPanelWidth, mode} = resolveTableLayout(options, bounds, viewport, width);

  // Supported Grafana versions expose query details through errors. A failed
  // request remains unavailable even when no details accompany its state.
  const status = queryStatus(data);
  if (status !== null) { return status; }
  if (!frame || fields.length === 0) {
    return <div className={shell}>UNKNOWN · No matching data</div>;
  }
  const staleNotice = isRuns ? staleCatalogNotice(frame) : undefined;
  const catalogStatus = runsCatalogStatus(frame, isRuns, staleNotice);
  if (catalogStatus !== null) { return catalogStatus; }
  // Explicit compact summaries may use metadata hidden from the wide table.
  const summaryFields = resolveSummaryFields(frame, fields, options.compactFields);
  if (mode === 'compact' && options.compactFields && summaryFields.length !== options.compactFields.length) {
    return <div className={shell}>UNKNOWN · Required fields unavailable</div>;
  }

  const hasLongReason = extendedReasonAvailable(fields, options.reasonDetailFields, row, isPaged);
  let table: React.ReactNode;
  if (mode === 'comparison') {
    table = <RunComparison frame={frame} rows={rowOrder} onDetails={selectRow} />;
  } else if (mode === 'compact') {
    table = (
      <CompactRows fields={summaryFields} row={row} isRuns={isRuns} isPaged={isPaged}
        title={props.title} currentPage={currentPage} rowCount={rowOrder.length}
        fullRunId={isRuns ? fullRunIdentity(frame.fields, row) : undefined}
        onPageChange={setPage} onDetails={selectRow} onReasonDetails={hasLongReason ? openReasonDetails : undefined} />
    );
  } else {
    table = (
      <WideTable panel={props} frame={displayFrame as DataFrame} bounds={bounds} showReason={hasLongReason}
        staleNotice={staleNotice} row={row} openReasonDetails={openReasonDetails}
        compactOnPanelWidth={compactOnPanelWidth} isRuns={isRuns} />
    );
  }

  const detailFields = selectDetailFields(frame, fields, options.viewMode, isRuns, options.hiddenDetailFields);
  return (
    <div ref={setHost} className={tableClassName[mode]} data-bioetl-adaptive-table={mode}>
      {staleNotice && <output className={catalogNoticeStyle}>{staleNotice}</output>}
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
