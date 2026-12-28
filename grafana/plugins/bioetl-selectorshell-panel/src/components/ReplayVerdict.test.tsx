import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { Subject } from 'rxjs';
import type { PanelProps } from '@grafana/data';
import type { AdaptiveTableOptions } from '../adaptive-types';
import { ReplayVerdict } from './ReplayVerdict';

jest.mock('@grafana/runtime', () => ({ RefreshEvent: class RefreshEvent {} }));
jest.mock('@grafana/ui', () => ({
  useTheme2: () => ({
    colors: {
      success: { text: '#22c55e', transparent: 'rgba(34, 197, 94, 0.15)', border: '#16a34a' },
      error: { text: '#ef4444', transparent: 'rgba(239, 68, 68, 0.15)', border: '#dc2626' },
      warning: { text: '#f59e0b', transparent: 'rgba(245, 158, 11, 0.15)', border: '#d97706' },
      info: { text: '#38bdf8', transparent: 'rgba(56, 189, 248, 0.15)', border: '#0284c7' },
      text: { primary: '#f8fafc', secondary: '#94a3b8' },
      background: { primary: '#111827', secondary: '#1e293b' },
      border: { medium: '#64748b' },
    },
  }),
}));

const RUN = '8a7c8000-396c-5244-9436-27ff1ccbd95f';
const requestHref = '/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/selected-run-status?run_id=${run_id}';
const catalogHref = '/d/bioetl-run-explorer-v1/1-run-explorer?var-run_id=-';
const checksHref = '/d/bioetl-control-plane-v1/2-replay-readiness?var-run_id=${run_id}&viewPanel=9423';
const nextActions = {
  'SELECT RUN': 'Choose a Run ID in Run Explorer',
  READY: 'Review the passed checks before replay',
  BLOCKED: 'Resolve failed checks before replay',
  INSUFFICIENT: 'Review unverified checks and recover missing evidence',
  UNSUPPORTED: 'Review the supported replay modes',
  'QUERY ERROR': 'Retry the evidence query',
};
const freshCache = { state: 'fresh', age_seconds: 0, maximum_age_seconds: 90, last_refresh_error: null };
const originalFetch = globalThis.fetch;
const request = jest.fn();
const refreshes = new Subject<void>();
const eventBus = { getStream: () => refreshes };
const props = (runId: string): PanelProps<AdaptiveTableOptions> => ({
  eventBus,
  options: { replayVerdict: { requestHref, catalogHref, checksHref, nextActions } },
  replaceVariables: (value: string) => value.replace('${run_id}', runId),
}) as unknown as PanelProps<AdaptiveTableOptions>;

beforeEach(() => {
  request.mockReset();
  globalThis.fetch = request;
});
afterEach(() => { globalThis.fetch = originalFetch; });

