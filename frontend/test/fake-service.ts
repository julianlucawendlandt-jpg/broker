// FakeAnalysisService: the port in memory (spec 4.6, builder spec 4.4, discovery spec 10.1). It
// behaves like the API on TinyRibo, on the stored MPRA test adapter, on the discovery demo
// draft and on the Plan page's captured plans: fixtures are its responses, and a run, a validation or a discovery job advances only
// when a test calls `advance` or `advanceJob`.
import {
  ApiError,
  type AdapterInfo,
  type AnalysisService,
  type ApplyDiscovery,
  type AnalysisSettings,
  type CreateDraft,
  type RenameDraft,
  type Dataset,
  type DiscoveryModuleInfo,
  type DiscoveryRequest,
  type DiscoveryState,
  type DraftInfo,
  type JobEvent,
  type JobStatus,
  type OnClosed,
  type OnProgress,
  type PlanRequestBody,
  type PlanResponse,
  type Problem,
  type Run,
  type RunDetail,
  type RunEvent,
  type Snapshot,
  type Subscription,
  type TableInfo,
  type TableName,
  type TablePage,
  type UploadFile,
  type ValidationReport,
  type Verdict,
} from '../src/api/service';
import { selectionValid } from '../src/domain/discovery';
import { stableJson } from '../src/domain/settings';
import { PLAN_FIXTURES, plans } from './plan-fixtures';
import { builder, type DraftTexts } from './tiny-builder';
import { discovery } from './tiny-discovery';
import { copy, tiny } from './tiny-ribo';

export type Method = Exclude<
  keyof AnalysisService,
  'tableTsvUrl' | 'subscribeRunEvents' | 'adapterExportUrl' | 'subscribeJobEvents'
>;

interface Results {
  verdicts: Verdict[];
  tables: TableInfo[];
  pages: Partial<Record<string, TablePage>>;
  record: unknown;
}

interface Subscriber<E> {
  onEvent: (e: E) => void;
  onClosed: OnClosed;
}

/** A draft as the server holds it: its DTO, its editable files' texts, its last report. */
interface DraftState {
  info: DraftInfo;
  texts: Map<string, string>;
  report: ValidationReport | null;
  fastProblems: Problem[]; // what the next write returns in DraftInfo.problems
  runs: RunDetail[]; // its discovery runs, newest first
  beforeApply: string | null; // adapter.yaml before a run was applied: what clearing restores
}

/** A job: the draft and content it works on, its events sent and to come, what it ends with. */
interface Job {
  draftId: string;
  contentHash: string;
  status: JobStatus;
  sent: JobEvent[];
  pending: JobEvent[];
  end: { kind: 'validate'; report: ValidationReport } | { kind: 'discover'; run: RunDetail };
}

const BASE = '/api/v1';
const TERMINAL = new Set<Run['status']>(['SUCCEEDED', 'FAILED', 'CANCELLED']);
const NAME = /^[a-z][a-z0-9_]{1,40}$/; // the server's rules for a draft's name and version
const VERSION = /^\d+\.\d+\.\d+$/;
const SPEC_FILE = 'adapter.yaml';
const LOGIC_FILE = /^logic\/[A-Za-z0-9_][A-Za-z0-9_.-]*\.star$/;
const FIXTURE = 'fixture/';

export function problem(status: number, code: Problem['code'], detail: string): ApiError {
  return new ApiError({ status, code, title: code, detail, problems: [detail] });
}

export class FakeAnalysisService implements AnalysisService {
  /** Every port call (except the synchronous ones), in order. */
  readonly calls: { method: Method; args: unknown[] }[] = [];
  private readonly datasets = new Map<string, Dataset>();
  /** Committed snapshots, oldest first; a registered dataset's snapshot is always here. */
  private readonly snapshots = new Map<string, Snapshot>();
  private readonly runs = new Map<string, Run>();
  private readonly logs = new Map<string, RunEvent[]>(); // events sent so far
  private readonly pending = new Map<string, RunEvent[]>(); // events still to come
  private readonly results = new Map<string, Results>();
  private readonly subscribers = new Map<string, Set<Subscriber<RunEvent>>>();
  private readonly jobSubscribers = new Map<string, Set<Subscriber<JobEvent>>>();
  private readonly failures = new Map<Method, ApiError>();
  private readonly previews = new Map<string, unknown>([
    [stableJson({}), tiny.preview],
    [stableJson({ hypotheses: ['AUG'] }), tiny.previewAUG],
  ]);
  private readonly drafts = new Map<string, DraftState>();
  private readonly jobs = new Map<string, Job>();
  /** Published stored adapters, every version, with the texts each was published with. */
  private readonly stored: { info: AdapterInfo; texts: DraftTexts }[] = [];
  private nextLog: RunEvent[] = tiny.events;
  private nextJob = { events: builder.jobPassed, report: builder.reportPassed };
  private discoveryModules: DiscoveryModuleInfo[] = copy(discovery.modules);
  private nextDiscovery = { events: discovery.jobReview, run: discovery.runDetail };
  private readonly planAnswers = new Map<string, PlanResponse>(
    Object.values(PLAN_FIXTURES).map((p) => [stableJson(p.body), p.response]),
  );
  private serial = 100;
  private writes = 0;

