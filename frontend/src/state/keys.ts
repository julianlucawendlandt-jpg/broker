// Every query key of the app (spec 6.2, builder spec 6.1); no other file builds one.
import type { TableName } from '../api/service';

export interface RunFilter {
  dataset?: string;
}

export const keys = {
  health: ['health'] as const,
  adapters: ['adapters'] as const,
  adapter: (name: string) => ['adapters', name] as const,
  adapterVersions: (name: string) => ['adapters', name, 'versions'] as const,
  datasets: ['datasets'] as const,
  dataset: (id: string) => ['datasets', id] as const,
  snapshots: ['snapshots'] as const,
  preview: (id: string, settingsHash: string) => ['datasets', id, 'preview', settingsHash] as const,
  runs: (filter: RunFilter) => ['runs', filter] as const,
  run: (id: string) => ['runs', id] as const,
  verdicts: (id: string) => ['runs', id, 'verdicts'] as const,
  tables: (id: string) => ['runs', id, 'tables'] as const,
  table: (id: string, name: TableName, offset: number, limit: number) =>
    ['runs', id, 'table', name, offset, limit] as const,
  tableAll: (id: string, name: TableName) => ['runs', id, 'table-all', name] as const,
  record: (id: string) => ['runs', id, 'record'] as const,
  drafts: ['drafts'] as const,
  draft: (id: string) => ['drafts', id] as const,
  draftFile: (id: string, path: string) => ['drafts', id, 'file', path] as const,
  validation: (id: string) => ['drafts', id, 'validation'] as const,
  /** The content hash in the key makes a preview of older content a different entry. */
  featurePreview: (id: string, feature: string, nUnits: number, contentHash: string) =>
    ['drafts', id, 'preview', feature, nUnits, contentHash] as const,
  /** Every file of a draft (an import or upload rewrites them). */
  draftFiles: (id: string) => ['drafts', id, 'file'] as const,
  discoveryModules: ['discovery-modules'] as const,
  /** The discovery runs on a dataset's data (DS-24: discovery runs on datasets). */
  discoveryRuns: (datasetId: string) => ['datasets', datasetId, 'discovery-runs'] as const,
  /** A run's review does not change once written. */
  discoveryRun: (runId: string) => ['discovery-runs', runId] as const,
  job: (jobId: string) => ['jobs', jobId] as const,
  learnedSets: ['learned-sets'] as const,
  featureSpec: (name: string, version: string | null) =>
    ['feature-specs', name, version ?? 'latest'] as const,
  /** Plans themselves are not cached: usePlan sends each one (planning frontend spec 6). */
  planPresets: ['plan-presets'] as const,
};

/** ['datasets'] and ['datasets', id]: the views that show run counts. */
export const isDatasetView = (key: readonly unknown[]): boolean =>
  key[0] === 'datasets' && key.length <= 2;

/** ['runs', {…}]: the run lists. */
export const isRunList = (key: readonly unknown[]): boolean =>
  key[0] === 'runs' && typeof key[1] === 'object' && key[1] !== null;
