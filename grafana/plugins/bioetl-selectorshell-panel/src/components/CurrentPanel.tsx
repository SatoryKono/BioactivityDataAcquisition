import React, { useEffect, useState } from 'react';
import { dateTime, LoadingState, transformDataFrame, type PanelData, type PanelProps, type QueryRunner } from '@grafana/data';
import { createQueryRunner, PanelRenderer } from '@grafana/runtime';
import { useTheme2 } from '@grafana/ui';
import type { Subscription } from 'rxjs';

import type { AdaptiveTableOptions } from '../adaptive-types';

const REFRESH_MS = 30_000;
const TIMEOUT_MS = 15_000;
const HEADER_HEIGHT = 20;
const INLINE_CLOCK_WIDTH = 288;
const INLINE_CLOCK_MIN_PANEL_WIDTH = 416;
const FULL_CLOCK_MIN_WIDTH = 324;
const CLOCK_LINE_HEIGHT = 13;
const COMPACT_CLOCK_WIDTH = 142;

function currentPanelLayout(pluginId: string, width: number, height: number) {
  // A narrow, short stat shows the date and time on two lines beside the value.
  const inlineClock = pluginId === 'stat' && height < 2 * HEADER_HEIGHT + 8 && width >= COMPACT_CLOCK_WIDTH + 52;
  const compactInline = inlineClock && width < INLINE_CLOCK_MIN_PANEL_WIDTH;
  const wrap = compactInline || (!inlineClock && width < FULL_CLOCK_MIN_WIDTH);
  const splitTime = !inlineClock && width < COMPACT_CLOCK_WIDTH;
  const inlineClockWidth = compactInline ? COMPACT_CLOCK_WIDTH : INLINE_CLOCK_WIDTH;
  const clockWidth = inlineClock ? inlineClockWidth : undefined;
  const wrappedLines = splitTime ? 3 : 2;
  const clockHeight = wrap ? wrappedLines * CLOCK_LINE_HEIGHT : HEADER_HEIGHT;
  return {
    direction: inlineClock ? 'row' as const : 'column' as const,
    wrap,
    splitTime,
    clockWidth,
    clockHeight,
    panelWidth: width - (clockWidth ?? 0),
    panelHeight: inlineClock ? height : Math.max(0, height - clockHeight),
  };
}

function CurrentClock({ evaluatedAt, rowCount, scope, layout }: Readonly<{
  evaluatedAt: number;
  rowCount?: number;
  scope: 'GLOBAL NOW' | 'CURRENT';
  layout: ReturnType<typeof currentPanelLayout>;
}>) {
  const theme = useTheme2();
  const clock = new Date(evaluatedAt).toISOString();
  const rowUnit = rowCount === 1 ? 'row' : 'rows';
  const rowSummary = rowCount === undefined ? null : ` · ${rowCount} ${rowUnit}`;
  const scopeColor = scope === 'GLOBAL NOW' ? theme.colors.info.text : theme.colors.primary.text;
  return (
    <div
      title={'Query evaluated at ' + clock + ' · ' + scope + (rowSummary ?? '') + '. Publication time is separate.'}
      data-bioetl-query-clock={scope}
      style={{
        width: layout.clockWidth,
        fontSize: layout.wrap ? 12 : 14,
        lineHeight: layout.wrap ? `${CLOCK_LINE_HEIGHT}px` : `${HEADER_HEIGHT}px`,
        height: layout.clockHeight,
        flexShrink: 0,
        whiteSpace: 'nowrap',
        color: theme.colors.text.secondary,
        boxSizing: 'border-box',
        borderBottom: layout.direction === 'column' ? `1px solid ${theme.colors.border.weak}` : undefined,
      }}
    >
      <span style={{ fontWeight: 600, color: scopeColor }}>{scope}</span>
      {layout.wrap ? <br /> : ' · '}
      <time dateTime={clock}>
        {layout.splitTime ? <>{clock.slice(0, 10)}<br />{clock.slice(11, 16)} UTC</>
          : clock.slice(0, 16).replace('T', ' ') + ' UTC'}
      </time>
      {!layout.wrap && rowSummary}
    </div>
  );
}

type Snapshot = { data?: PanelData; evaluatedAt?: number; error?: string; coverageVerified?: boolean };

function splitObservationFrames(data: PanelData, coverageRefId?: string) {
  const coverage = coverageRefId ? data.series.filter((frame) => frame.refId === coverageRefId) : [];
  const coverageVerified = coverage.some((frame) => frame.fields.some((field) =>
    field.type === "number" && field.values.length > 0 && field.values[field.values.length - 1] === 7
  ));
  return {
    coverageVerified,
    observations: data.series.filter((frame) => !coverageRefId || frame.refId !== coverageRefId),
  };
}

function verifyResponse(data: PanelData, evaluatedAt: number, fail: (message: string) => void): boolean {
  if (data.state === LoadingState.Error || (data.errors?.length ?? 0) > 0) {
    fail('CURRENT source unavailable — query failed');
    return false;
  }
  if (data.state !== LoadingState.Done) { return false; }
  const responseTime = data.request?.range?.to.valueOf() ?? data.timeRange?.to.valueOf();
  if (responseTime !== evaluatedAt) {
    fail('UNKNOWN — current query time could not be verified');
    return false;
  }
  return true;
}

