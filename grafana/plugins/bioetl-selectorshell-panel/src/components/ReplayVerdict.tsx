import React, { useEffect, useState } from 'react';
import type { PanelProps } from '@grafana/data';
import { RefreshEvent } from '@grafana/runtime';
import type { AdaptiveTableOptions } from '../adaptive-types';

const messageStyle: React.CSSProperties = {
  alignItems: 'center',
  display: 'flex',
  flexDirection: 'column',
  fontSize: 16,
  gap: 4,
  height: '100%',
  justifyContent: 'center',
  padding: '0 8px',
  textAlign: 'center',
};

type SavedVerdict = {
  verdict?: string;
  status_display?: string;
};

type VerdictState =
  | { status: 'ready'; value: string }
  | { status: 'empty' }
  | { status: 'error' }
  | { status: 'loading' };

type VerdictProps = PanelProps<AdaptiveTableOptions>;

const SavedReadiness: React.FC<{
  requestHref: string;
  checksHref: string;
  eventBus: VerdictProps['eventBus'];
}> = ({ requestHref, checksHref, eventBus }) => {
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
        setResult({ status: 'error' });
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
          const value = readiness?.status_display || readiness?.verdict;
          setResult(value ? { status: 'ready', value } : { status: 'empty' });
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
    return <div role="alert" style={messageStyle}>Saved readiness unavailable</div>;
  }
  if (result.status === 'empty') {
    return <output style={messageStyle}>Unknown · no saved readiness</output>;
  }
  return (
    <div style={messageStyle}>
      <output><strong>{result.value}</strong></output>
      <a href={checksHref}>View replay checks</a>
    </div>
  );
};

export const ReplayVerdict: React.FC<VerdictProps> = ({ eventBus, options, replaceVariables }) => {
  const replay = options.replayVerdict;
  if (!replay) { return <div role="alert" style={messageStyle}>Saved readiness unavailable</div>; }
  const runId = replaceVariables('${run_id}');
  if (!runId || runId === '-' || runId === '${run_id}') {
    return <div style={messageStyle}><a href={replaceVariables(replay.catalogHref)}>Select run</a></div>;
  }
  const requestHref = replaceVariables(replay.requestHref);
  return (
    <SavedReadiness
      key={requestHref}
      requestHref={requestHref}
      checksHref={replaceVariables(replay.checksHref)}
      eventBus={eventBus}
    />
  );
};
