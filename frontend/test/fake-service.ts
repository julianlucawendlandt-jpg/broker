// FakeAnalysisService: the port in memory (spec 4.6). It behaves like the API on TinyRibo:
// fixtures are its responses, a run advances only when a test calls `advance`.
import {
  ApiError,
  type AnalysisService,
  type AnalysisSettings,
  type Dataset,
  type Problem,
  type Run,
  type RunEvent,
  type Subscription,
  type TableInfo,
  type TableName,
  type TablePage,
  type UploadFile,
  type Verdict,
} from '../src/api/service';
import { stableJson } from '../src/domain/settings';
import { copy, tiny } from './tiny-ribo';

export type Method = Exclude<keyof AnalysisService, 'tableTsvUrl' | 'subscribeRunEvents'>;

interface Results {
  verdicts: Verdict[];
  tables: TableInfo[];
  pages: Partial<Record<string, TablePage>>;
  record: unknown;
}

interface Subscriber {
  onEvent: (e: RunEvent) => void;
  onClosed: (reason: 'ENDED' | 'ERROR') => void;
}

const BASE = '/api/v1';
const TERMINAL = new Set<Run['status']>(['SUCCEEDED', 'FAILED', 'CANCELLED']);

export function problem(status: number, code: Problem['code'], detail: string): ApiError {
  return new ApiError({ status, code, title: code, detail, problems: [detail] });
}

export class FakeAnalysisService implements AnalysisService {
  /** Every port call (except the two synchronous ones), in order. */
  readonly calls: { method: Method; args: unknown[] }[] = [];
  private readonly datasets = new Map<string, Dataset>();
  private readonly runs = new Map<string, Run>();
  private readonly logs = new Map<string, RunEvent[]>(); // events sent so far
  private readonly pending = new Map<string, RunEvent[]>(); // events still to come
  private readonly results = new Map<string, Results>();
  private readonly subscribers = new Map<string, Set<Subscriber>>();
  private readonly failures = new Map<Method, ApiError>();
  private readonly previews = new Map<string, unknown>([
    [stableJson({}), tiny.preview],
    [stableJson({ hypotheses: ['AUG'] }), tiny.previewAUG],
  ]);
  private nextLog: RunEvent[] = tiny.events;
  private serial = 100;

  /** No datasets, no runs. */
  static empty(): FakeAnalysisService {
    return new FakeAnalysisService();
  }

  /** These datasets registered, no runs. */
  static withDatasets(...datasets: Dataset[]): FakeAnalysisService {
    const fake = new FakeAnalysisService();
    for (const ds of datasets) fake.datasets.set(ds.id, copy(ds));
    return fake;
  }

  /** TinyRibo registered, with its succeeded run (fixture ids). */
  static tinyRibo(): FakeAnalysisService {
    const fake = new FakeAnalysisService();
    fake.datasets.set(tiny.dataset.id, copy(tiny.dataset));
    const run = copy(tiny.runFinished);
    fake.runs.set(run.id, run);
    fake.logs.set(run.id, copy(tiny.events));
    fake.results.set(run.id, FakeAnalysisService.tinyResults());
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

  /** Close every subscription of a run with ERROR, as a failed connection would. */
  failStream(runId: string): void {
    for (const s of this.subscribers.get(runId) ?? []) s.onClosed('ERROR');
    this.subscribers.delete(runId);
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

  get openSubscriptions(): number {
    return [...this.subscribers.values()].reduce((n, s) => n + s.size, 0);
  }

  callsOf(method: Method): unknown[][] {
    return this.calls.filter((c) => c.method === method).map((c) => c.args);
  }

  // --- The port -------------------------------------------------------------------------------

  async health() {
    this.enter('health');
    return copy(tiny.health);
  }

  async listAdapters() {
    this.enter('listAdapters');
    return copy(tiny.adapters);
  }

  async registerDataset(manifestPath: string) {
    this.enter('registerDataset', manifestPath);
    return this.addDataset('PATH', manifestPath);
  }

  async uploadDataset(files: UploadFile[], onProgress?: (sent: number, total: number) => void) {
    this.enter('uploadDataset', files);
    if (!files.some((f) => f.path === 'manifest.toml')) {
      throw problem(422, 'UPLOAD_INVALID', 'no manifest.toml at the root of the upload');
    }
    const total = files.reduce((n, f) => n + f.file.size, 0);
    onProgress?.(total, total);
    const id = this.newId('ds_');
    return this.addDataset('UPLOAD', `/workspace/uploads/${id}/manifest.toml`, id);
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
    onClosed: (reason: 'ENDED' | 'ERROR') => void,
    afterId = 0,
  ): Subscription {
    const run = this.runs.get(runId);
    if (run === undefined) {
      onClosed('ERROR');
      return { close: () => undefined };
    }
    for (const e of this.logs.get(runId) ?? []) if (e.id > afterId) onEvent(copy(e));
    if (TERMINAL.has(run.status)) {
      onClosed('ENDED');
      return { close: () => undefined };
    }
    const subscriber = { onEvent, onClosed };
    const set = this.subscribers.get(runId) ?? new Set<Subscriber>();
    set.add(subscriber);
    this.subscribers.set(runId, set);
    return { close: () => set.delete(subscriber) };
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

  private newId(prefix: 'ds_' | 'run_'): string {
    this.serial += 1;
    return `${prefix}${String(this.serial).padStart(12, '0')}`;
  }

  private addDataset(source: Dataset['source'], manifestPath: string, id = this.newId('ds_')) {
    const ds: Dataset = {
      ...copy(tiny.dataset),
      id,
      source,
      manifest_path: manifestPath,
    };
    this.datasets.set(id, ds);
    return this.view(ds);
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
    const subscribers = this.subscribers.get(runId) ?? new Set<Subscriber>();
    for (const s of subscribers) s.onEvent(copy(event));
    if (event.type === 'run.status' && TERMINAL.has(event.data.status)) {
      for (const s of subscribers) s.onClosed('ENDED');
      this.subscribers.delete(runId);
    }
  }
}