  /** No datasets, no runs. */
  static empty(): FakeAnalysisService {
    return new FakeAnalysisService();
  }

  /** These datasets registered, no runs. */
  static withDatasets(...datasets: Dataset[]): FakeAnalysisService {
    const fake = new FakeAnalysisService();
    for (const ds of datasets) fake.keepDataset(ds);
    return fake;
  }

  /** TinyRibo registered, with its succeeded run (fixture ids). */
  static tinyRibo(): FakeAnalysisService {
    const fake = new FakeAnalysisService();
    fake.keepDataset(tiny.dataset);
    const run = copy(tiny.runFinished);
    fake.runs.set(run.id, run);
    fake.logs.set(run.id, copy(tiny.events));
    fake.results.set(run.id, FakeAnalysisService.tinyResults());
    return fake;
  }

  /** As tinyRibo, with one draft: the stored MPRA test adapter imported, not validated. */
  static tinyBuilder(): FakeAnalysisService {
    const fake = FakeAnalysisService.tinyRibo();
    fake.addDraft(builder.draft, builder.files);
    return fake;
  }

  /** As tinyRibo, with the discovery demo draft: its discovery data uploaded, no run. */
  static discoveryDemo(): FakeAnalysisService {
    const fake = FakeAnalysisService.tinyRibo();
    fake.addDraft(discovery.draftData, { [SPEC_FILE]: discovery.spec });
    return fake;
  }

  static tinyResults(): Results {
    return {
      verdicts: copy(tiny.verdicts),
      tables: copy(tiny.tables),
      pages: copy(tiny.pages),
      record: copy(tiny.record),
    };
  }

  get finishedRunId(): string {
    return tiny.runFinished.id;
  }

  // --- Test controls --------------------------------------------------------------------------

  /** The next call of `method` rejects with this error. */
  failNext(method: Method, error: ApiError | Problem): void {
    this.failures.set(method, error instanceof ApiError ? error : new ApiError(error));
  }

  /** The event log the next created run will replay (default: the TinyRibo success log). */
  scriptNextRun(events: RunEvent[]): void {
    this.nextLog = events;
  }

  /** Send the next `n` events of a run, updating it as the service would. */
  advance(runId: string, n: number): void {
    const pending = this.pending.get(runId) ?? [];
    for (const event of pending.splice(0, n)) this.emit(runId, event);
  }

  /** Close every subscription of a run or a job with ERROR, as a failed connection would. */
  failStream(id: string): void {
    for (const s of this.subscribers.get(id) ?? []) s.onClosed('ERROR');
    for (const s of this.jobSubscribers.get(id) ?? []) s.onClosed('ERROR');
    this.subscribers.delete(id);
    this.jobSubscribers.delete(id);
  }

  setTable(runId: string, page: TablePage): void {
    const results = this.results.get(runId);
    if (results === undefined) throw new Error(`run ${runId} has no results`);
    results.pages[page.name] = page;
    results.tables = results.tables.map((t) =>
      t.name === page.name ? { ...t, n_rows: page.rows.length } : t,
    );
  }

  setPreview(settings: AnalysisSettings, preview: unknown): void {
    this.previews.set(stableJson(settings), preview);
  }

  /** Add a draft: a fixture DraftInfo and the texts of its editable files. */
  addDraft(info: DraftInfo, texts: DraftTexts): void {
    this.drafts.set(info.id, {
      info: copy(info),
      texts: new Map(Object.entries(texts)),
      report: null,
      fastProblems: copy(info.problems),
      runs: [],
      beforeApply: null,
    });
  }

  /** Add a published stored adapter version, as published from a draft with `texts`. */
  addStored(info: AdapterInfo, texts: DraftTexts = builder.files): void {
    this.stored.push({ info: copy(info), texts: { ...texts } });
  }

  /** What the next writes of the draft return in DraftInfo.problems (its fast checks). */
  setFastProblems(draftId: string, problems: Problem[]): void {
    this.draftState(draftId).fastProblems = copy(problems);
  }

  /** The events and the report of the next validation job (default: the passing MPRA log). */
  scriptNextJob(events: JobEvent[], report: ValidationReport): void {
    this.nextJob = { events, report };
  }

  /** The discovery modules the service offers (default: the test doubles). */
  setDiscoveryModules(modules: DiscoveryModuleInfo[]): void {
    this.discoveryModules = copy(modules);
  }

  /**
   * The run the next discovery job makes (default: the demo's review run of test_fixed) and its
   * events (default: the demo's, with the run's id); it joins the draft's runs once it succeeds.
   */
  scriptDiscoveryRun(run: RunDetail, events: JobEvent[] = discovery.jobReview): void {
    const withId = events.map((e) =>
      e.type === 'stage.finished' && e.data.run_id
        ? { ...e, data: { ...e.data, run_id: run.run_id } }
        : e,
    );
    this.nextDiscovery = { events: withId, run };
  }

