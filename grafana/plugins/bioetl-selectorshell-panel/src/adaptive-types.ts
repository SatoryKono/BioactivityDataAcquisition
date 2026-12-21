import type { SelectorShellOptions } from './types';
import type { DataQuery, TableCellHeight } from '@grafana/schema';
import type { DataTransformerConfig } from '@grafana/data';

export interface AdaptiveTableOptions extends SelectorShellOptions {
  viewMode?: 'selectors' | 'runs' | 'record' | 'rows' | 'current' | 'replay-verdict';
  replayVerdict?: {
    requestHref: string;
    catalogHref: string;
    checksHref: string;
    catalogLabel?: string;
    checksLabel?: string;
    nextActions?: Readonly<Record<string, string>>;
  };
  currentView?: {
    pluginId: 'stat' | 'table' | 'timeseries';
    clockScope?: 'global' | 'selected';
    queries: DataQuery[];
    transformations: DataTransformerConfig[];
    options: Record<string, unknown>;
    compactFields?: string[];
    coverageRefId?: string;
  };
  showHeader?: boolean;
  cellHeight?: TableCellHeight;
  enablePagination?: boolean;
  footer?: { enablePagination?: boolean };
  compactFields?: string[];
  reasonDetailFields?: string[];
  compactViewportOnly?: boolean;
  hiddenDetailFields?: string[];
  sortBy?: Array<{ displayName: string; desc: boolean }>;
}
