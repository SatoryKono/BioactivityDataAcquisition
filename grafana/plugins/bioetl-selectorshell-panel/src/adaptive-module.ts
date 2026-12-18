import React from 'react';
import { PanelPlugin, type PanelProps } from '@grafana/data';
import type { TableFieldOptions } from '@grafana/ui';
import { AdaptiveTable } from './components/AdaptiveTable';
import { CurrentPanel } from './components/CurrentPanel';
import { ReplayVerdict } from './components/ReplayVerdict';
import { SimplePanel } from './components/SimplePanel';
import { StatusGrid } from './components/StatusGrid';
import type { AdaptiveTableOptions } from './adaptive-types';

// Separate managed entrypoint: the previously accepted selector-shell build
// and its immutable host image retain their original inputs and behaviour.
const ManagedPanel: React.FC<PanelProps<AdaptiveTableOptions>> = (props) => {
  if (props.options.viewMode === 'replay-verdict') {
    return React.createElement(ReplayVerdict, props);
  }
  if (props.options.viewMode === 'status-grid') {
    return React.createElement(StatusGrid, props);
  }
  if (props.options.viewMode === 'current') {
    return React.createElement(CurrentPanel, props);
  }
  if (props.options.viewMode && props.options.viewMode !== 'selectors') {
    return React.createElement(AdaptiveTable, props);
  }
  return React.createElement(SimplePanel, props);
};

const managedEditor = () => React.createElement('span', null, 'Provided by dashboard provisioning.');

export const plugin = new PanelPlugin<AdaptiveTableOptions, TableFieldOptions>(ManagedPanel)
  .useFieldConfig({
    useCustomConfig: (builder) => {
      builder
        .addNumberInput({ path: 'width', name: 'Column width' })
        .addNumberInput({ path: 'minWidth', name: 'Minimum column width' })
        .addBooleanSwitch({ path: 'hidden', name: 'Hide column', defaultValue: false })
        .addBooleanSwitch({ path: 'inspect', name: 'Inspect cell', defaultValue: false })
        .addBooleanSwitch({ path: 'filterable', name: 'Filter column', defaultValue: false });
      // Retain the native table's object-valued configuration in this managed,
      // read-only profile. Unregistered custom overrides are dropped by Grafana.
      for (const key of ['cellOptions', 'hideFrom', 'wrapText', 'wrapHeaderText', 'align', 'tooltip.field']) {
        builder.addCustomEditor({
          id: key, path: key, name: key,
          editor: managedEditor, override: managedEditor,
          process: (value: unknown) => value,
          shouldApply: () => true,
        });
      }
    },
  })
  .setNoPadding()
  .setPanelOptions((builder) => builder.addSelect({
    path: 'viewMode',
    name: 'Panel content',
    defaultValue: 'selectors',
    settings: {
      options: [
        { label: 'Selector shell', value: 'selectors' },
        { label: 'Responsive run catalog', value: 'runs' },
        { label: 'Responsive record', value: 'record' },
        { label: 'Responsive evidence rows', value: 'rows' },
        { label: 'Independent current observations', value: 'current' },
        { label: 'Saved replay verdict', value: 'replay-verdict' },
        { label: 'Selected-run status grid', value: 'status-grid' },
      ],
    },
  }));
