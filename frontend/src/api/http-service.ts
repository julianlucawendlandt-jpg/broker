// HttpAnalysisService: the port over the generated client (spec section 4.4, builder spec 4.2).
import { openJobEvents, openRunEvents, type EventSourceFactory } from './events';
import * as sdk from './generated';
import { createClient, type Client } from './generated/client';
import { sendMultipart } from './multipart';
import { toApiError } from './problem';
import type {
  AdapterInfo,
  AnalysisService,
  AnalysisSettings,
  ApplyDiscovery,
  CreateDraft,
  Dataset,
  DiscoveryModuleInfo,
  DiscoveryRequest,
  DiscoveryState,
  DraftInfo,
  FeaturePreview,
  FileContent,
  Health,
  JobEvent,
  JobRef,
  OnClosed,
  OnProgress,
  PlanRequestBody,
  PlanResponse,
  PresetInfo,
  RenameDraft,
  Run,
  RunDetail,
  RunEvent,
  Snapshot,
  SpecPreview,
  Subscription,
  TableInfo,
  TableName,
  TablePage,
  UploadFile,
  ValidationReport,
  Verdict,
} from './service';

/** The path prefix of every operation in openapi.json (the generated URLs include it). */
export const API_PREFIX = '/api/v1';

// A generated call's result. The client never yields an undefined error (it falls back to {}).
type Outcome<T> = (
  { data: T; error: undefined } | { data: undefined; error: NonNullable<unknown> }
) & {
  response?: Response;
};

/** The DTO of a generated call, or the ApiError for whatever it failed with. */
async function unwrap<T>(pending: Promise<Outcome<T>>): Promise<T> {
  let outcome: Outcome<T>;
  try {
    outcome = await pending;
  } catch (error) {
    throw toApiError(error);
  }
  if (outcome.error !== undefined) throw toApiError(outcome.error, outcome.response?.status);
  return outcome.data;
}

const enc = encodeURIComponent;

/** One `field` part per file, named by its relative path. */
const filesParts = (files: UploadFile[]) =>
  files.map(({ path, file }) => ({ field: 'files', filename: path, file }));

export class HttpAnalysisService implements AnalysisService {
  private readonly base: string;
  private readonly client: Client;

  /**
   * `baseUrl` is the API base ending in /api/v1, absolute or relative to the page
   * (VITE_API_BASE_URL). `openEvents` opens the browser EventSource (tests pass a mock).
   */
  constructor(
    baseUrl: string,
    fetchImpl: typeof fetch = (input, init) => globalThis.fetch(input, init),
    private readonly openEvents?: EventSourceFactory,
  ) {
    this.base = baseUrl.replace(/\/+$/, '');
    if (!this.base.endsWith(API_PREFIX)) {
      throw new Error(`the API base URL must end in ${API_PREFIX}: ${baseUrl}`);
    }
    const origin = this.base.slice(0, -API_PREFIX.length);
    this.client = createClient({ baseUrl: origin, fetch: fetchImpl });
  }

  health() {
    return unwrap<Health>(sdk.health({ client: this.client }));
  }

  listAdapters() {
    return unwrap<AdapterInfo[]>(sdk.listAdapters({ client: this.client }));
  }

  registerDataset(snapshotId: string) {
    return unwrap<Dataset>(
      sdk.registerDataset({ client: this.client, body: { snapshot_id: snapshotId } }),
    );
  }

  /**
   * One multipart `files` part per file, the filename its relative path; `onProgress` as for
   * sendMultipart. The 201 body is the Dataset DTO of the contract.
   */
  async uploadDataset(files: UploadFile[], onProgress?: OnProgress) {
    const url = `${this.base}/datasets/upload`;
    return (await sendMultipart('POST', url, filesParts(files), onProgress)) as Dataset;
  }

  listDatasets() {
    return unwrap<Dataset[]>(sdk.listDatasets({ client: this.client }));
  }

  getDataset(id: string) {
    return unwrap<Dataset>(sdk.getDataset({ client: this.client, path: { dataset_id: id } }));
  }

  async deleteDataset(id: string) {
    await unwrap<unknown>(sdk.deleteDataset({ client: this.client, path: { dataset_id: id } }));
  }

