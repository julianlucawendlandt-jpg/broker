// The port: the only view of the backend the app has (spec section 4.2; the adapter builder's
// part: builder spec section 4.1). Types are the generated DTOs, re-exported under stable
// names; nothing here is hand-written API shape.
import type {
  AnalysisSettings,
  CreateDraft,
  CreateLearnedSet,
  RenameDraft,
  Dataset,
  DiscoveryModuleInfo,
  DiscoveryRequest,
  DraftInfo,
  EventCheckFinished,
  EventJobError,
  EventJobStatus,
  EventRunError,
  EventRunStatus,
  EventSpecFinished,
  EventStageFinished,
  EventTaskFinished,
  Evidence,
  FeaturePreview,
  FileContent,
  FeatureSpecInfo,
  Health,
  Job,
  JobRef,
  LearnedSetInfo,
  PlanRequestBody,
  PlanResponse,
  PresetInfo,
  Problem,
  Run,
  RunDetail,
  RunSummary,
  SchemeRequest,
  SelectAllStrong,
  SelectKeys,
  SelectTopN,
  Snapshot,
  SpecPreview,
  StageInfo,
  StoredAdapterInfo,
  TableInfo,
  TablePage,
  ValidationReport,
  Verdict,
  Warning,
} from './generated';

/** GET /adapters and /adapters/{name}: built-in and stored adapters (adapter builder spec,
 * AB-22 in docs/ADAPTER_BUILDER_SPEC_CHANGES.md); the app reads only the AdapterInfo part. */
export type AdapterInfo = StoredAdapterInfo;

export type {
  AdapterRef,
  AnalysisSettings,
  AppliedDiscovery,
  CandidateRow,
  CatalogEntry,
  CheckInfo,
  CreateDraft,
  CreateLearnedSet,
  RenameDraft,
  Consumption,
  Dataset,
  DatasetSummary,
  DiscoveryModuleInfo,
  DiscoveryOverlap,
  DiscoveryRequest,
  Distribution,
  DraftInfo,
  DropInfo,
  EventCheckFinished,
  EventJobError,
  EventJobStatus,
  EventRunError,
  EventRunStatus,
  EventSpecFinished,
  EventStageFinished,
  EventTaskFinished,
  Evidence,
  FeaturePreview,
  FeatureSpecInfo,
  FeatureSpecRef,
  FeatureSummary,
  FileContent,
  FileInfo,
  Health,
  HypothesisInfo,
  Job,
  JobRef,
  LearnedFeatureInfo,
  LearnedSetInfo,
  Modifier,
  ModuleRef,
  ParamInfo,
  PlanAssumption,
  PlanDesign,
  PlanRequestBody,
  PlanResponse,
  PlanSummary,
  PresetInfo,
  PreviewUnit,
  Problem,
  QcInfo,
  ReadsInfo,
  ReplicateInfo,
  Run,
  RunDetail,
  RunRef,
  RunStep,
  RunSummary,
  SchemeRequest,
  SelectAllStrong,
  SelectKeys,
  SelectTopN,
  SettingInfo,
  SkipReason,
  Snapshot,
  SnapshotRef,
  SourceLocation,
  SpecInfo,
  SpecPreview,
  StageInfo,
  StrengthSpec,
  TableInfo,
  TablePage,
  ValidationReport,
  ValidationSummary,
  Verdict,
  VerdictLabel,
  Warning,
} from './generated';
export { ApiError, isCode, toApiError } from './problem';

export type RunStatus = Run['status'];
export type TaskStatus = EventTaskFinished['status'];
export type ProblemCode = Problem['code'];

export type JobStatus = EventJobStatus['status'];
export type Stage = StageInfo['stage']; // 'spec' | 'logic' | 'build' | 'conformance'
export type StageResult = StageInfo['status']; // 'OK' | 'FAILED' | 'SKIPPED'
export type WarningCode = Warning['code'];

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

export type JobEvent =
  | { id: number; type: 'job.status'; data: EventJobStatus }
  | { id: number; type: 'stage.finished'; data: EventStageFinished }
  | { id: number; type: 'check.finished'; data: EventCheckFinished }
  | { id: number; type: 'job.error'; data: EventJobError };
export type JobEventType = JobEvent['type'];

export interface Subscription {
  close(): void;
}

export interface UploadFile {
  path: string; // relative to the chosen folder, "/"-separated
  file: Blob;
}

export type OnProgress = (sent: number, total: number) => void;
export type OnClosed = (reason: 'ENDED' | 'ERROR') => void;