function useCurrentSnapshot(props: PanelProps<AdaptiveTableOptions>, view: AdaptiveTableOptions["currentView"]): Snapshot {
  const [snapshot, setSnapshot] = useState<Snapshot>({});
  // QueryRunner resolves Grafana variables normally. This key only detects scope changes.
  const scope = props.replaceVariables(JSON.stringify(view?.queries ?? []));
  const requestId = props.data.request?.requestId;
  const windowMs = view?.pluginId === 'timeseries'
    ? props.timeRange.to.valueOf() - props.timeRange.from.valueOf()
    : 15 * 60_000;

  useEffect(() => {
    if (!view) { return; }
    let stopped = false;
    let generation = 0;
    let runner: QueryRunner | undefined;
    let subscription: Subscription | undefined;
    let transformed: Subscription | undefined;
    let deadline: ReturnType<typeof setTimeout> | undefined;

    const cancel = () => {
      if (deadline) { clearTimeout(deadline); }
      transformed?.unsubscribe();
      subscription?.unsubscribe();
      runner?.destroy();
    };
    const refresh = () => {
      cancel();
      const active = ++generation;
      let failed = false;
      const evaluatedAt = Date.now();
      if (!Number.isFinite(windowMs) || windowMs <= 0) {
        setSnapshot({ error: 'UNKNOWN — invalid current observation window' });
        return;
      }
      const range = {
        from: dateTime(evaluatedAt - windowMs),
        to: dateTime(evaluatedAt),
        raw: { from: dateTime(evaluatedAt - windowMs), to: dateTime(evaluatedAt) },
      };
      const fail = (message: string) => {
        if (!stopped && active === generation) {
          failed = true;
          if (deadline) { clearTimeout(deadline); }
          setSnapshot({ error: message });
        }
      };
      // Keep a successful renderer mounted during a same-context poll. Errors
      // and timeouts still remove stale verdicts immediately.
      setSnapshot((previous) => previous.error ? {} : previous);
      deadline = setTimeout(() => {
        // A timed-out response must never repopulate a current verdict later.
        fail('CURRENT source unavailable — query timed out');
        ++generation;
        cancel();
      }, TIMEOUT_MS);
      try {
        runner = createQueryRunner();
        subscription = runner.get().subscribe({
          next: (data) => {
            if (stopped || failed || active !== generation) { return; }
            if (!verifyResponse(data, evaluatedAt, fail)) { return; }
            transformed?.unsubscribe();
            const { coverageVerified, observations } = splitObservationFrames(data, view.coverageRefId);
            transformed = transformDataFrame(view.transformations, observations, {
              interpolate: props.replaceVariables,
            }).subscribe({
              next: (series) => {
                if (stopped || failed || active !== generation) { return; }
                if (deadline) { clearTimeout(deadline); }
                if (Date.now() - evaluatedAt > TIMEOUT_MS) {
                  fail('UNKNOWN — current response is stale');
                  return;
                }
                setSnapshot({ data: { ...data, series, timeRange: range }, evaluatedAt, coverageVerified });
              },
              error: () => fail('CURRENT source unavailable — transformation failed'),
            });
          },
          error: () => fail('CURRENT source unavailable — query failed'),
        });
        runner.run({
          datasource: { type: 'prometheus', uid: 'prometheus' },
          queries: view.queries,
          panelId: props.id,
          timezone: props.timeZone,
          timeRange: range,
          maxDataPoints: 1000,
          minInterval: '30s',
          cacheTimeout: '0',
          queryCachingTTL: 0,
        });
      } catch {
        fail('CURRENT source unavailable — query engine unavailable');
      }
    };
    refresh();
    const timer = setInterval(refresh, REFRESH_MS);
    const onVisible = () => { if (document.visibilityState === 'visible') { refresh(); } };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      stopped = true;
      ++generation;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      cancel();
    };
  // Query changes are represented by scope; a dashboard refresh gets a new request ID.
  // The selected historical time range never becomes the current query range.
  }, [view, scope, requestId, windowMs, props.id, props.timeZone, props.replaceVariables]);

  return snapshot;
}

function CurrentEmptyState({ verified }: Readonly<{ verified: boolean }>) {
  const theme = useTheme2();
  const emptyBoxStyle: React.CSSProperties = {
    backgroundColor: theme.colors.background.secondary,
    borderLeft: `3px solid ${theme.colors.border.medium}`,
    borderRadius: 4,
    color: theme.colors.text.secondary,
    display: 'flex',
    flexDirection: 'column',
    gap: 2,
    marginTop: 4,
    padding: '6px 10px',
    fontSize: 14,
    lineHeight: '18px',
  };

  return (
    <div data-bioetl-current-state={verified ? 'valid-empty' : 'empty'} style={emptyBoxStyle}>
      <strong style={{ color: theme.colors.text.primary }}>{verified ? 'VALID_EMPTY — no active alerts' : 'UNKNOWN — no current observations'}</strong>
      <span style={{ fontSize: 12 }}>{verified ? 'All seven alert rule groups have verified coverage.' : 'No Prometheus observations with verified coverage returned for the current window.'}</span>
    </div>
  );
}

