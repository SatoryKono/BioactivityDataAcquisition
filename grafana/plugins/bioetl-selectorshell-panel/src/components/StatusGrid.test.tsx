import React from 'react';
import { render, screen } from '@testing-library/react';
import type { Field, FieldType, LoadingState, PanelProps } from '@grafana/data';

import type { AdaptiveTableOptions } from '../adaptive-types';
import { StatusGrid } from './StatusGrid';

const field = (name: string, value: string, color?: string): Field => ({
  name,
  type: 'string' as FieldType,
  config: { displayName: name },
  values: [value],
  display: (raw) => ({ text: String(raw), numeric: NaN, color }),
});

const props = (fields: Field[], state: LoadingState = 'Done' as LoadingState): PanelProps<AdaptiveTableOptions> => ({
  data: { series: [{ length: 1, fields }], state, errors: [] },
}) as unknown as PanelProps<AdaptiveTableOptions>;

it('keeps SUCCESS processing, FAILED parent workflow and ERROR overall distinct', () => {
  render(<StatusGrid {...props([
    field('Processing', 'SUCCESS', 'green'),
    field('Parent workflow', 'FAILED', 'red'),
    field('Trust', 'OK', 'green'),
    field('Overall verdict', 'ERROR', 'red'),
    field('Reason', 'Parent workflow failed after this pipeline completed successfully. '.repeat(4)),
  ])} />);
  expect(screen.getByText('SUCCESS')).toBeInTheDocument();
  expect(screen.getByText('FAILED')).toBeInTheDocument();
  expect(screen.getByText('ERROR')).toBeInTheDocument();
  expect(screen.getByText(/Parent workflow failed after this pipeline completed successfully/)).toBeInTheDocument();
  expect(screen.getByText('Reason')).toBeInTheDocument();
});

it('keeps a missing result distinct from a query error', () => {
  const empty = render(<StatusGrid {...props([])} />);
  expect(screen.getByText('No result · inspect source panel 9002')).toBeInTheDocument();
  empty.unmount();
  render(<StatusGrid {...({
    data: { series: [], state: 'Error', errors: [{ message: 'timeout' }] },
  } as unknown as PanelProps<AdaptiveTableOptions>)} />);
  expect(screen.getByRole('alert')).toHaveTextContent('Source unavailable · timeout');
});
