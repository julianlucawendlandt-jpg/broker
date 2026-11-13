// HttpAnalysisService: the port over the generated client (spec section 4.4).
import { openRunEvents, type EventSourceFactory } from './events';
import * as sdk from './generated';
import { createClient, type Client } from './generated/client';
import { toApiError } from './problem';
import type {
  AdapterInfo,
  AnalysisService,
  AnalysisSettings,
  Dataset,
  Health,
  Run,
  RunEvent,
  SpecPreview,
  Subscription,
  TableInfo,
  TableName,
  TablePage,
  UploadFile,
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

function parseBody(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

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

  registerDataset(manifestPath: string) {
    return unwrap<Dataset>(
      sdk.registerDataset({ client: this.client, body: { manifest_path: manifestPath } }),
    );
  }

  /**
   * One multipart `files` part per file, the filename its relative path. Sent with
   * XMLHttpRequest, the one browser API that reports upload progress: `onProgress(sent,
   * total)` in request-body bytes, and a last call with sent === total once the server
   * answered 201.
   */
  uploadDataset(files: UploadFile[], onProgress?: (sent: number, total: number) => void) {
    return new Promise<Dataset>((resolve, reject) => {
      const form = new FormData();
      for (const { path, file } of files) form.append('files', file, path);
      let total = files.reduce((sum, { file }) => sum + file.size, 0);
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${this.base}/datasets/upload`);
      xhr.upload.onprogress = (e) => {
        if (!e.lengthComputable) return;
        total = e.total;
        onProgress?.(e.loaded, e.total);
      };
      xhr.onload = () => {
        const body = parseBody(xhr.responseText);
        if (xhr.status === 201) {
          onProgress?.(total, total);
          // The 201 body is the Dataset DTO of the contract.
          resolve(body as Dataset);
        } else {
          reject(toApiError(body, xhr.status));
        }
      };
      xhr.onerror = () => reject(toApiError(new TypeError('the upload could not be sent')));
      xhr.send(form);
    });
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
    return `${this.base}/runs/${encodeURIComponent(runId)}/tables/${name}.tsv`;
  }

  getRunRecord(runId: string): Promise<unknown> {
    return unwrap<unknown>(sdk.getRecord({ client: this.client, path: { run_id: runId } }));
  }

  subscribeRunEvents(
    runId: string,
    onEvent: (e: RunEvent) => void,
    onClosed: (reason: 'ENDED' | 'ERROR') => void,
    afterId?: number,
  ): Subscription {
    const url = `${this.base}/runs/${encodeURIComponent(runId)}/events`;
    return openRunEvents(url, onEvent, onClosed, afterId, this.openEvents);
  }
}
