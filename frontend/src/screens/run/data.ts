// Data the result tabs share, composed from the state hooks.
import type { RunStatus, TableName } from '../../api/service';
import { useTableAll, useTables } from '../../state/hooks';

/** Every record of one table, once its TableInfo is known; with that info. */
export function useRecords(runId: string, status: RunStatus, name: TableName) {
  const tables = useTables(runId, status);
  const info = tables.data?.find((t) => t.name === name);
  const records = useTableAll(runId, status, name, info);
  return { info, records, tablesError: tables.error };
}

export type ResultTab = 'verdicts' | 'tables' | 'plots' | 'record';

export const RESULT_TABS: readonly { id: ResultTab; title: string }[] = [
  { id: 'verdicts', title: 'Verdicts' },
  { id: 'tables', title: 'Tables' },
  { id: 'plots', title: 'Plots' },
  { id: 'record', title: 'Record' },
];

export function isResultTab(x: string | null): x is ResultTab {
  return RESULT_TABS.some((t) => t.id === x);
}

/** The search string that opens the tables tab on `table`, filtered by `filter`. */
export function tablesLink(table: TableName, filter?: string): string {
  const params = new URLSearchParams({ tab: 'tables', table });
  if (filter) params.set('filter', filter);
  return `?${params.toString()}`;
}