  /** The draft's data stages changed: every run and the applied one are stale. */
  makeDiscoveryStale(draftId: string): void {
    const draft = this.draftState(draftId);
    for (const run of draft.runs) run.stale = true;
    if (draft.info.discovery !== null) draft.info.discovery.stale = true;
  }

  /** Send the next `n` events of a job; the terminal status stores its report with the draft. */
  advanceJob(jobId: string, n: number): void {
    const job = this.job(jobId);
    for (const event of job.pending.splice(0, n)) this.emitJob(jobId, job, event);
  }

  get openSubscriptions(): number {
    const sets = [...this.subscribers.values(), ...this.jobSubscribers.values()];
    return sets.reduce((n, s) => n + s.size, 0);
  }

  callsOf(method: Method): unknown[][] {
    return this.calls.filter((c) => c.method === method).map((c) => c.args);
  }

  // --- The port -------------------------------------------------------------------------------

  async health() {
    this.enter('health');
    return copy(tiny.health);
  }

  /** The built-in adapters and the latest version of every stored one, by name. */
  async listAdapters() {
    this.enter('listAdapters');
    const names = [...new Set(this.stored.map((s) => s.info.name))];
    const latest = names.map((name) => this.versionsOf(name).at(-1) as AdapterInfo);
    return copy([...tiny.adapters, ...latest].sort((a, b) => a.name.localeCompare(b.name)));
  }

  async registerDataset(snapshotId: string) {
    this.enter('registerDataset', snapshotId);
    return this.addDataset(this.snapshot(snapshotId));
  }

  async uploadDataset(files: UploadFile[], onProgress?: OnProgress) {
    this.enter('uploadDataset', files);
    receive(files, onProgress);
    const id = this.newId('ds_'); // first: the new dataset's id is the next one, as for a register
    return this.addDataset(this.addSnapshot(this.newId('snap_')), id);
  }

  async listDatasets() {
    this.enter('listDatasets');
    return [...this.datasets.values()].map((d) => this.view(d));
  }

  async getDataset(id: string) {
    this.enter('getDataset', id);
    return this.view(this.dataset(id));
  }

  async deleteDataset(id: string) {
    this.enter('deleteDataset', id);
    this.dataset(id);
    const runs = [...this.runs.values()].filter((r) => r.dataset === id);
    const active = runs.filter((r) => !TERMINAL.has(r.status)).map((r) => r.id);
    if (active.length > 0) {
      throw problem(409, 'CONFLICT', `dataset '${id}' has active runs: ${active.join(', ')}`);
    }
    for (const r of runs) this.runs.delete(r.id);
    this.datasets.delete(id);
  }

  /** Newest first. */
  async listSnapshots() {
    this.enter('listSnapshots');
    return copy([...this.snapshots.values()].reverse());
  }

  async deleteSnapshot(id: string) {
    this.enter('deleteSnapshot', id);
    this.snapshot(id);
    const user = [...this.datasets.values()].find((d) => d.snapshot.id === id);
    if (user !== undefined) {
      throw problem(409, 'SNAPSHOT_IN_USE', `snapshot '${id}' is used by dataset ${user.id}`);
    }
    this.snapshots.delete(id);
  }

  async previewSpecs(datasetId: string, settings: AnalysisSettings) {
    this.enter('previewSpecs', datasetId, settings);
    this.dataset(datasetId);
    return copy((this.previews.get(stableJson(settings)) ?? tiny.preview) as typeof tiny.preview);
  }

  async createRun(datasetId: string, settings: AnalysisSettings = {}) {
    this.enter('createRun', datasetId, settings);
    const ds = this.dataset(datasetId);
    const run: Run = {
      ...copy(tiny.runCreated),
      id: this.newId('run_'),
      dataset: datasetId,
      settings: { ...ds.manifest_analysis, ...settings },
    };
    this.runs.set(run.id, run);
    this.logs.set(run.id, []);
    this.pending.set(run.id, copy(this.nextLog));
    return copy(run);
  }

  async listRuns(datasetId?: string) {
    this.enter('listRuns', datasetId);
    return [...this.runs.values()]
      .filter((r) => datasetId === undefined || r.dataset === datasetId)
      .map((r) => copy(r));
  }

  async getRun(id: string) {
    this.enter('getRun', id);
    return copy(this.run(id));
  }

  async cancelRun(id: string) {
    this.enter('cancelRun', id);
    const run = this.run(id);
    if (TERMINAL.has(run.status)) throw problem(409, 'CONFLICT', `run '${id}' is ${run.status}`);
    this.pending.set(id, []);
    const log = this.logs.get(id) ?? [];
    this.emit(id, { id: log.length + 1, type: 'run.status', data: { status: 'CANCELLED' } });
    return copy(this.run(id));
  }

  async getVerdicts(runId: string) {
    this.enter('getVerdicts', runId);
    return copy(this.resultsOf(runId).verdicts);
  }

  async listTables(runId: string) {
    this.enter('listTables', runId);
    return copy(this.resultsOf(runId).tables);
  }

