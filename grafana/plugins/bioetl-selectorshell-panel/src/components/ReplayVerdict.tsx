import React, { useEffect, useState } from 'react';
import type { PanelProps } from '@grafana/data';
import { RefreshEvent } from '@grafana/runtime';
import type { AdaptiveTableOptions } from '../adaptive-types';

const messageStyle: React.CSSProperties = {
  alignItems: 'center',
  display: 'flex',
  flexDirection: 'column',
  fontSize: 16,
  gap: 2,
  height: '100%',
  justifyContent: 'safe center',
  overflowY: 'auto',
  overflowWrap: 'anywhere',
  padding: '0 8px',
  textAlign: 'center',
  whiteSpace: 'normal',
};

type SavedVerdict = {
  verdict?: string;
  status_display?: string;
  blockers?: string;
  explanation?: string;
};

type VerdictState =
  | { status: 'ready'; value: string; verdict?: string; firstBlocker?: string; explanation?: string }
  | { status: 'empty' }
  | { status: 'error'; timedOut?: true }
  | { status: 'loading' };

type VerdictProps = PanelProps<AdaptiveTableOptions>;

const SavedReadiness: React.FC<{
  requestHref: string;
  checksHref: string;
  eventBus: VerdictProps['eventBus'];
  nextActions?: Readonly<Record<string, string>>;
}> = ({ requestHref, checksHref, eventBus, nextActions }) => {
  const [result, setResult] = useState<VerdictState>({ status: 'loading' });

  useEffect(() => {
    let cancel: (() => void) | undefined;
    const refresh = () => {
      cancel?.();
      const controller = new AbortController();
      const { signal } = controller;
      setResult({ status: 'loading' });
      const deadline = setTimeout(() => {
        controller.abort();
        setResult({ status: 'error', timedOut: true });
      }, 30_000);
      cancel = () => {
        clearTimeout(deadline);
        controller.abort();
      };
      fetch(requestHref, { credentials: 'same-origin', signal })
        .then(async (response) => {
          if (!response.ok) { throw new Error('Saved readiness query failed'); }
          const payload = (await response.json()) as { replay_readiness?: SavedVerdict[] };
          if (signal.aborted) { return; }
          const readiness = payload.replay_readiness?.[0];
          const verdict = readiness?.verdict;
          const value = readiness?.status_display || verdict;
          const firstBlocker = verdict === 'BLOCKED' ? readiness?.blockers?.split(', ', 1)[0] : undefined;
          setResult(value ? { status: 'ready', value, verdict, firstBlocker, explanation: readiness?.explanation } : { status: 'empty' });
        })
        .catch(() => {
          if (!signal.aborted) { setResult({ status: 'error' }); }
        })
        .finally(() => clearTimeout(deadline));
    };
    let refreshTimer: ReturnType<typeof setTimeout> | undefined;
    const subscription = eventBus.getStream(RefreshEvent).subscribe(() => {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(refresh, 200);
    });
    refresh();
    return () => {
      subscription.unsubscribe();
      clearTimeout(refreshTimer);
      cancel?.();
    };
  }, [eventBus, requestHref]);

  if (result.status === 'loading') {
    return <output style={messageStyle}>Loading saved readiness</output>;
  }
  if (result.status === 'error') {
    return (
      <div role="alert" style={messageStyle}>
        <strong>{result.timedOut ? 'SOURCE TIMEOUT' : 'SOURCE ERROR'}</strong>
        <span>{nextActions?.['QUERY ERROR'] ?? 'Saved readiness unavailable'}</span>
      </div>
    );
  }
  if (result.status === 'empty') {
    return <output style={messageStyle}>Unknown · no saved readiness</output>;
  }
  const action = nextActions?.[result.verdict ?? result.value];
  const firstBlocker = result.firstBlocker;
  return (
    <div style={messageStyle}>
      <output><strong style={{ fontSize: 22 }}>{result.value}</strong></output>
      {result.explanation ? <span>{result.explanation}</span> : null}
      {firstBlocker && firstBlocker !== '—' && <span>First blocker: {firstBlocker.replaceAll('_', ' ')}</span>}
      {result.verdict === 'QUERY ERROR' ? (
        <span>{action}</span>
      ) : (
        <a href={checksHref}>{action ?? 'View replay checks'}</a>
      )}
    </div>
  );
};

export const ReplayVerdict: React.FC<VerdictProps> = ({ eventBus, options, replaceVariables }) => {
  const replay = options.replayVerdict;
  if (!replay) { return <div role="alert" style={messageStyle}>Saved readiness unavailable</div>; }
  const runId = replaceVariables('${run_id}');
  if (!runId || runId === '-' || runId === '${run_id}') {
    return (
      <div style={messageStyle}>
        <output><strong>SELECT RUN</strong></output>
        <a href={replaceVariables(replay.catalogHref)}>{replay.nextActions?.['SELECT RUN'] ?? 'Select run'}</a>
      </div>
    );
  }
  const requestHref = replaceVariables(replay.requestHref);
  return (
    <SavedReadiness
      key={requestHref}
      requestHref={requestHref}
      checksHref={replaceVariables(replay.checksHref)}
      eventBus={eventBus}
      nextActions={replay.nextActions}
    />
  );
};
