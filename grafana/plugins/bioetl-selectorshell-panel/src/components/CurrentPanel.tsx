import React, { useEffect, useState } from 'react';
import { dateTime, LoadingState, transformDataFrame, type PanelData, type PanelProps, type QueryRunner } from '@grafana/data';
import { createQueryRunner, PanelRenderer } from '@grafana/runtime';
import type { Subscription } from 'rxjs';

import type { AdaptiveTableOptions } from '../adaptive-types';

const REFRESH_MS = 30_000;
const TIMEOUT_MS = 15_000;
const HEADER_HEIGHT = 20;
const INLINE_CLOCK_WIDTH = 190;
const COMPACT_CLOCK_WIDTH = 80;

function currentPanelLayout(pluginId: string, width: number, height: number) {
  // A narrow, short stat shows the date and time on two lines beside the value.
  const inlineClock = pluginId === 'stat' && height < 2 * HEADER_HEIGHT + 8 && width >= 2 * COMPACT_CLOCK_WIDTH;
  const compactClock = inlineClock && width < 2 * INLINE_CLOCK_WIDTH;
  const inlineClockWidth = compactClock ? COMPACT_CLOCK_WIDTH : INLINE_CLOCK_WIDTH;
  const clockWidth = inlineClock ? inlineClockWidth : undefined;
  return {
    direction: inlineClock ? 'row' as const : 'column' as const,
    compactClock,
    clockWidth,
    panelWidth: width - (clockWidth ?? 0),
    panelHeight: inlineClock ? height : Math.max(0, height - HEADER_HEIGHT),
  };
}

function CurrentClock({ evaluatedAt, rowCount, compact, width }: Readonly<{
  evaluatedAt: number;
  rowCount?: number;
  compact: boolean;
  width?: number;
}>) {
  const clock = new Date(evaluatedAt).toISOString();
  const rowUnit = rowCount === 1 ? 'row' : 'rows';
  const rowSummary = rowCount === undefined ? null : ` · ${rowCount} ${rowUnit}`;
  return (
    <div
      title={'Query evaluated at ' + clock + (rowSummary ?? '') + '; publication time is separate'}
      style={{
        width,
        fontSize: compact ? 12 : 16,
        lineHeight: compact ? '13px' : `${HEADER_HEIGHT}px`,
        height: compact ? 26 : HEADER_HEIGHT,
        flexShrink: 0,
        overflow: 'hidden',
        whiteSpace: 'nowrap',
        textOverflow: 'ellipsis',
      }}
    >
      {compact ? <>{clock.slice(0, 10)}<br />{clock.slice(11, 16)} UTC</>
        : clock.slice(0, 16).replace('T', ' ') + ' UTC'}
      {rowSummary}
    </div>
  );
}

type Snapshot = { data?: PanelData; evaluatedAt?: number; error?: string };

const CurrentPanelView: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  const view = props.options.currentView;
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
            if (data.state === LoadingState.Error || (data.errors?.length ?? 0) > 0) {
              fail('CURRENT source unavailable — query failed');
              return;
            }
            if (data.state !== LoadingState.Done) { return; }
            const responseTime = data.request?.range?.to.valueOf() ?? data.timeRange?.to.valueOf();
            if (responseTime !== evaluatedAt) {
              fail('UNKNOWN — current query time could not be verified');
              return;
            }
            transformed?.unsubscribe();
            transformed = transformDataFrame(view.transformations, data.series, {
              interpolate: props.replaceVariables,
            }).subscribe({
              next: (series) => {
                if (stopped || failed || active !== generation) { return; }
                if (deadline) { clearTimeout(deadline); }
                if (Date.now() - evaluatedAt > TIMEOUT_MS) {
                  fail('UNKNOWN — current response is stale');
                  return;
                }
                setSnapshot({ data: { ...data, series, timeRange: range }, evaluatedAt });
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

  if (!view) { return <div role="alert">UNKNOWN — current view is not configured</div>; }
  if (snapshot.error) { return <div role="alert">{snapshot.error}</div>; }
  if (!snapshot.data) { return <output>Loading CURRENT observations…</output>; }
  if (!snapshot.data.series.some((frame) => frame.length > 0)) {
    return <div>UNKNOWN — no current observations</div>;
  }
  if (!PanelRenderer) { return <div role="alert">CURRENT source unavailable — renderer unavailable</div>; }
  const rowCount = view.pluginId === 'table' && snapshot.data.series.length === 1
    ? snapshot.data.series[0].length : undefined;
  const summary = view.summary;
  const layout = currentPanelLayout(view.pluginId, props.width, props.height);
  const usesAdaptiveTable = view.pluginId === 'table' && (summary || view.compactFields);
  const options = usesAdaptiveTable
    ? { ...view.options, viewMode: summary ? 'summary' : 'rows', compactFields: summary?.fields ?? view.compactFields }
    : view.options;
  return (
    <div
      data-bioetl-current-query="verified"
      style={{ width: '100%', height: summary ? undefined : '100%', display: 'flex', flexDirection: layout.direction, minHeight: 0 }}
    >
      <CurrentClock
        evaluatedAt={snapshot.evaluatedAt ?? 0}
        rowCount={rowCount}
        compact={layout.compactClock}
        width={layout.clockWidth}
      />
      <div style={{ flex: 1, minHeight: 0, minWidth: 0 }}>
        <PanelRenderer
          pluginId={usesAdaptiveTable ? 'bioetl-selectorshell-panel' : view.pluginId}
          data={snapshot.data}
          title={props.title}
          options={options}
          fieldConfig={props.fieldConfig}
          timeZone={props.timeZone}
          width={layout.panelWidth}
          height={layout.panelHeight}
        />
      </div>
    </div>
  );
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
  const summary = view?.summary;
  return (
    <>
      {summary && <div style={{ fontSize: 16, lineHeight: '20px' }}>
        <strong>{summary.scope}</strong>
        {summary.instruction && <span> · {summary.instruction}</span>}
      </div>}
      <CurrentPanelView key={context} {...props} />
    </>
  );
};