  async getTablePage(runId: string, name: TableName, offset: number, limit: number) {
    this.enter('getTablePage', runId, name, offset, limit);
    const page = this.resultsOf(runId).pages[name];
    if (page === undefined) throw problem(404, 'NOT_FOUND', `no table '${name}'`);
    return { ...copy(page), rows: page.rows.slice(offset, offset + limit), offset, limit };
  }

  tableTsvUrl(runId: string, name: TableName): string {
    return `${BASE}/runs/${encodeURIComponent(runId)}/tables/${name}.tsv`;
  }

  async getRunRecord(runId: string) {
    this.enter('getRunRecord', runId);
    return copy(this.resultsOf(runId).record);
  }

  subscribeRunEvents(
    runId: string,
    onEvent: (e: RunEvent) => void,
    onClosed: OnClosed,
    afterId = 0,
  ): Subscription {
    const run = this.runs.get(runId);
    const log = this.logs.get(runId) ?? [];
    return subscribe(this.subscribers, runId, run?.status, log, onEvent, onClosed, afterId);
  }

  // --- The port: adapter builder --------------------------------------------------------------

  async getAdapter(name: string) {
    this.enter('getAdapter', name);
    return copy(this.versionsOf(name).at(-1) as AdapterInfo);
  }

  async listAdapterVersions(name: string) {
    this.enter('listAdapterVersions', name);
    return copy(this.versionsOf(name));
  }

  async deleteAdapter(name: string, version: string) {
    this.enter('deleteAdapter', name, version);
    if (tiny.adapters.some((a) => a.name === name)) {
      throw problem(409, 'CONFLICT', `'${name}' is a built-in adapter`);
    }
    const index = this.stored.findIndex((s) => s.info.name === name && s.info.version === version);
    if (index < 0) throw problem(404, 'NOT_FOUND', `no stored adapter ${name} ${version}`);
    const used = [...this.datasets.values()]
      .filter((d) => d.adapter.name === name && d.adapter.version === version)
      .map((d) => d.id);
    if (used.length > 0) {
      const detail = `${name} ${version} is used by registered datasets: ${used.join(', ')}`;
      throw problem(409, 'CONFLICT', detail);
    }
    this.stored.splice(index, 1);
  }

  adapterExportUrl(name: string, version: string): string {
    return `${BASE}/adapters/${encodeURIComponent(name)}/${encodeURIComponent(version)}/export`;
  }

  /** The zip is not read: every import gives the stored MPRA test adapter's draft. */
  async importAdapter(zip: Blob, onProgress?: OnProgress) {
    this.enter('importAdapter', zip);
    onProgress?.(zip.size, zip.size);
    return this.newDraft(builder.draft, builder.files);
  }

  async listDrafts() {
    this.enter('listDrafts');
    return [...this.drafts.values()].map((d) => copy(d.info));
  }

  async createDraft(request: CreateDraft) {
    this.enter('createDraft', request);
    const { name, version, base } = request;
    this.checkFree(name, version);
    if (base === null || base === undefined) {
      const texts = renamed(builder.draftNewFiles, builder.draftNew, name, version);
      return this.newDraft({ ...builder.draftNew, name, version }, texts);
    }
    const source = this.stored.find(
      (s) => s.info.name === base.name && s.info.version === base.version,
    );
    if (source === undefined) {
      throw problem(404, 'NOT_FOUND', `no stored adapter ${base.name} ${base.version}`);
    }
    const texts = renamed(source.texts, source.info, name, version);
    return this.newDraft({ ...builder.draft, name, version, base: copy(base) }, texts);
  }

  /** SPEC_INVALID for a malformed name or version; ADAPTER_EXISTS for a built-in name or a
   * published (name, version). */
  private checkFree(name: string, version: string): void {
    const problems = [
      ...(NAME.test(name) ? [] : [`name '${name}' does not match ${NAME.source}`]),
      ...(VERSION.test(version) ? [] : [`version '${version}' is not X.Y.Z`]),
    ];
    if (problems.length > 0) throw invalid(problems);
    if (tiny.adapters.some((a) => a.name === name)) {
      throw problem(409, 'ADAPTER_EXISTS', `adapter ${name} (built-in) already exists`);
    }
    if (this.stored.some((s) => s.info.name === name && s.info.version === version)) {
      throw problem(409, 'ADAPTER_EXISTS', `adapter ${name} ${version} already exists`);
    }
  }

  async renameDraft(id: string, request: RenameDraft) {
    this.enter('renameDraft', id, request);
    const draft = this.draftState(id);
    this.checkFree(request.name, request.version);
    const texts = renamed(
      Object.fromEntries(draft.texts),
      draft.info,
      request.name,
      request.version,
    );
    draft.texts = new Map(Object.entries(texts));
    draft.info = { ...draft.info, name: request.name, version: request.version };
    return this.written(draft);
  }

  async getDraft(id: string) {
    this.enter('getDraft', id);
    return copy(this.draftState(id).info);
  }

