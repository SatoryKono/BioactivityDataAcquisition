import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { Subject } from 'rxjs';
import { dateTime, LoadingState, type PanelData, type PanelProps, type QueryRunnerOptions } from '@grafana/data';
import { createQueryRunner } from '@grafana/runtime';
import type { AdaptiveTableOptions } from '../adaptive-types';
import { CurrentPanel } from './CurrentPanel';

jest.mock('@grafana/data', () => {
  const { of } = jest.requireActual<typeof import('rxjs')>('rxjs');
  return {
    LoadingState: { Done: 'Done', Error: 'Error' },
    dateTime: (value: number) => ({ valueOf: () => value, toISOString: () => new Date(value).toISOString() }),
    transformDataFrame: jest.fn((_options, frames) => of(frames)),
  };
});
jest.mock('@grafana/runtime', () => ({
  createQueryRunner: jest.fn(),
  PanelRenderer: ({ data, fieldConfig, pluginId, options }: { data: PanelData; fieldConfig: unknown; pluginId: string; options: unknown }) =>
    <div data-testid="current-native">{JSON.stringify({ series: data.series, fieldConfig, pluginId, options })}</div>,
}));
jest.mock('@grafana/ui', () => ({
  useTheme2: () => ({
    colors: {
      primary: { text: '#38bdf8' },
      info: { text: '#60a5fa' },
      error: { transparent: 'rgba(239, 68, 68, 0.15)', border: '#dc2626' },
      text: { primary: '#f8fafc', secondary: '#94a3b8' },
      background: { secondary: '#1e293b' },
      border: { weak: '#334155', medium: '#64748b' },
    },
  }),
}));

const now = Date.parse('2026-11-13T20:00:00Z');
const runners: Array<{ events: Subject<PanelData>; run: jest.Mock; destroy: jest.Mock }> = [];
function props(): PanelProps<AdaptiveTableOptions> {
  return {
    id: 9701, title: 'CURRENT', width: 800, height: 300, timeZone: 'utc',
    timeRange: { from: dateTime(now - 2 * 86400_000), to: dateTime(now - 86400_000) },
    data: { state: LoadingState.Done, series: [{ length: 1, fields: [] }], request: { requestId: 'history-1' } },
    options: { currentView: {
      pluginId: 'table', queries: [{ refId: 'A', expr: 'current_metric{pipeline="$pipeline"}' }],
      transformations: [{ id: 'organize', options: {} }], options: { showHeader: true },
    } },
    replaceVariables: (value: string) => value.replace('$pipeline', 'chembl_activity'),
    fieldConfig: { defaults: { noValue: 'UNKNOWN', unit: 's' }, overrides: [] },
  } as unknown as PanelProps<AdaptiveTableOptions>;
}
function done(index: number, value: number, end?: number) {
  const range = (runners[index].run.mock.calls[0][0] as QueryRunnerOptions).timeRange;
  runners[index].events.next({
    state: LoadingState.Done,
    timeRange: end === undefined ? range : { ...range, to: dateTime(end) },
    series: [{ length: 1, fields: [{ name: 'Value', type: 'number', values: [value], config: {} }] }],
  } as PanelData);
}
beforeEach(() => {
  jest.useFakeTimers();
  jest.setSystemTime(now);
  runners.length = 0;
  jest.mocked(createQueryRunner).mockImplementation(() => {
    const runner = { events: new Subject<PanelData>(), run: jest.fn(), destroy: jest.fn(), cancel: jest.fn() };
    runners.push(runner);
    return { ...runner, get: () => runner.events };
  });
});
afterEach(() => { jest.clearAllTimers(); jest.useRealTimers(); });

