// Every query key of the app (spec 6.2); no other file builds one.
import type { TableName } from '../api/service';

export interface RunFilter {
  dataset?: string;
}

export const keys = {
  health: ['health'] as const,
  adapters: ['adapters'] as const,
  datasets: ['datasets'] as const,
  dataset: (id: string) => ['datasets', id] as const,
  preview: (id: string, settingsHash: string) => ['datasets', id, 'preview', settingsHash] as const,
  runs: (filter: RunFilter) => ['runs', filter] as const,
  run: (id: string) => ['runs', id] as const,
  verdicts: (id: string) => ['runs', id, 'verdicts'] as const,
  tables: (id: string) => ['runs', id, 'tables'] as const,
  table: (id: string, name: TableName, offset: number, limit: number) =>
    ['runs', id, 'table', name, offset, limit] as const,
  tableAll: (id: string, name: TableName) => ['runs', id, 'table-all', name] as const,
  record: (id: string) => ['runs', id, 'record'] as const,
};

/** ['datasets'] and ['datasets', id]: the views that show run counts. */
export const isDatasetView = (key: readonly unknown[]): boolean =>
  key[0] === 'datasets' && key.length <= 2;

/** ['runs', {…}]: the run lists. */
export const isRunList = (key: readonly unknown[]): boolean =>
  key[0] === 'runs' && typeof key[1] === 'object' && key[1] !== null;