  async deleteDraft(id: string) {
    this.enter('deleteDraft', id);
    const job = this.draftState(id).info.active_job;
    if (job !== null) {
      throw problem(409, 'CONFLICT', `draft '${id}' has a running job '${job.job_id}'`);
    }
    this.drafts.delete(id);
  }

  async getDraftFile(id: string, path: string) {
    this.enter('getDraftFile', id, path);
    const text = this.draftState(id).texts.get(path);
    if (text === undefined) throw problem(404, 'NOT_FOUND', `draft ${id} has no file '${path}'`);
    return { path, text };
  }

  async putDraftFile(id: string, path: string, text: string) {
    this.enter('putDraftFile', id, path, text);
    const draft = this.draftState(id);
    editable(path);
    draft.texts.set(path, text);
    return this.written(draft);
  }

  async deleteDraftFile(id: string, path: string) {
    this.enter('deleteDraftFile', id, path);
    const draft = this.draftState(id);
    editable(path);
    if (path === SPEC_FILE) throw invalid([`${SPEC_FILE} cannot be deleted`]);
    if (!draft.texts.delete(path)) {
      throw problem(404, 'NOT_FOUND', `draft ${id} has no file '${path}'`);
    }
    return this.written(draft);
  }

  async uploadFixture(id: string, files: UploadFile[], onProgress?: OnProgress) {
    this.enter('uploadFixture', id, files);
    const draft = this.draftState(id);
    receive(files, onProgress);
    const kept = draft.info.files.filter((f) => !f.path.startsWith(FIXTURE));
    const fixture = files.map((f) => ({ path: `${FIXTURE}${f.path}`, size: f.file.size }));
    draft.info.files = [...kept, ...fixture];
    return this.written(draft);
  }

  /** Starts the scripted job: its first event (job.status RUNNING) is sent at once. */
  async validateDraft(id: string) {
    this.enter('validateDraft', id);
    const draft = this.draftState(id);
    const busy = draft.info.active_job;
    if (busy !== null) {
      throw problem(409, 'CONFLICT', `draft '${id}' has a running job '${busy.job_id}'`);
    }
    const end = { kind: 'validate' as const, report: copy(this.nextJob.report) };
    return this.startJob(draft, id, this.nextJob.events, end);
  }

  async getValidation(id: string) {
    this.enter('getValidation', id);
    const report = this.draftState(id).report;
    if (report === null) throw problem(409, 'CONFLICT', `draft '${id}' has never been validated`);
    return copy(report);
  }

  /** The fixture preview (its first `nUnits` units) for its feature; SPEC_INVALID otherwise. */
  async previewFeature(id: string, feature: string, nUnits: number) {
    this.enter('previewFeature', id, feature, nUnits);
    this.draftState(id);
    if (feature !== builder.preview.feature) throw new ApiError(builder.problemPreview);
    const preview = copy(builder.preview);
    return { ...preview, units: preview.units.slice(0, nUnits) };
  }

  async publishDraft(id: string) {
    this.enter('publishDraft', id);
    const { info, texts } = this.draftState(id);
    const last = info.last_validation;
    if (last === null || !last.ok || last.content_hash !== info.content_hash) {
      const why =
        last === null
          ? 'it has never been validated'
          : last.ok
            ? 'it changed after its last validation'
            : 'its last validation failed';
      throw problem(409, 'DRAFT_NOT_VALIDATED', `draft ${id} cannot be published: ${why}`);
    }
    if (this.stored.some((s) => s.info.name === info.name && s.info.version === info.version)) {
      throw problem(409, 'ADAPTER_EXISTS', `adapter ${info.name} ${info.version} already exists`);
    }
    const published = { ...copy(builder.published), name: info.name, version: info.version };
    this.addStored(published, Object.fromEntries(texts));
    return copy(published);
  }

  // --- The port: feature discovery ------------------------------------------------------------

  async listDiscoveryModules() {
    this.enter('listDiscoveryModules');
    return copy(this.discoveryModules);
  }

  async putDiscoveryData(id: string, files: UploadFile[], onProgress?: OnProgress) {
    this.enter('putDiscoveryData', id, files);
    const draft = this.idle(id);
    receive(files, onProgress);
    const bytes = files.reduce((n, f) => n + f.file.size, 0);
    draft.info.discovery_data = { sha256: `sha_${this.serial}`, n_files: files.length, bytes };
    return copy(draft.info);
  }

  async deleteDiscoveryData(id: string) {
    this.enter('deleteDiscoveryData', id);
    const draft = this.idle(id);
    draft.info.discovery_data = null;
    return copy(draft.info);
  }

  /** Starts the scripted discovery job: its first event (job.status RUNNING) is sent at once. */
  async startDiscovery(id: string, request: DiscoveryRequest) {
    this.enter('startDiscovery', id, request);
    const draft = this.idle(id);
    const info = this.discoveryModules.find((m) => m.name === request.module);
    if (info === undefined) {
      throw problem(404, 'DISCOVERY_MODULE_UNKNOWN', `no discovery module '${request.module}'`);
    }
    const scheme = request.scheme.type;
    if (scheme === 'insample' || !info.allowed_schemes.includes(scheme)) {
      throw problem(422, 'SCHEME_NOT_ALLOWED', `${info.name} cannot run the scheme ${scheme}`);
    }
    if (draft.info.discovery_data === null) {
      throw problem(409, 'DISCOVERY_DATA_MISSING', `draft '${id}' has no discovery data`);
    }
    const end = { kind: 'discover' as const, run: copy(this.nextDiscovery.run) };
    return this.startJob(draft, id, this.nextDiscovery.events, end);
  }

