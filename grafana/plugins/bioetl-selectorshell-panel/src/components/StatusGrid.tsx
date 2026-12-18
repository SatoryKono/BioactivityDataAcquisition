import React from 'react';
import type { Field, PanelProps } from '@grafana/data';

import type { AdaptiveTableOptions } from '../adaptive-types';

const STATUS_FIELDS = ['Processing', 'Parent workflow', 'Trust', 'Overall verdict'] as const;

// Grafana can keep the source field name while the panel override renames the
// visible label. Overall verdict is displayed as Verdict on this panel.
const STATUS_ALIASES: Record<(typeof STATUS_FIELDS)[number] | 'Reason', readonly string[]> = {
  Processing: ['Processing', 'execution_state'],
  'Parent workflow': ['Parent workflow', 'run_parent_workflow'],
  Trust: ['Trust', 'saved_trust'],
  'Overall verdict': ['Overall verdict', 'Verdict', 'run_verdict'],
  Reason: ['Reason', 'run_reason_brief'],
};

const shell: React.CSSProperties = {
  boxSizing: 'border-box',
  display: 'flex',
  flexDirection: 'column',
  fontSize: 16,
  gap: 2,
  height: '100%',
  lineHeight: '18px',
  overflow: 'auto',
  padding: '2px 8px',
  width: '100%',
};

const grid: React.CSSProperties = {
  display: 'grid',
  gap: '2px 8px',
  gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
};

const cell: React.CSSProperties = {
  minWidth: 0,
  overflowWrap: 'anywhere',
};

const inlineCell: React.CSSProperties = {
  ...cell,
  display: 'flex',
  gap: 6,
  alignItems: 'baseline',
};

function fieldLabel(field: Field): string {
  return field.config.displayName ?? field.config.displayNameFromDS ?? field.state?.displayName ?? field.name;
}

function findStatusField(fields: Field[], label: keyof typeof STATUS_ALIASES): Field | undefined {
  const aliases = STATUS_ALIASES[label];
  return fields.find((field) => aliases.includes(field.name) || aliases.includes(fieldLabel(field)));
}

function fieldText(field: Field, row: number): string {
  const raw: unknown = field.values[row];
  if (raw == null) {
    return field.config.noValue ?? 'UNKNOWN';
  }
  const display = field.display?.(raw);
  if (display) {
    return `${display.prefix ?? ''}${display.text}${display.suffix ?? ''}`;
  }
  if (typeof raw === 'string' || typeof raw === 'number' || typeof raw === 'boolean') {
    return String(raw);
  }
  return field.config.noValue ?? 'UNKNOWN';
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
  const missing = ([...STATUS_FIELDS, 'Reason'] as const).filter((name) => !findStatusField(frame.fields, name));
  if (missing.length > 0) {
    return <div role="alert" style={shell}>UNKNOWN · Required fields unavailable</div>;
  }
  const reason = findStatusField(frame.fields, 'Reason')!;
  return (
    <div style={shell} data-bioetl-status-grid="true">
      <div style={grid}>
        {STATUS_FIELDS.map((name) => {
          const field = findStatusField(frame.fields, name)!;
          return (
            <div key={name} style={inlineCell}>
              <span style={{ fontWeight: 600 }}>{fieldLabel(field)}</span>
              <FieldValue field={field} row={0} />
            </div>
          );
        })}
      </div>
      <div style={inlineCell}>
        <span style={{ fontWeight: 600 }}>{fieldLabel(reason)}</span>
        <div style={{ overflowWrap: 'anywhere', userSelect: 'text', whiteSpace: 'pre-wrap' }}>
          <FieldValue field={reason} row={0} />
        </div>
      </div>
    </div>
  );
};