function CurrentObservationBody({ props, view, data, evaluatedAt, coverageVerified }: Readonly<{
  props: PanelProps<AdaptiveTableOptions>;
  view: NonNullable<AdaptiveTableOptions["currentView"]>;
  data: PanelData;
  evaluatedAt: number;
  coverageVerified?: boolean;
}>) {
  const theme = useTheme2();
  const empty = !data.series.some((frame) => frame.length > 0);
  const verifiedEmpty = empty && Boolean(view.coverageRefId && coverageVerified);
  const incomplete = !empty && Boolean(view.coverageRefId && !coverageVerified);
  const rowCount = view.pluginId === 'table' && data.series.length === 1
    ? data.series[0].length : undefined;
  const layout = currentPanelLayout(view.pluginId, props.width, props.height);
  const pluginId = view.pluginId === 'table' && view.compactFields ? 'bioetl-selectorshell-panel' : view.pluginId;
  const options = view.compactFields
    ? { ...view.options, viewMode: 'rows', compactFields: view.compactFields, compactViewportOnly: true }
    : view.options;
  const height = Math.max(0, layout.panelHeight - (incomplete ? HEADER_HEIGHT : 0));
  return (
    <div
      data-bioetl-current-query="verified"
      style={{ width: '100%', height: '100%', display: 'flex', flexDirection: layout.direction, minHeight: 0 }}
    >
      <CurrentClock
        evaluatedAt={evaluatedAt}
        rowCount={rowCount}
        scope={view.clockScope === 'global' ? 'GLOBAL NOW' : 'CURRENT'}
        layout={layout}
      />
      <div style={{ flex: 1, minHeight: 0, minWidth: 0 }}>
        {incomplete && (
          <output data-bioetl-current-state="incomplete" style={{ color: theme.colors.text.secondary }}>
            INCOMPLETE — observed alerts only
          </output>
        )}
        {empty ? (
          <CurrentEmptyState verified={verifiedEmpty} />
        ) : <PanelRenderer
          pluginId={pluginId}
          data={data}
          title={props.title}
          options={options}
          fieldConfig={props.fieldConfig}
          timeZone={props.timeZone}
          width={layout.panelWidth}
          height={height}
        />}
      </div>
    </div>
  );
}

const CurrentPanelView: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  const theme = useTheme2();
  const view = props.options.currentView;
  const snapshot = useCurrentSnapshot(props, view);
  const errorBoxStyle: React.CSSProperties = {
    backgroundColor: theme.colors.error.transparent,
    borderLeft: `3px solid ${theme.colors.error.border}`,
    borderRadius: 4,
    color: theme.colors.text.primary,
    display: 'flex',
    flexDirection: 'column',
    gap: 2,
    padding: '6px 10px',
    fontSize: 14,
    lineHeight: '18px',
  };
  if (!view) {
    return (
      <div role="alert" data-bioetl-current-state="error" style={errorBoxStyle}>
        <strong>UNKNOWN — current view is not configured</strong>
      </div>
    );
  }
  if (snapshot.error) {
    return (
      <div role="alert" data-bioetl-current-state="error" style={errorBoxStyle}>
        <strong>{snapshot.error}</strong>
        <span style={{ color: theme.colors.text.secondary, fontSize: 12 }}>
          Do not interpret as zero observations. Refresh or inspect Incident Observability Signals.
        </span>
      </div>
    );
  }
  if (!snapshot.data || snapshot.evaluatedAt === undefined) {
    return <output style={{ color: theme.colors.text.secondary }}>Loading CURRENT observations…</output>;
  }
  if (snapshot.data.series.some((frame) => frame.length > 0) && !PanelRenderer) {
    return (
      <div role="alert" data-bioetl-current-state="error" style={errorBoxStyle}>
        <strong>CURRENT source unavailable — renderer unavailable</strong>
      </div>
    );
  }
  return <CurrentObservationBody props={props} view={view} data={snapshot.data} evaluatedAt={snapshot.evaluatedAt} coverageVerified={snapshot.coverageVerified} />;
};


export const CurrentPanel: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  const view = props.options.currentView;
  const duration = view?.pluginId === 'timeseries'
    ? props.timeRange.to.valueOf() - props.timeRange.from.valueOf()
    : 15 * 60_000;
  const context = JSON.stringify([
    props.id, props.timeZone, duration, view,
    props.replaceVariables(JSON.stringify(view?.queries ?? [])),
    props.replaceVariables('${workflow}|${pipeline}|${run_type}|${run_id}'),
  ]);
  // A scope change replaces state synchronously during reconciliation, before
  // passive effects or an old asynchronous callback can expose the old scope.
  return <CurrentPanelView key={context} {...props} />;
};