  async getDiscovery(id: string): Promise<DiscoveryState> {
    this.enter('getDiscovery', id);
    const { info, runs } = this.draftState(id);
    return copy({
      data: info.discovery_data,
      applied: info.discovery,
      runs: runs.map((r) => ({
        run_id: r.run_id,
        module: r.module,
        stop: r.consumption.stop,
        consumption: r.consumption,
        n_candidates: r.candidates.filter((c) => c.status !== 'DROPPED').length,
        n_strong: r.candidates.filter((c) => c.status === 'STRONG').length,
        applied: r.applied,
        stale: r.stale,
      })),
    });
  }

  async getDiscoveryRun(id: string, runId: string) {
    this.enter('getDiscoveryRun', id, runId);
    return copy(this.runOf(this.draftState(id), runId));
  }

  /**
   * Applies a run's selection as the server decides it (selectionValid); adapter.yaml becomes
   * the demo's text with every STRONG candidate of its run applied, whatever the selection.
   */
  async applyDiscoveryRun(id: string, runId: string, body: ApplyDiscovery) {
    this.enter('applyDiscoveryRun', id, runId, body);
    const draft = this.idle(id);
    const run = this.runOf(draft, runId);
    if (run.stale) throw problem(409, 'RUN_STALE', `run '${runId}' read data stages that changed`);
    const check = selectionValid(run.candidates, body.selection);
    if (!check.ok) throw problem(422, 'CANDIDATE_UNKNOWN', check.reason);
    draft.beforeApply ??= draft.texts.get(SPEC_FILE) ?? '';
    draft.texts.set(SPEC_FILE, discovery.filesApplied[SPEC_FILE] ?? '');
    for (const r of draft.runs) r.applied = r.run_id === runId;
    draft.info.discovery = { run: runId, applied_keys: check.keys, stale: false };
    return this.written(draft);
  }

  async clearDiscovery(id: string) {
    this.enter('clearDiscovery', id);
    const draft = this.idle(id);
    if (draft.beforeApply !== null) draft.texts.set(SPEC_FILE, draft.beforeApply);
    draft.beforeApply = null;
    for (const r of draft.runs) r.applied = false;
    draft.info.discovery = null;
    return this.written(draft);
  }

  subscribeJobEvents(
    jobId: string,
    onEvent: (e: JobEvent) => void,
    onClosed: OnClosed,
    afterId = 0,
  ): Subscription {
    const job = this.jobs.get(jobId);
    const sent = job?.sent ?? [];
    return subscribe(this.jobSubscribers, jobId, job?.status, sent, onEvent, onClosed, afterId);
  }

  // --- Experiment planning --------------------------------------------------------------------

  async listPlanPresets() {
    this.enter('listPlanPresets');
    return copy(plans.presets);
  }

  /**
   * The captured answer to a captured body (the PLAN_INVALID one rejects with its problem); any
   * other body gets the default plan's answer. The signal is recorded with the call.
   */
  async createPlan(body: PlanRequestBody, signal?: AbortSignal) {
    this.enter('createPlan', body, signal);
    const key = stableJson(body);
    if (key === stableJson(plans.problemInvalid.body)) {
      throw new ApiError(copy(plans.problemInvalid.problem));
    }
    return copy(this.planAnswers.get(key) ?? plans.defaults.response);
  }

  /** The answer the next requests with `body` get. */
  setPlan(body: PlanRequestBody, response: PlanResponse): void {
    this.planAnswers.set(stableJson(body), copy(response));
  }

  // --- Internals ------------------------------------------------------------------------------

  private enter(method: Method, ...args: unknown[]): void {
    this.calls.push({ method, args });
    const failure = this.failures.get(method);
    if (failure !== undefined) {
      this.failures.delete(method);
      throw failure;
    }
  }

  private newId(prefix: 'ds_' | 'run_' | 'draft_' | 'job_' | 'snap_'): string {
    this.serial += 1;
    return `${prefix}${String(this.serial).padStart(12, '0')}`;
  }

  /** A TinyRibo dataset built from `snap`. */
  private addDataset(snap: Snapshot, id = this.newId('ds_')) {
    const ds: Dataset = {
      ...copy(tiny.dataset),
      id,
      snapshot: { id: snap.id, origin: snap.origin, label: snap.label },
      label: snap.label,
    };
    this.datasets.set(id, ds);
    return this.view(ds);
  }

  /** The dataset registered, with its snapshot committed. */
  private keepDataset(ds: Dataset): void {
    this.datasets.set(ds.id, copy(ds));
    if (!this.snapshots.has(ds.snapshot.id)) this.addSnapshot(ds.snapshot.id, ds.snapshot.label);
  }

