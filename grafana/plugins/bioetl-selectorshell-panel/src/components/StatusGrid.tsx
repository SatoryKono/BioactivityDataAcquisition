import React from 'react';
import type { Field, PanelProps } from '@grafana/data';

import type { AdaptiveTableOptions } from '../adaptive-types';

const STATUS_FIELDS = ['Processing', 'Parent workflow', 'Trust', 'Overall verdict'] as const;

const shell: React.CSSProperties = {
  boxSizing: 'border-box',
  display: 'flex',
  flexDirection: 'column',
  fontSize: 16,
  gap: 6,
  height: '100%',
  lineHeight: '20px',
  overflow: 'auto',
  padding: '4px 8px',
  width: '100%',
};

const grid: React.CSSProperties = {
  display: 'grid',
  gap: 6,
  gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
};

const cell: React.CSSProperties = {
  minWidth: 0,
  overflowWrap: 'anywhere',
};

function fieldLabel(field: Field): string {
  return field.config.displayName ?? field.config.displayNameFromDS ?? field.state?.displayName ?? field.name;
}

function fieldText(field: Field, row: number): string {
  const raw: unknown = field.values[row];
  if (raw == null) {
    return field.config.noValue ?? 'UNKNOWN';
  }
  const display = field.display?.(raw);
  return display ? `${display.prefix ?? ''}${display.text}${display.suffix ?? ''}` : String(raw);
}

function FieldValue({ field, row }: Readonly<{ field: Field; row: number }>) {
  const text = fieldText(field, row);
  const color = field.display?.(field.values[row])?.color;
  const link = field.getLinks?.({ valueRowIndex: row })?.[0];
  if (link?.href && !link.href.includes('${')) {
    return <a href={link.href} target={link.target} rel="noopener noreferrer" style={{ color }} title={text}>{text}</a>;
  }
  return <span style={{ color }} title={text}>{text}</span>;
}

export const StatusGrid: React.FC<PanelProps<AdaptiveTableOptions>> = ({ data }) => {
  if (data.state === 'Error' || (data.errors?.length ?? 0) > 0) {
    return <div role="alert" style={shell}>Source unavailable · {data.errors?.[0]?.message ?? 'Query failed'}</div>;
  }
  if (data.state === 'Loading' || data.state === 'NotStarted') {
    return <output style={shell}>Loading…</output>;
  }
  const frame = data.series.find((item) => item.length > 0 && item.fields.length > 0);
  if (!frame) {
    return <div style={shell}>No result · inspect source panel 9002</div>;
  }
  const byLabel = new Map(frame.fields.map((field) => [fieldLabel(field), field]));
  const missing = [...STATUS_FIELDS, 'Reason'].filter((name) => !byLabel.has(name));
  if (missing.length > 0) {
    return <div role="alert" style={shell}>UNKNOWN · Required fields unavailable</div>;
  }
  const reason = byLabel.get('Reason')!;
  return (
    <div style={shell} data-bioetl-status-grid="true">
      <div style={grid}>
        {STATUS_FIELDS.map((name) => {
          const field = byLabel.get(name)!;
          return (
            <div key={name} style={cell}>
              <div style={{ fontWeight: 600 }}>{name}</div>
              <FieldValue field={field} row={0} />
            </div>
          );
        })}
      </div>
      <div style={cell}>
        <div style={{ fontWeight: 600 }}>Reason</div>
        <div style={{ overflowWrap: 'anywhere', userSelect: 'text', whiteSpace: 'pre-wrap' }}>
          <FieldValue field={reason} row={0} />
        </div>
      </div>
    </div>
  );
};