it('directs a missing selection to the catalog without reading run evidence', () => {
  const { container } = render(<ReplayVerdict {...props('-')} />);
  expect(screen.getByText('SELECT RUN')).toBeInTheDocument();
  expect(container.querySelector('[data-bioetl-verdict-tone="SELECT RUN"]')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open Run Explorer' })).toHaveAttribute('href', catalogHref);
  expect(screen.getByText(nextActions['SELECT RUN'])).toBeInTheDocument();
  expect(request).not.toHaveBeenCalled();
});

it('shows loading until the exact run has returned its saved assessment', async () => {
  request.mockResolvedValue({
    ok: true, json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'READY' }], status_cache: freshCache }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(screen.getByRole('status')).toHaveTextContent('Loading saved readiness');
  expect(await screen.findByText('READY')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Review Exact Replay Checks' }))
    .toHaveAttribute('href', checksHref.replace('${run_id}', RUN));
});

it('invalidates the previous request when a different Run ID is selected', async () => {
  request.mockReturnValueOnce(new Promise(() => {})).mockResolvedValueOnce({
    ok: true, json: async () => ({ run_id: 'other-run', replay_readiness: [{ run_id: 'other-run', verdict: 'BLOCKED' }] }),
  });
  const view = render(<ReplayVerdict {...props(RUN)} />);
  const originalSignal = request.mock.calls[0][1].signal as AbortSignal;
  view.rerender(<ReplayVerdict {...props('other-run')} />);
  expect(originalSignal.aborted).toBe(true);
  expect(screen.getByRole('status')).toHaveTextContent('Loading saved readiness');
  expect(await screen.findByText('BLOCKED')).toBeInTheDocument();
});

it('keeps source failure distinct from a successful response without an assessment', async () => {
  request.mockResolvedValueOnce({ ok: false }).mockResolvedValueOnce({
    ok: true, json: async () => ({ run_id: 'other-run', replay_readiness: [] }),
  });
  const view = render(<ReplayVerdict {...props(RUN)} />);
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(nextActions['QUERY ERROR']);
  expect(alert.querySelector('span')).toHaveStyle({ backgroundColor: '#111827', color: '#ef4444' });
  view.rerender(<ReplayVerdict {...props('other-run')} />);
  expect(await screen.findByText('Unknown · no saved readiness')).toBeInTheDocument();
});

it('refreshes the same Run ID after a source failure', async () => {
  request.mockResolvedValueOnce({ ok: false }).mockResolvedValueOnce({
    ok: true, json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'READY' }], status_cache: freshCache }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByRole('alert')).toHaveTextContent(nextActions['QUERY ERROR']);
  act(() => {
    refreshes.next();
    refreshes.next();
  });
  expect(await screen.findByText('READY')).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls[0][0]).toBe(request.mock.calls[1][0]);
});

it.each([
  ['READY', '●', '#22c55e'],
  ['BLOCKED', '■', '#ef4444'],
  ['INSUFFICIENT', '▲', '#f59e0b'],
  ['UNSUPPORTED', '◆', '#94a3b8'],
] as const)(
  'shows the configured action and non-color marker for %s without changing the verdict',
  async (verdict, marker, color) => {
    request.mockResolvedValue({
      ok: true,
      json: async () => ({
        run_id: RUN, replay_readiness: [{ run_id: RUN, verdict, blockers: 'terminal_status, another_check' }],
        status_cache: freshCache,
      }),
    });
    const { container } = render(<ReplayVerdict {...props(RUN)} />);
    expect(await screen.findByText(verdict)).toBeInTheDocument();
    const badgeHost = container.querySelector(`[data-bioetl-verdict-tone="${verdict}"]`);
    expect(badgeHost).toBeInTheDocument();
    expect(badgeHost?.querySelector('[aria-hidden="true"]')?.textContent).toBe(marker);
    expect(badgeHost?.querySelector('output')).toHaveStyle({ color });
    expect(screen.getByText(nextActions[verdict])).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review Exact Replay Checks' })).toHaveAttribute('href', checksHref.replace('${run_id}', RUN));
    if (verdict === 'BLOCKED') {
      expect(badgeHost?.querySelector('output')).toHaveStyle({ backgroundColor: '#111827' });
      const blocker = screen.getByText('First blocker: terminal status');
      expect(blocker.nextElementSibling?.textContent).toContain(nextActions.BLOCKED);
    } else {
      expect(screen.queryByText(/First blocker:/)).not.toBeInTheDocument();
    }
  }
);

it('keeps a long first blocker readable without changing the blocked verdict', async () => {
  const blocker = 'manifest_checksum_mismatch_for_selected_run_identity_anchor';
  request.mockResolvedValue({
    ok: true,
    json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'BLOCKED', blockers: blocker }] }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByText('BLOCKED')).toBeInTheDocument();
  expect(screen.getByText(`First blocker: ${blocker.replaceAll('_', ' ')}`)).toBeInTheDocument();
  expect(screen.getByText(nextActions.BLOCKED)).toBeInTheDocument();
});

