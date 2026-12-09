import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { Subject } from 'rxjs';
import type { PanelProps } from '@grafana/data';
import type { AdaptiveTableOptions } from '../adaptive-types';
import { ReplayVerdict } from './ReplayVerdict';

jest.mock('@grafana/runtime', () => ({ RefreshEvent: class RefreshEvent {} }));

const RUN = '8a7c8000-396c-5244-9436-27ff1ccbd95f';
const requestHref = '/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/selected-run-status?run_id=${run_id}';
const catalogHref = '/d/bioetl-run-explorer-v1/1-run-explorer?var-run_id=-';
const checksHref = '/d/bioetl-control-plane-v1/2-replay-readiness?var-run_id=${run_id}&viewPanel=9423';
const originalFetch = globalThis.fetch;
const request = jest.fn();
const refreshes = new Subject<void>();
const eventBus = { getStream: () => refreshes };
const props = (runId: string): PanelProps<AdaptiveTableOptions> => ({
  eventBus,
  options: { replayVerdict: { requestHref, catalogHref, checksHref } },
  replaceVariables: (value: string) => value.replace('${run_id}', runId),
}) as unknown as PanelProps<AdaptiveTableOptions>;

beforeEach(() => {
  request.mockReset();
  globalThis.fetch = request;
});
afterEach(() => { globalThis.fetch = originalFetch; });

it('directs a missing selection to the catalog without reading run evidence', () => {
  render(<ReplayVerdict {...props('-')} />);
  expect(screen.getByRole('link', { name: 'Select run' })).toHaveAttribute('href', catalogHref);
  expect(request).not.toHaveBeenCalled();
});

it('shows loading until the exact run has returned its saved assessment', async () => {
  request.mockResolvedValue({
    ok: true, json: async () => ({ replay_readiness: [{ verdict: 'READY' }] }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(screen.getByRole('status')).toHaveTextContent('Loading saved readiness');
  expect(await screen.findByText('READY')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'View replay checks' }))
    .toHaveAttribute('href', checksHref.replace('${run_id}', RUN));
});

it('invalidates the previous request when a different Run ID is selected', async () => {
  request.mockReturnValueOnce(new Promise(() => {})).mockResolvedValueOnce({
    ok: true, json: async () => ({ replay_readiness: [{ verdict: 'BLOCKED' }] }),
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
    ok: true, json: async () => ({ replay_readiness: [] }),
  });
  const view = render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Saved readiness unavailable');
  view.rerender(<ReplayVerdict {...props('other-run')} />);
  expect(await screen.findByText('Unknown · no saved readiness')).toBeInTheDocument();
});

it('refreshes the same Run ID after a source failure', async () => {
  request.mockResolvedValueOnce({ ok: false }).mockResolvedValueOnce({
    ok: true, json: async () => ({ replay_readiness: [{ verdict: 'READY' }] }),
  });
  render(<ReplayVerdict {...props(RUN)} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Saved readiness unavailable');
  act(() => {
    refreshes.next();
    refreshes.next();
  });
  expect(await screen.findByText('READY')).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls[0][0]).toBe(request.mock.calls[1][0]);
});