  /** A committed snapshot of the TinyRibo files. */
  private addSnapshot(id: string, label: string | null = null): Snapshot {
    const snap: Snapshot = {
      id,
      status: 'COMMITTED',
      origin: 'UPLOAD',
      label,
      source: null,
      pull_id: null,
      parent_id: null,
      manifest_dataset: tiny.dataset.dataset_id,
      manifest_adapter: tiny.dataset.adapter.name,
      n_files: 7,
      total_bytes: 1612,
      created_at: tiny.dataset.created_at,
      committed_at: tiny.dataset.created_at,
      expires_at: null,
      error: null,
      warnings: [],
    };
    this.snapshots.set(id, snap);
    return snap;
  }

  private snapshot(id: string): Snapshot {
    const snap = this.snapshots.get(id);
    if (snap === undefined) throw problem(404, 'NOT_FOUND', `no snapshot '${id}'`);
    return snap;
  }

  /** The dataset as the API returns it: with its current run count and latest run. */
  private view(ds: Dataset): Dataset {
    const runs = [...this.runs.values()].filter((r) => r.dataset === ds.id);
    const latest = runs.at(-1);
    return {
      ...copy(ds),
      n_runs: runs.length,
      latest_run: latest === undefined ? null : { id: latest.id, status: latest.status },
    };
  }

  private dataset(id: string): Dataset {
    const ds = this.datasets.get(id);
    if (ds === undefined) throw problem(404, 'NOT_FOUND', `no dataset '${id}'`);
    return ds;
  }

  private run(id: string): Run {
    const run = this.runs.get(id);
    if (run === undefined) throw problem(404, 'NOT_FOUND', `no run '${id}'`);
    return run;
  }

  private resultsOf(runId: string): Results {
    const run = this.run(runId);
    const results = this.results.get(runId);
    if (run.status !== 'SUCCEEDED' || results === undefined) {
      throw problem(409, 'RUN_NOT_FINISHED', `run '${runId}' is ${run.status}`);
    }
    return results;
  }

  /** The versions of an adapter: a built-in's one, or every published stored version. */
  private versionsOf(name: string): AdapterInfo[] {
    const builtin = tiny.adapters.find((a) => a.name === name);
    if (builtin !== undefined) return [builtin];
    const versions = this.stored.filter((s) => s.info.name === name).map((s) => s.info);
    if (versions.length === 0) throw problem(404, 'NOT_FOUND', `no adapter '${name}'`);
    return versions;
  }

  private draftState(id: string): DraftState {
    const draft = this.drafts.get(id);
    if (draft === undefined) throw problem(404, 'NOT_FOUND', `no draft '${id}'`);
    return draft;
  }

  /** The draft, refused with JOB_ACTIVE while a job runs on it (the discovery endpoints). */
  private idle(id: string): DraftState {
    const draft = this.draftState(id);
    const busy = draft.info.active_job;
    if (busy !== null) {
      throw problem(409, 'JOB_ACTIVE', `draft '${id}' has a running job '${busy.job_id}'`);
    }
    return draft;
  }

  private runOf(draft: DraftState, runId: string): RunDetail {
    const run = draft.runs.find((r) => r.run_id === runId);
    if (run === undefined) throw problem(404, 'RUN_NOT_FOUND', `no run '${runId}'`);
    return run;
  }

  /** A new job of the draft with these events to come; its first event is sent at once. */
  private startJob(draft: DraftState, draftId: string, events: JobEvent[], end: Job['end']) {
    const jobId = this.newId('job_');
    this.jobs.set(jobId, {
      draftId,
      contentHash: draft.info.content_hash,
      status: 'QUEUED',
      sent: [],
      pending: copy(events),
      end,
    });
    const ref = { job_id: jobId, kind: end.kind };
    draft.info.active_job = ref;
    this.advanceJob(jobId, 1);
    return copy(ref);
  }

  private job(id: string): Job {
    const job = this.jobs.get(id);
    if (job === undefined) throw new Error(`no job ${id}`);
    return job;
  }

  /** A new draft like `template` (a fixture DraftInfo) holding `texts`. */
  private newDraft(template: DraftInfo, texts: DraftTexts): DraftInfo {
    const id = this.newId('draft_');
    this.addDraft({ ...copy(template), id, last_validation: null, active_job: null }, texts);
    return this.written(this.draftState(id));
  }

  /** After a write: the files and their sizes, a new content hash, the fast checks. */
  private written(draft: DraftState): DraftInfo {
    const fixture = draft.info.files.filter((f) => f.path.startsWith(FIXTURE));
    const editables = [...draft.texts].map(([path, text]) => ({
      path,
      size: new TextEncoder().encode(text).length,
    }));
    this.writes += 1;
    draft.info = {
      ...draft.info,
      files: [...editables, ...fixture].sort((a, b) => a.path.localeCompare(b.path)),
      content_hash: `hash_${this.writes}`,
      problems: copy(draft.fastProblems),
    };
    return copy(draft.info);
  }

