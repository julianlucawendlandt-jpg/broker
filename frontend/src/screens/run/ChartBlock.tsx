// A chart of one table's rows, its source named under it, and a Show data toggle (spec 7.7).
import { useState } from 'react';

import type { TableName } from '../../api/service';
import type { ChartSpec } from '../../domain/charts/common';
import type { TableRecord } from '../../domain/tables';
import { Chart } from '../../ui/Chart';
import { DataTable } from '../../ui/DataTable';

function plotted(chart: ChartSpec): number {
  const data = chart.spec.data;
  return data && 'values' in data && Array.isArray(data.values) ? data.values.length : 0;
}

export interface ChartBlockProps {
  chart: ChartSpec;
  source: TableName;
  columns: readonly string[];
  rows: readonly TableRecord[];
}

export function ChartBlock({ chart, source, columns, rows }: ChartBlockProps) {
  const [showData, setShowData] = useState(false);
  return (
    <div className="card" style={{ marginBottom: '1rem' }}>
      {plotted(chart) === 0 ? (
        <p className="muted">No finite values to plot{chart.note ? ` (${chart.note})` : ''}.</p>
      ) : (
        <Chart spec={chart.spec} note={chart.note} />
      )}
      <div className="row spread">
        <small className="muted">
          Source: table <code>{source}</code>
        </small>
        <button type="button" aria-expanded={showData} onClick={() => setShowData((s) => !s)}>
          {showData ? 'Hide data' : 'Show data'}
        </button>
      </div>
      {showData ? <DataTable columns={columns} rows={rows} caption={`Rows of ${source}`} /> : null}
    </div>
  );
}