it('queries now without historical input and retains units and the original query', () => {
  const panel = props();
  render(<CurrentPanel {...panel} />);
  const request = runners[0].run.mock.calls[0][0] as QueryRunnerOptions;
  expect(request.timeRange.to.valueOf()).toBe(now);
  expect(request.timeRange.from.valueOf()).toBe(now - 15 * 60_000);
  expect(request.queries).toEqual(panel.options.currentView!.queries);
  expect(screen.queryByTestId('current-native')).not.toBeInTheDocument();
  act(() => done(0, 42));
  expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[42]');
  expect(screen.getByTestId('current-native')).toHaveTextContent('"unit":"s"');
  const time = screen.getByText('2026-11-13 20:00 UTC');
  expect(time).toHaveAttribute('datetime', '2026-11-13T20:00:00.000Z');
  expect(time.parentElement).toHaveTextContent('CURRENT · 2026-11-13 20:00 UTC · 1 row');
});
it('keeps the evaluation clock and value inline in a short stat card', () => {
  const panel = props();
  panel.height = 26;
  panel.width = 450;
  panel.options.currentView!.pluginId = 'stat';
  render(<CurrentPanel {...panel} />);
  act(() => done(0, 42));
  const clock = screen.getByText('2026-11-13 20:00 UTC').parentElement!;
  expect(clock.parentElement).toHaveStyle({ flexDirection: 'row' });
  expect(clock).toHaveStyle({ width: '288px' });
  expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[42]');
});
it('retains the full evaluation clock and value in a 200 px short stat card', () => {
  const panel = props();
  panel.height = 26;
  panel.width = 200;
  panel.options.currentView!.pluginId = 'stat';
  render(<CurrentPanel {...panel} />);
  act(() => done(0, 42));
  const clock = screen.getByTitle(/Query evaluated at 2026-11-13T20:00:00/);
  expect(clock.parentElement).toHaveStyle({ flexDirection: 'row' });
  expect(clock).toHaveTextContent('2026-11-13');
  expect(clock).toHaveTextContent('20:00 UTC');
  expect(clock.querySelector('br')).toBeInTheDocument();
  expect(clock).toHaveStyle({ width: '142px', height: '26px' });
  expect(clock).toHaveTextContent('CURRENT');
  expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[42]');
});
it('keeps the current clock when only the historical period changes', () => {
  const panel = props();
  const view = render(<CurrentPanel {...panel} />);
  view.rerender(<CurrentPanel {...panel} timeRange={{ ...panel.timeRange, to: dateTime(now - 7 * 86400_000) }} />);
  expect(runners).toHaveLength(1);
  act(() => done(0, 42));
  expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[42]');
});
it('cancels refresh generations and rejects late old data', () => {
  render(<CurrentPanel {...props()} />);
  act(() => done(0, 42));
  const originalRenderer = screen.getByTestId('current-native');
  act(() => jest.advanceTimersByTime(30_000));
  expect(runners[0].destroy).toHaveBeenCalled();
  act(() => done(0, 999));
  expect(screen.getByTestId('current-native')).toBe(originalRenderer);
  expect(originalRenderer).toHaveTextContent('"values":[42]');
  act(() => done(1, 7));
  expect(screen.getByTestId('current-native')).toBe(originalRenderer);
  expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[7]');
  expect(screen.getByTestId('current-native')).not.toHaveTextContent('999');
});
it('rejects a response evaluated at the historical end', () => {
  render(<CurrentPanel {...props()} />);
  act(() => done(0, 0, now - 86400_000));
  expect(screen.getByRole('alert')).toHaveTextContent('current query time could not be verified');
});
it('clears a previous scope before accepting the replacement scope', () => {
  const panel = props();
  const view = render(<CurrentPanel {...panel} />);
  act(() => done(0, 42));
  view.rerender(<CurrentPanel {...panel} replaceVariables={(value) => value.replace('$pipeline', 'chembl_assay')} />);
  expect(runners[0].destroy).toHaveBeenCalled();
  expect(screen.queryByTestId('current-native')).not.toBeInTheDocument();
  act(() => done(0, 999));
  expect(screen.queryByTestId('current-native')).not.toBeInTheDocument();
  act(() => done(1, 7));
  expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[7]');
});
it('keeps an empty fleet response unknown and displays its verified UTC clock', () => {
  const panel = props();
  panel.options.currentView!.clockScope = 'global';
  const { container } = render(<CurrentPanel {...panel} />);
  const range = (runners[0].run.mock.calls[0][0] as QueryRunnerOptions).timeRange;
  act(() => runners[0].events.next({ state: LoadingState.Done, series: [], timeRange: range }));
  expect(screen.getByText('UNKNOWN — no current observations')).toBeInTheDocument();
  expect(container.querySelector('[data-bioetl-current-state="empty"]')).toBeInTheDocument();
  const time = screen.getByText('2026-11-13 20:00 UTC');
  expect(time.parentElement).toHaveTextContent('GLOBAL NOW');
  expect(time).toHaveAttribute('datetime', '2026-11-13T20:00:00.000Z');
});
it('clears an error without exposing backend details or accepting late data', () => {
  const { container } = render(<CurrentPanel {...props()} />);
  act(() => done(0, 42));
  act(() => runners[0].events.next({ state: LoadingState.Error, series: [], errors: [{ message: 'private backend details' }] } as unknown as PanelData));
  expect(screen.getByRole('alert')).toHaveTextContent('CURRENT source unavailable');
  expect(screen.getByRole('alert')).toHaveTextContent('Do not interpret as zero observations.');
  expect(container.querySelector('[data-bioetl-current-state="error"]')).toBeInTheDocument();
  expect(screen.queryByText('private backend details')).not.toBeInTheDocument();
  act(() => done(0, 0));
  expect(screen.queryByTestId('current-native')).not.toBeInTheDocument();
});
it('times out without accepting a late healthy-looking response', () => {
  render(<CurrentPanel {...props()} />);
  act(() => jest.advanceTimersByTime(15_001));
  expect(screen.getByRole('alert')).toHaveTextContent('query timed out');
  act(() => done(0, 0));
  expect(screen.queryByTestId('current-native')).not.toBeInTheDocument();
});
it('retains current trend duration while moving its end to now', () => {
  const panel = props();
  panel.options.currentView!.pluginId = 'timeseries';
  render(<CurrentPanel {...panel} />);
  const request = runners[0].run.mock.calls[0][0] as QueryRunnerOptions;
  expect(request.timeRange.to.valueOf()).toBe(now);
  expect(request.timeRange.to.valueOf() - request.timeRange.from.valueOf()).toBe(86400_000);
});