/** The adapter builder's part of the port (builder spec section 4.1). */
export interface BuilderService {
  getAdapter(name: string): Promise<AdapterInfo>;
  listAdapterVersions(name: string): Promise<AdapterInfo[]>;
  deleteAdapter(name: string, version: string): Promise<void>;
  /** A link to the zip download, not a fetch. */
  adapterExportUrl(name: string, version: string): string;
  importAdapter(zip: Blob, onProgress?: OnProgress): Promise<DraftInfo>;

  listDrafts(): Promise<DraftInfo[]>;
  createDraft(request: CreateDraft): Promise<DraftInfo>;
  getDraft(id: string): Promise<DraftInfo>;
  /** Another name and version: the server rewrites them in adapter.yaml. */
  renameDraft(id: string, request: RenameDraft): Promise<DraftInfo>;
  deleteDraft(id: string): Promise<void>;
  /** `path` is relative to the draft ("logic/features.star"). */
  getDraftFile(id: string, path: string): Promise<FileContent>;
  putDraftFile(id: string, path: string, text: string): Promise<DraftInfo>;
  deleteDraftFile(id: string, path: string): Promise<DraftInfo>;
  uploadFixture(id: string, files: UploadFile[], onProgress?: OnProgress): Promise<DraftInfo>;
  validateDraft(id: string): Promise<JobRef>;
  /** The latest finished validation; 409 CONFLICT while the draft has none. */
  getValidation(id: string): Promise<ValidationReport>;
  previewFeature(id: string, feature: string, nUnits: number): Promise<FeaturePreview>;
  publishDraft(id: string): Promise<AdapterInfo>;
  subscribeJobEvents(
    jobId: string,
    onEvent: (e: JobEvent) => void,
    onClosed: OnClosed,
    afterId?: number,
  ): Subscription;
}

export type SchemeType = SchemeRequest['type'];
export type Selection = SelectKeys | SelectTopN | SelectAllStrong;

/**
 * Feature discovery on a registered dataset (docs/DISCOVERY_SPEC_CHANGES.md; DS-24 in
 * docs/DATA_SPEC_CHANGES.md): a run's selection becomes a learned set, which a dataset build
 * names (learned_sets); nothing is written into an adapter. A discovery job is followed with
 * `subscribeJobEvents` and read with `getJob`.
 */
export interface DiscoveryService {
  listDiscoveryModules(): Promise<DiscoveryModuleInfo[]>;
  /** 409 JOB_ACTIVE while a job runs on the dataset. */
  startDiscovery(request: DiscoveryRequest): Promise<JobRef>;
  getJob(jobId: string): Promise<Job>;
  /** The runs on the dataset's data (its manifest fingerprint), newest first. */
  listDiscoveryRuns(datasetId: string): Promise<RunSummary[]>;
  getDiscoveryRun(runId: string): Promise<RunDetail>;
  createLearnedSet(runId: string, body: CreateLearnedSet): Promise<LearnedSetInfo>;
  /** A published feature spec (the adapter's default features and their catalog). */
  getFeatureSpec(name: string, version?: string | null): Promise<FeatureSpecInfo>;
}

/**
 * Experiment planning (docs/PLANNING_SPEC_CHANGES.md; the Plan page: G in
 * docs/FRONTEND_SPEC_CHANGES.md). A plan is answered in the request; nothing is stored.
 */
export interface PlanningService {
  listPlanPresets(): Promise<PresetInfo[]>;
  /** `signal` aborts the request (a newer plan replaces it); the call then rejects. */
  createPlan(body: PlanRequestBody, signal?: AbortSignal): Promise<PlanResponse>;
}

/** Every method resolves with the DTO or rejects with an ApiError; nothing else is thrown. */
export interface AnalysisService extends BuilderService, DiscoveryService, PlanningService {
  health(): Promise<Health>;
  listAdapters(): Promise<AdapterInfo[]>;
  /** Registers a committed snapshot: after a restart, normally a build-cache hit. */
  registerDataset(snapshotId: string): Promise<Dataset>;
  /** A snapshot of the files, committed and registered in one call. */
  uploadDataset(files: UploadFile[], onProgress?: OnProgress): Promise<Dataset>;
  listDatasets(): Promise<Dataset[]>;
  getDataset(id: string): Promise<Dataset>;
  /** Removes the registration and its runs; the snapshot stays (deleteSnapshot). */
  deleteDataset(id: string): Promise<void>;
  /** The committed snapshots, newest first: what can be registered. */
  listSnapshots(): Promise<Snapshot[]>;
  /** Deletes the stored files; 409 SNAPSHOT_IN_USE while a dataset is built from them. */
  deleteSnapshot(id: string): Promise<void>;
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
    onClosed: OnClosed,
    afterId?: number,
  ): Subscription;
}
