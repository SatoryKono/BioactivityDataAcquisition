import React, { useEffect, useState } from 'react';
import type { GrafanaTheme2, PanelProps } from '@grafana/data';
import { RefreshEvent } from '@grafana/runtime';
import { useTheme2 } from '@grafana/ui';
import type { AdaptiveTableOptions } from '../adaptive-types';

const messageStyle: React.CSSProperties = {
  alignItems: 'center',
  display: 'flex',
  flexDirection: 'column',
  fontSize: 14,
  gap: 4,
  height: '100%',
  justifyContent: 'safe center',
  overflowY: 'auto',
  overflowWrap: 'anywhere',
  padding: '0 8px',
  textAlign: 'center',
  whiteSpace: 'normal',
};

type SemanticTone = {
  marker: string;
  color: string;
  bg: string;
  border: string;
  dashed?: boolean;
};

function verdictTone(key: string | undefined, theme: GrafanaTheme2): SemanticTone {
  const normalized = (key ?? '').toUpperCase();
  if (normalized === 'READY') {
    return {
      marker: '●',
      color: theme.colors.success.text,
      bg: theme.colors.success.transparent,
      border: theme.colors.success.border,
    };
  }
  if (normalized === 'BLOCKED') {
    return {
      marker: '■',
      color: theme.colors.error.text,
      bg: theme.colors.background.primary,
      border: theme.colors.error.border,
    };
  }
  const warningMarkers: Record<string, string> = {
    INSUFFICIENT: '▲', 'SOURCE TIMEOUT': '◷', 'SOURCE QUEUE': '…',
  };
  if (Object.hasOwn(warningMarkers, normalized)) {
    return {
      marker: warningMarkers[normalized],
      color: theme.colors.warning.text,
      bg: theme.colors.warning.transparent,
      border: theme.colors.warning.border,
      dashed: normalized !== 'INSUFFICIENT',
    };
  }
  if (normalized.includes('ERROR')) {
    return {
      marker: '✕',
      color: theme.colors.error.text,
      bg: theme.colors.background.primary,
      border: theme.colors.error.border,
      dashed: true,
    };
  }
  return {
    marker: ({ UNSUPPORTED: '◆', 'SELECT RUN': '○' } as Record<string, string>)[normalized] ?? '◇',
    color: theme.colors.text.secondary,
    bg: theme.colors.background.secondary,
    border: theme.colors.border.medium,
  };
}

function pillStyle(tone: SemanticTone): React.CSSProperties {
  return {
    alignItems: 'center',
    backgroundColor: tone.bg,
    border: `1px ${tone.dashed ? 'dashed' : 'solid'} ${tone.border}`,
    borderRadius: 6,
    color: tone.color,
    display: 'inline-flex',
    gap: 6,
    padding: '2px 10px',
  };
}

type SavedVerdict = {
  run_id?: string;
  verdict?: string;
  status_display?: string;
  blockers?: string;
};

type CacheStatus = {
  state?: string;
  age_seconds?: number | null;
  maximum_age_seconds?: number;
  last_refresh_error?: string | null;
  revoked_reason?: string;
};

function usableReadinessCache(cache: CacheStatus | undefined): boolean {
  return !!cache
    && (cache.state === 'fresh' || cache.state === 'stale')
    && typeof cache.age_seconds === 'number'
    && cache.age_seconds >= 0
    && typeof cache.maximum_age_seconds === 'number'
    && cache.age_seconds < cache.maximum_age_seconds
    && cache.last_refresh_error === null
    && !cache.revoked_reason;
}

type VerdictState =
  | { status: 'ready'; value: string; verdict?: string; firstBlocker?: string }
  | { status: 'empty' }
  | { status: 'error'; timedOut?: true }
  | { status: 'loading' };

type VerdictProps = PanelProps<AdaptiveTableOptions>;