it('keeps the full transformed frame when current tables use compact row details', () => {
  const panel = props();
  panel.options.currentView!.compactFields = ['Value'];
  render(<CurrentPanel {...panel} width={640} />);
  act(() => {
    const timeRange = (runners[0].run.mock.calls[0][0] as QueryRunnerOptions).timeRange;
    runners[0].events.next({state: LoadingState.Done, timeRange,
      series: [{length: 1, fields: [
        {name: 'Value', type: 'number', values: [42], config: {}},
        {name: 'Full evidence', type: 'string', values: ['retained for details'], config: {}},
      ]}],
    } as PanelData);
  });
  const rendered = JSON.parse(screen.getByTestId('current-native').textContent!);
  expect(rendered.pluginId).toBe('bioetl-selectorshell-panel');
  expect(rendered.options.compactFields).toEqual(['Value']);
  expect(rendered.series[0].fields[1].values).toEqual(['retained for details']);
  expect(rendered.fieldConfig).toEqual(panel.fieldConfig);
  expect(rendered.options.compactViewportOnly).toBe(true);
});

it('shows the full returned row count and retains the third signal for the renderer', () => {
  render(<CurrentPanel {...props()} />);
  act(() => {
    const timeRange = (runners[0].run.mock.calls[0][0] as QueryRunnerOptions).timeRange;
    runners[0].events.next({state: LoadingState.Done, timeRange,
      series: [{length: 3, fields: [{name: 'Alert', type: 'string',
        values: ['throughput', 'backlog', 'stage-lag'], config: {}}]}],
    } as PanelData);
  });
  expect(screen.getByText('2026-11-13 20:00 UTC').parentElement).toHaveTextContent('CURRENT · 2026-11-13 20:00 UTC · 3 rows');
  expect(screen.getByTestId('current-native')).toHaveTextContent('stage-lag');
});

it.each([
  [7, false, 'VALID_EMPTY — no active alerts'],
  [0, false, 'UNKNOWN — no current observations'],
  [6, false, 'UNKNOWN — no current observations'],
  [7, true, undefined],
  [0, true, 'INCOMPLETE — observed alerts only'],
  [6, true, 'INCOMPLETE — observed alerts only'],
])('keeps alert coverage and rows independent (%s, rows=%s)', (coverage, rows, text) => {
  const panel = props();
  panel.options.currentView!.coverageRefId = 'Coverage';
  const { container } = render(<CurrentPanel {...panel} />);
  expect(screen.getByText('Loading CURRENT observations…')).toBeInTheDocument();
  const range = (runners[0].run.mock.calls[0][0] as QueryRunnerOptions).timeRange;
  act(() => runners[0].events.next({
    state: LoadingState.Done, timeRange: range,
    series: [
      { refId: 'Coverage', length: 1, fields: [{ name: 'Value', type: 'number', values: [coverage], config: {} }] },
      { refId: 'A', length: rows ? 1 : 0, fields: [{ name: 'Value', type: 'number', values: rows ? [1] : [], config: {} }] },
    ],
  } as PanelData));
  if (text) {
    expect(screen.getByText(text)).toBeInTheDocument();
  }
  if (rows) {
    expect(screen.getByTestId('current-native')).toHaveTextContent('"values":[1]');
    expect(screen.getByTestId('current-native')).not.toHaveTextContent('Coverage');
  } else {
    expect(screen.queryByTestId('current-native')).not.toBeInTheDocument();
    expect(container.querySelector('[data-bioetl-current-state]')).toBeInTheDocument();
  }
});
