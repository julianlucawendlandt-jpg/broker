// The port: the only view of the backend the app has (spec section 4.2). Types are the
// generated DTOs, re-exported under stable names; nothing here is hand-written API shape.
import type {
  AnalysisSettings,
  Dataset,
  EventRunError,
  EventRunStatus,
  EventSpecFinished,
  EventTaskFinished,
  Evidence,
  Health,
  Run,
  SpecPreview,
  StoredAdapterInfo,
  TableInfo,
  TablePage,
  Verdict,
} from './generated';

/** GET /adapters and /adapters/{name}: built-in and stored adapters (adapter builder spec,
 * AB-22 in docs/ADAPTER_BUILDER_SPEC_CHANGES.md); the app reads only the AdapterInfo part. */
export type AdapterInfo = StoredAdapterInfo;

export type {
  AnalysisSettings,
  Dataset,
  DropInfo,
  EventRunError,
  EventRunStatus,
  EventSpecFinished,
  EventTaskFinished,
  Evidence,
  Health,
  HypothesisInfo,
  Modifier,
  Problem,
  QcInfo,
  ReadsInfo,
  ReplicateInfo,
  Run,
  RunRef,
  SettingInfo,
  SkipReason,
  SpecInfo,
  SpecPreview,
  TableInfo,
  TablePage,
  Verdict,
  VerdictLabel,
} from './generated';
export { ApiError, isCode, toApiError } from './problem';

export type RunStatus = Run['status'];
export type TaskStatus = EventTaskFinished['status'];

/** A real-valued result: a finite number, or "Infinity" / "-Infinity" / "NaN". */
export type Real = NonNullable<Evidence['g_rw']>;

export const TABLE_NAMES = [
  'tasks',
  'verdicts',
  'transfer',
  'nulls',
  'dispersion',
  'resolution',
  'forecast',
  'power',
  'identifiability',
  'design',
  'qc_units',
  'qc_reads',
] as const;
export type TableName = (typeof TABLE_NAMES)[number];

export type RunEvent =
  | { id: number; type: 'run.status'; data: EventRunStatus }
  | { id: number; type: 'task.finished'; data: EventTaskFinished }
  | { id: number; type: 'spec.finished'; data: EventSpecFinished }
  | { id: number; type: 'run.error'; data: EventRunError };
export type RunEventType = RunEvent['type'];

export interface Subscription {
  close(): void;
}

export interface UploadFile {
  path: string; // relative to the chosen folder, "/"-separated
  file: Blob;
}

/** Every method resolves with the DTO or rejects with an ApiError; nothing else is thrown. */
export interface AnalysisService {
  health(): Promise<Health>;
  listAdapters(): Promise<AdapterInfo[]>;
  registerDataset(manifestPath: string): Promise<Dataset>;
  uploadDataset(
    files: UploadFile[],
    onProgress?: (sent: number, total: number) => void,
  ): Promise<Dataset>;
  listDatasets(): Promise<Dataset[]>;
  getDataset(id: string): Promise<Dataset>;
  deleteDataset(id: string): Promise<void>;
  previewSpecs(datasetId: string, settings: AnalysisSettings): Promise<SpecPreview>;
  createRun(datasetId: string, settings?: AnalysisSettings): Promise<Run>;
  listRuns(datasetId?: string): Promise<Run[]>;
  getRun(id: string): Promise<Run>;
  cancelRun(id: string): Promise<Run>;
  getVerdicts(runId: string): Promise<Verdict[]>;
  listTables(runId: string): Promise<TableInfo[]>;
  getTablePage(runId: string, name: TableName, offset: number, limit: number): Promise<TablePage>;
  /** A link to the TSV download, not a fetch. */
  tableTsvUrl(runId: string, name: TableName): string;
  getRunRecord(runId: string): Promise<unknown>;
  subscribeRunEvents(
    runId: string,
    onEvent: (e: RunEvent) => void,
    onClosed: (reason: 'ENDED' | 'ERROR') => void,
    afterId?: number,
  ): Subscription;
}