const SavedReadiness: React.FC<{
  runId: string;
  requestHref: string;
  checksHref: string;
  checksLabel: string;
  eventBus: VerdictProps['eventBus'];
  nextActions?: Readonly<Record<string, string>>;
}> = ({ runId, requestHref, checksHref, checksLabel, eventBus, nextActions }) => {
  const theme = useTheme2();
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
          const payload = (await response.json()) as { run_id?: string; replay_readiness?: SavedVerdict[]; status_cache?: CacheStatus };
          if (signal.aborted) { return; }
          const readiness = payload.replay_readiness?.[0];
          const verdict = readiness?.verdict;
          // Reject a mismatched envelope or assessment even if the cache is fresh.
          const wrongRun = payload.run_id !== runId || (readiness && readiness.run_id !== runId);
          const unsafeReady = verdict === 'READY' && !usableReadinessCache(payload.status_cache);
          const conflictingLabel = readiness?.status_display === 'READY' && verdict !== 'READY';
          if (wrongRun || unsafeReady || conflictingLabel || (payload.replay_readiness?.length ?? 0) > 1) {
            setResult({ status: 'error' });
            return;
          }
          const value = readiness?.status_display || verdict;
          const firstBlocker = verdict === 'BLOCKED' ? readiness?.blockers?.split(', ', 1)[0] : undefined;
          setResult(value ? { status: 'ready', value, verdict, firstBlocker } : { status: 'empty' });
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
  }, [eventBus, requestHref, runId]);

  if (result.status === 'loading') {
    return <output style={messageStyle}>Loading saved readiness</output>;
  }
  if (result.status === 'error') {
    const label = result.timedOut ? 'SOURCE TIMEOUT' : 'SOURCE ERROR';
    const tone = verdictTone(label, theme);
    return (
      <div role="alert" style={messageStyle} data-bioetl-verdict-tone={label}>
        <span style={pillStyle(tone)}>
          <span aria-hidden="true">{tone.marker}</span>
          <strong>{label}</strong>
        </span>
        <span>{nextActions?.['QUERY ERROR'] ?? 'Saved readiness unavailable'}</span>
      </div>
    );
  }
  if (result.status === 'empty') {
    const tone = verdictTone('UNKNOWN', theme);
    return (
      <output style={messageStyle} data-bioetl-verdict-tone="UNKNOWN">
        <span style={pillStyle(tone)}>
          <span aria-hidden="true">{tone.marker}</span>
          <span>Unknown · no saved readiness</span>
        </span>
      </output>
    );
  }
  const verdictKey = result.verdict ?? result.value;
  const toneKey = result.verdict === 'QUERY ERROR' ? result.value : verdictKey;
  const tone = verdictTone(toneKey, theme);
  const action = nextActions?.[verdictKey];
  const firstBlocker = result.firstBlocker;
  return (
    <div style={messageStyle} data-bioetl-verdict-tone={toneKey}>
      <output style={pillStyle(tone)}>
        <span aria-hidden="true">{tone.marker}</span>
        <strong style={{ fontSize: 22 }}>{result.value}</strong>
      </output>
      {firstBlocker && firstBlocker !== '—' && <span>First blocker: {firstBlocker.replaceAll('_', ' ')}</span>}
      {result.verdict === 'QUERY ERROR' ? (
        <span>{action}</span>
      ) : (
        <span>{action && <><span>{action}</span>{' · '}</>}<a href={checksHref}>{checksLabel}</a></span>
      )}
    </div>
  );
};

export const ReplayVerdict: React.FC<VerdictProps> = ({ eventBus, options, replaceVariables }) => {
  const theme = useTheme2();
  const replay = options.replayVerdict;
  if (!replay) {
    const tone = verdictTone('SOURCE ERROR', theme);
    return (
      <div role="alert" style={messageStyle} data-bioetl-verdict-tone="SOURCE ERROR">
        <span style={pillStyle(tone)}>
          <span aria-hidden="true">{tone.marker}</span>
          <span>Saved readiness unavailable</span>
        </span>
      </div>
    );
  }
  const runId = replaceVariables('${run_id}');
  if (!runId || runId === '-' || runId === '${run_id}') {
    const tone = verdictTone('SELECT RUN', theme);
    return (
      <div style={messageStyle} data-bioetl-verdict-tone="SELECT RUN">
        <output style={pillStyle(tone)}>
          <span aria-hidden="true">{tone.marker}</span>
          <strong style={{ fontSize: 22 }}>SELECT RUN</strong>
        </output>
        <span>{replay.nextActions?.['SELECT RUN'] && <><span>{replay.nextActions['SELECT RUN']}</span>{' · '}</>}
          <a href={replaceVariables(replay.catalogHref)}>{replay.catalogLabel ?? 'Open Run Explorer'}</a></span>
      </div>
    );
  }
  const requestHref = replaceVariables(replay.requestHref);
  return (
    <SavedReadiness
      key={requestHref}
      runId={runId}
      requestHref={requestHref}
      checksHref={replaceVariables(replay.checksHref)}
      checksLabel={replay.checksLabel ?? 'Review Exact Replay Checks'}
      eventBus={eventBus}
      nextActions={replay.nextActions}
    />
  );
};