  /** Apply a job event (as the service's builder jobs do) and send it. */
  private emitJob(jobId: string, job: Job, event: JobEvent): void {
    if (event.type === 'job.status') job.status = event.data.status;
    const ended = event.type === 'job.status' && TERMINAL.has(event.data.status);
    const draft = this.drafts.get(job.draftId);
    if (ended && draft !== undefined) {
      draft.info.active_job = null;
      const { end } = job;
      if (end.kind === 'validate') {
        draft.report = { ...end.report, content_hash: job.contentHash };
        draft.info.last_validation = {
          job_id: jobId,
          content_hash: job.contentHash,
          ok: draft.report.ok,
          finished_at: builder.draftValidated.last_validation?.finished_at ?? '',
        };
      } else if (job.status === 'SUCCEEDED') {
        const run = { ...end.run, applied: false, stale: false };
        draft.runs = [run, ...draft.runs.filter((r) => r.run_id !== run.run_id)];
      }
    }
    job.sent.push(event);
    const subscribers = this.jobSubscribers.get(jobId) ?? new Set<Subscriber<JobEvent>>();
    for (const s of subscribers) s.onEvent(copy(event));
    if (ended) {
      for (const s of subscribers) s.onClosed('ENDED');
      this.jobSubscribers.delete(jobId);
    }
  }

  /** Apply an event to its run (as the service's job manager does) and send it. */
  private emit(runId: string, event: RunEvent): void {
    const run = this.run(runId);
    const progress = run.progress;
    switch (event.type) {
      case 'run.status':
        run.status = event.data.status;
        if (event.data.status === 'RUNNING') run.started_at = tiny.runFinished.started_at;
        if (TERMINAL.has(event.data.status)) run.finished_at = tiny.runFinished.finished_at;
        if (event.data.status === 'SUCCEEDED') {
          this.results.set(runId, FakeAnalysisService.tinyResults());
        }
        break;
      case 'task.finished':
        progress.tasks_done = (progress.tasks_done ?? 0) + 1;
        break;
      case 'spec.finished':
        progress.specs_done = (progress.specs_done ?? 0) + 1;
        break;
      case 'run.error':
        run.error = event.data;
        break;
    }
    this.logs.get(runId)?.push(event);
    const subscribers = this.subscribers.get(runId) ?? new Set<Subscriber<RunEvent>>();
    for (const s of subscribers) s.onEvent(copy(event));
    if (event.type === 'run.status' && TERMINAL.has(event.data.status)) {
      for (const s of subscribers) s.onClosed('ENDED');
      this.subscribers.delete(runId);
    }
  }
}

/**
 * A subscription to stream `id`: the events sent so far after `afterId`, then the live ones.
 * Closed with ENDED at once after a terminal status, with ERROR when there is no such stream.
 */
function subscribe<E extends { id: number }>(
  subscribers: Map<string, Set<Subscriber<E>>>,
  id: string,
  status: Run['status'] | undefined,
  sent: readonly E[],
  onEvent: (e: E) => void,
  onClosed: OnClosed,
  afterId: number,
): Subscription {
  if (status === undefined) {
    onClosed('ERROR');
    return { close: () => undefined };
  }
  for (const e of sent) if (e.id > afterId) onEvent(copy(e));
  if (TERMINAL.has(status)) {
    onClosed('ENDED');
    return { close: () => undefined };
  }
  const subscriber = { onEvent, onClosed };
  const set = subscribers.get(id) ?? new Set<Subscriber<E>>();
  set.add(subscriber);
  subscribers.set(id, set);
  return { close: () => set.delete(subscriber) };
}

/** Check an upload as the server does (manifest.toml at its root); report its bytes sent. */
function receive(files: UploadFile[], onProgress?: OnProgress): void {
  if (!files.some((f) => f.path === 'manifest.toml')) {
    throw problem(422, 'UPLOAD_INVALID', 'no manifest.toml at the root of the upload');
  }
  const total = files.reduce((n, f) => n + f.file.size, 0);
  onProgress?.(total, total);
}

function invalid(problems: string[]): ApiError {
  return new ApiError({
    status: 422,
    code: 'SPEC_INVALID',
    title: 'Invalid adapter definition',
    detail: problems.join('; '),
    problems,
  });
}

/** Refuse what the server refuses: only adapter.yaml and logic/<name>.star are editable. */
function editable(path: string): void {
  if (path !== SPEC_FILE && !LOGIC_FILE.test(path)) {
    throw invalid([`'${path}': only ${SPEC_FILE} and logic/<name>.star can be written`]);
  }
}

/** `texts` of the adapter `from` with adapter.yaml's name and version lines rewritten. */
function renamed(
  texts: DraftTexts,
  from: { name: string; version: string },
  name: string,
  version: string,
): DraftTexts {
  const spec = (texts[SPEC_FILE] ?? '')
    .replace(`\nname: ${from.name}\n`, `\nname: ${name}\n`)
    .replace(`\nversion: ${from.version}\n`, `\nversion: ${version}\n`);
  return { ...texts, [SPEC_FILE]: spec };
}