it.each([
  undefined,
  { ...freshCache, state: 'unavailable' },
  { ...freshCache, age_seconds: 90 },
  { ...freshCache, last_refresh_error: 'deadline_exceeded' },
  { ...freshCache, revoked_reason: 'identity_mismatch' },
])('does not show READY without a usable cache (%j)', async (status_cache) => {
  request.mockResolvedValue({
    ok: true,
    json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'READY' }], status_cache }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('SOURCE ERROR');
  expect(screen.queryByText('READY')).not.toBeInTheDocument();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('shows a fetch timeout as SOURCE TIMEOUT without a checks link', async () => {
  request.mockImplementation((_href: string, init?: { signal?: AbortSignal }) => (
    new Promise((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
    })
  ));
  jest.useFakeTimers();
  render(<ReplayVerdict {...props(RUN)} />);
  await act(async () => {
    jest.advanceTimersByTime(30_000);
  });
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('SOURCE TIMEOUT');
  expect(alert.querySelector('[aria-hidden="true"]')).toHaveTextContent('◷');
  expect(alert.querySelector('span')).toHaveStyle({color: '#f59e0b'});
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  jest.useRealTimers();
});

it('shows the source label and retry action returned for a failed assessment', async () => {
  request.mockResolvedValue({
    ok: true,
    json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'QUERY ERROR', status_display: 'SOURCE QUEUE' }] }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  const queue = await screen.findByText('SOURCE QUEUE');
  expect(queue.closest('output')).toHaveStyle({color: '#f59e0b'});
  expect(queue.closest('output')?.querySelector('[aria-hidden="true"]')).toHaveTextContent('…');
  expect(screen.getByText(nextActions['QUERY ERROR'])).toBeInTheDocument();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it.each([
  ['other-run', RUN],
  [RUN, 'other-run'],
  [undefined, RUN],
  [RUN, undefined],
])('rejects inconsistent saved evidence (%s, %s)', async (run_id, assessmentRunId) => {
  request.mockResolvedValue({
    ok: true,
    json: async () => ({
      run_id, replay_readiness: [{ run_id: assessmentRunId, verdict: 'READY' }], status_cache: freshCache,
    }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('SOURCE ERROR');
  expect(screen.queryByText('READY')).not.toBeInTheDocument();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it.each([
  [{ run_id: RUN, verdict: 'BLOCKED', status_display: 'READY' }],
  [{ run_id: RUN, verdict: 'READY' }, { run_id: RUN, verdict: 'BLOCKED' }],
].map((rows) => ({ rows })))('rejects contradictory assessments: $rows', async ({ rows }) => {
  request.mockResolvedValue({
    ok: true, json: async () => ({ run_id: RUN, replay_readiness: rows, status_cache: freshCache }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('SOURCE ERROR');
  expect(screen.queryByText('READY')).not.toBeInTheDocument();
});

it('ignores an old ready response after returning to the original run', async () => {
  let finish!: (response: unknown) => void;
  const early = new Promise((resolve) => { finish = resolve; });
  const ready = {
    ok: true,
    json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'READY' }], status_cache: freshCache }),
  };
  request.mockReturnValueOnce(early).mockReturnValueOnce(new Promise(() => {})).mockResolvedValueOnce({
    ok: true,
    json: async () => ({ run_id: RUN, replay_readiness: [{ run_id: RUN, verdict: 'BLOCKED' }] }),
  });
  const view = render(<ReplayVerdict {...props(RUN)} />);
  view.rerender(<ReplayVerdict {...props('other-run')} />);
  view.rerender(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByText('BLOCKED')).toBeInTheDocument();
  await act(async () => { finish(ready); await early; });
  expect(screen.queryByText('READY')).not.toBeInTheDocument();
  expect(screen.getByText('BLOCKED')).toBeInTheDocument();
});