  listSnapshots() {
    return unwrap<Snapshot[]>(
      sdk.listSnapshots({ client: this.client, query: { status: 'COMMITTED' } }),
    );
  }

  async deleteSnapshot(id: string) {
    await unwrap<unknown>(sdk.deleteSnapshot({ client: this.client, path: { snapshot_id: id } }));
  }

  previewSpecs(datasetId: string, settings: AnalysisSettings) {
    return unwrap<SpecPreview>(
      sdk.previewSpecs({ client: this.client, path: { dataset_id: datasetId }, body: settings }),
    );
  }

  createRun(datasetId: string, settings?: AnalysisSettings) {
    return unwrap<Run>(
      sdk.createRun({ client: this.client, body: { dataset: datasetId, settings } }),
    );
  }

  listRuns(datasetId?: string) {
    const query = datasetId === undefined ? undefined : { dataset: datasetId };
    return unwrap<Run[]>(sdk.listRuns({ client: this.client, query }));
  }

  getRun(id: string) {
    return unwrap<Run>(sdk.getRun({ client: this.client, path: { run_id: id } }));
  }

  cancelRun(id: string) {
    return unwrap<Run>(sdk.cancelRun({ client: this.client, path: { run_id: id } }));
  }

  getVerdicts(runId: string) {
    return unwrap<Verdict[]>(sdk.getVerdicts({ client: this.client, path: { run_id: runId } }));
  }

  listTables(runId: string) {
    return unwrap<TableInfo[]>(sdk.listTables({ client: this.client, path: { run_id: runId } }));
  }

  getTablePage(runId: string, name: TableName, offset: number, limit: number) {
    return unwrap<TablePage>(
      sdk.getTable({
        client: this.client,
        path: { run_id: runId, name },
        query: { offset, limit },
      }),
    );
  }

  tableTsvUrl(runId: string, name: TableName) {
    return `${this.base}/runs/${enc(runId)}/tables/${name}.tsv`;
  }

  getRunRecord(runId: string): Promise<unknown> {
    return unwrap<unknown>(sdk.getRecord({ client: this.client, path: { run_id: runId } }));
  }

  subscribeRunEvents(
    runId: string,
    onEvent: (e: RunEvent) => void,
    onClosed: OnClosed,
    afterId?: number,
  ): Subscription {
    const url = `${this.base}/runs/${enc(runId)}/events`;
    return openRunEvents(url, onEvent, onClosed, afterId, this.openEvents);
  }

  // --- Adapter builder (builder spec 4.2) -------------------------------------------------------

  getAdapter(name: string) {
    return unwrap<AdapterInfo>(sdk.getAdapter({ client: this.client, path: { name } }));
  }

  listAdapterVersions(name: string) {
    return unwrap<AdapterInfo[]>(sdk.listVersions({ client: this.client, path: { name } }));
  }

  async deleteAdapter(name: string, version: string) {
    await unwrap<unknown>(sdk.deleteAdapter({ client: this.client, path: { name, version } }));
  }

  adapterExportUrl(name: string, version: string) {
    return `${this.base}/adapters/${enc(name)}/${enc(version)}/export`;
  }

  /** One multipart `file` part; the 201 body is the new draft's DraftInfo. */
  async importAdapter(zip: Blob, onProgress?: OnProgress) {
    const parts = [{ field: 'file', filename: 'adapter.zip', file: zip }];
    const url = `${this.base}/adapters/import`;
    return (await sendMultipart('POST', url, parts, onProgress)) as DraftInfo;
  }

  listDrafts() {
    return unwrap<DraftInfo[]>(sdk.listDrafts({ client: this.client }));
  }

  createDraft(request: CreateDraft) {
    return unwrap<DraftInfo>(sdk.createDraft({ client: this.client, body: request }));
  }

  getDraft(id: string) {
    return unwrap<DraftInfo>(sdk.getDraft({ client: this.client, path: { draft_id: id } }));
  }

  renameDraft(id: string, request: RenameDraft) {
    return unwrap<DraftInfo>(
      sdk.renameDraft({ client: this.client, path: { draft_id: id }, body: request }),
    );
  }

  async deleteDraft(id: string) {
    await unwrap<unknown>(sdk.deleteDraft({ client: this.client, path: { draft_id: id } }));
  }

