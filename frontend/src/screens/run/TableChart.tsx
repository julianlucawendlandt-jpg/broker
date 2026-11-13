// A chart built from every row of one result table, with its loading and error states.
import { useMemo } from 'react';

import type { RunStatus, TableName } from '../../api/service';
import type { ChartSpec } from '../../domain/charts/common';
import type { TableRecord } from '../../domain/tables';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { ChartBlock } from './ChartBlock';
import { useRecords } from './data';

export interface TableChartProps {
  runId: string;
  status: RunStatus;
  source: TableName;
  /** The rows the chart shows (and Show data lists); all rows when absent. */
  select?: (rows: readonly TableRecord[]) => TableRecord[];
  build: (rows: readonly TableRecord[]) => ChartSpec;
}

export function TableChart({ runId, status, source, select, build }: TableChartProps) {
  const { info, records, tablesError } = useRecords(runId, status, source);
  const rows = useMemo(
    () => (records.data === undefined ? undefined : select ? select(records.data) : records.data),
    [records.data, select],
  );
  const chart = useMemo(() => (rows === undefined ? undefined : build(rows)), [rows, build]);
  const error = tablesError ?? records.error;
  if (error) return <ProblemPanel error={error} />;
  if (info === undefined || rows === undefined || chart === undefined) {
    return <Skeleton height="12rem" />;
  }
  return <ChartBlock chart={chart} source={source} columns={info.columns} rows={rows} />;
}