  // `path` is one path parameter: the client sends logic/a.star as logic%2Fa.star (BA-3).
  getDraftFile(id: string, path: string) {
    return unwrap<FileContent>(
      sdk.getDraftFile({ client: this.client, path: { draft_id: id, path } }),
    );
  }

  putDraftFile(id: string, path: string, text: string) {
    return unwrap<DraftInfo>(
      sdk.putDraftFile({ client: this.client, path: { draft_id: id, path }, body: { text } }),
    );
  }

  deleteDraftFile(id: string, path: string) {
    return unwrap<DraftInfo>(
      sdk.deleteDraftFile({ client: this.client, path: { draft_id: id, path } }),
    );
  }

  /** One multipart `files` part per file, named by its path relative to the fixture folder. */
  async uploadFixture(id: string, files: UploadFile[], onProgress?: OnProgress) {
    const url = `${this.base}/adapter-drafts/${enc(id)}/fixture`;
    return (await sendMultipart('POST', url, filesParts(files), onProgress)) as DraftInfo;
  }

  validateDraft(id: string) {
    return unwrap<JobRef>(sdk.validateDraft({ client: this.client, path: { draft_id: id } }));
  }

  getValidation(id: string) {
    return unwrap<ValidationReport>(
      sdk.getValidation({ client: this.client, path: { draft_id: id } }),
    );
  }

  previewFeature(id: string, feature: string, nUnits: number) {
    return unwrap<FeaturePreview>(
      sdk.previewFeature({
        client: this.client,
        path: { draft_id: id },
        body: { feature, n_units: nUnits },
      }),
    );
  }

  publishDraft(id: string) {
    return unwrap<AdapterInfo>(sdk.publishDraft({ client: this.client, path: { draft_id: id } }));
  }

  // --- Feature discovery ----------------------------------------------------------------------

  listDiscoveryModules() {
    return unwrap<DiscoveryModuleInfo[]>(sdk.listDiscoveryModules({ client: this.client }));
  }

  /** One multipart `files` part per file, named by its path relative to the data folder. */
  async putDiscoveryData(id: string, files: UploadFile[], onProgress?: OnProgress) {
    const url = `${this.base}/adapter-drafts/${enc(id)}/discovery-data`;
    return (await sendMultipart('PUT', url, filesParts(files), onProgress)) as DraftInfo;
  }

  deleteDiscoveryData(id: string) {
    return unwrap<DraftInfo>(
      sdk.deleteDiscoveryData({ client: this.client, path: { draft_id: id } }),
    );
  }

  startDiscovery(id: string, request: DiscoveryRequest) {
    return unwrap<JobRef>(
      sdk.discoverDraft({ client: this.client, path: { draft_id: id }, body: request }),
    );
  }

  getDiscovery(id: string) {
    return unwrap<DiscoveryState>(
      sdk.getDiscovery({ client: this.client, path: { draft_id: id } }),
    );
  }

  getDiscoveryRun(id: string, runId: string) {
    return unwrap<RunDetail>(
      sdk.getDiscoveryRun({ client: this.client, path: { draft_id: id, run_id: runId } }),
    );
  }

  applyDiscoveryRun(id: string, runId: string, body: ApplyDiscovery) {
    return unwrap<DraftInfo>(
      sdk.applyDiscoveryRun({
        client: this.client,
        path: { draft_id: id, run_id: runId },
        body,
      }),
    );
  }

  clearDiscovery(id: string) {
    return unwrap<DraftInfo>(sdk.clearDiscovery({ client: this.client, path: { draft_id: id } }));
  }

  subscribeJobEvents(
    jobId: string,
    onEvent: (e: JobEvent) => void,
    onClosed: OnClosed,
    afterId?: number,
  ): Subscription {
    const url = `${this.base}/jobs/${enc(jobId)}/events`;
    return openJobEvents(url, onEvent, onClosed, afterId, this.openEvents);
  }

  // --- Experiment planning --------------------------------------------------------------------

  listPlanPresets() {
    return unwrap<PresetInfo[]>(sdk.listPlanPresets({ client: this.client }));
  }

  createPlan(body: PlanRequestBody, signal?: AbortSignal) {
    return unwrap<PlanResponse>(sdk.createPlan({ client: this.client, body, signal }));
  }
}
