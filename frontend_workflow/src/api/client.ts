// A small typed client over the service's REST API (/api/v1). The types come from the
// generated contract (npm run api:gen); only the calls this app needs are wrapped.
import type {
  AnalysisSettings,
  CreateSource,
  Dataset,
  FeatureSelection,
  FeaturesPreview,
  FeaturesUsed,
  Job,
  JobRef,
  LearnedFeatureInfo,
  LearnedSetInfo,
  Problem,
  Pull,
  Run,
  Snapshot,
  Source,
  SpecPreview,
  StepDiscoveryRequest,
  TablePage,
  Verdict,
} from './generated/types.gen';

export type {
  AnalysisSettings,
  CreateSource,
  Dataset,
  FeatureSelection,
  FeaturesPreview,
  FeaturesUsed,
  Job,
  JobRef,
  LearnedFeatureInfo,
  LearnedSetInfo,
  Pull,
  Run,
  Snapshot,
  Source,
  SpecPreview,
  StepDiscoveryRequest,
  TablePage,
  Verdict,
};

export const API = '/api/v1';

/** An error answer of the service (RFC 9457 problem), or a failed connection. */
export class ApiError extends Error {
  readonly status: number;
  readonly problems: string[];
  /** The problem's code (e.g. LINEAGE_CHANGED); null without a problem body. */
  readonly code: string | null;

  constructor(message: string, status: number, problems: string[] = [], code: string | null = null) {
    super(message);
    this.status = status;
    this.problems = problems;
    this.code = code;
  }
}

function problemOf(body: unknown, status: number): ApiError {
  if (body && typeof body === 'object' && 'detail' in body) {
    const p = body as Partial<Problem>;
    return new ApiError(
      String(p.detail ?? p.title ?? 'request failed'),
      status,
      p.problems ?? [],
      p.code ?? null,
    );
  }
  return new ApiError(typeof body === 'string' && body ? body : `HTTP ${status}`, status);
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API + path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError('The analysis service cannot be reached. Is it running?', 0);
  }
  const text = await response.text();
  let parsed: unknown = text;
  try {
    parsed = text ? JSON.parse(text) : undefined;
  } catch {
    /* not JSON: keep the text */
  }
  if (!response.ok) throw problemOf(parsed, response.status);
  return parsed as T;
}

export const api = {
  datasets: () => request<Dataset[]>('GET', '/datasets'),
  dataset: (id: string) => request<Dataset>('GET', `/datasets/${encodeURIComponent(id)}`),
  /** Register a committed snapshot (after a restart of the service, normally a cache hit). */
  register: (snapshotId: string) =>
    request<Dataset>('POST', '/datasets', { snapshot_id: snapshotId }),
  deleteDataset: (id: string) =>
    request<void>('DELETE', `/datasets/${encodeURIComponent(id)}`),
  /** The committed snapshots (stored data), newest first. */
  snapshots: () => request<Snapshot[]>('GET', '/snapshots?status=COMMITTED'),
  /** Delete stored data; refused (409) while a dataset is built from it. */
  deleteSnapshot: (id: string) =>
    request<void>('DELETE', `/snapshots/${encodeURIComponent(id)}`),
  /** Saved API connections, by name. The secret is never returned (`has_secret`). */
  sources: () => request<Source[]>('GET', '/sources'),
  createSource: (body: CreateSource) => request<Source>('POST', '/sources', body),
  /** Replace the stored secret (the API key). */
  setSecret: (id: string, secret: string) =>
    request<Source>('PATCH', `/sources/${encodeURIComponent(id)}`, { secret }),
  /** The source and its pulls; the data it pulled stay stored. */
  deleteSource: (id: string) => request<void>('DELETE', `/sources/${encodeURIComponent(id)}`),
  /** Start a pull; `newLineage` starts again without the runs pulled so far. */
  startPull: (sourceId: string, newLineage = false) =>
    request<Pull>('POST', `/sources/${encodeURIComponent(sourceId)}/pulls`, {
      new_lineage: newLineage,
    }),
  /** The source's pulls, newest first. */
  pulls: (sourceId: string) =>
    request<Pull[]>('GET', `/sources/${encodeURIComponent(sourceId)}/pulls`),
  /** The specs a run would have; `features` names the learned sets to build with. */
  preview: (id: string, settings: AnalysisSettings, features?: FeatureSelection) =>
    request<SpecPreview>('POST', `/datasets/${encodeURIComponent(id)}/preview`, {
      ...settings,
      ...(features ? { features } : {}),
    }),
  /** The markers (catalog) and held-back runs (exclusions) of a selection; outcome-blind. */
  featuresPreview: (id: string, features?: FeatureSelection) =>
    request<FeaturesPreview>(
      'POST',
      `/datasets/${encodeURIComponent(id)}/features/preview`,
      features ? { features } : {},
    ),
  /** Learned sets of an adapter: step patterns found by discovery, with the runs they used. */
  learnedSets: (adapter: string) =>
    request<LearnedSetInfo[]>('GET', `/learned-sets?adapter=${encodeURIComponent(adapter)}`),
  /** Start finding step patterns on the dataset (a job; its result names the learned set). */
  stepDiscovery: (id: string, body: StepDiscoveryRequest) =>
    request<JobRef>('POST', `/datasets/${encodeURIComponent(id)}/step-discovery`, body),
  job: (id: string) => request<Job>('GET', `/jobs/${encodeURIComponent(id)}`),
  runs: (dataset?: string) =>
    request<Run[]>('GET', dataset ? `/runs?dataset=${encodeURIComponent(dataset)}` : '/runs'),
  run: (id: string) => request<Run>('GET', `/runs/${encodeURIComponent(id)}`),
  createRun: (dataset: string, settings: AnalysisSettings, features?: FeatureSelection) =>
    request<Run>('POST', '/runs', { dataset, settings, ...(features ? { features } : {}) }),
  cancelRun: (id: string) => request<Run>('POST', `/runs/${encodeURIComponent(id)}/cancel`),
  verdicts: (id: string) => request<Verdict[]>('GET', `/runs/${encodeURIComponent(id)}/verdicts`),
  record: (id: string) =>
    request<Record<string, unknown>>('GET', `/runs/${encodeURIComponent(id)}/record`),
  table: (id: string, name: string) =>
    request<TablePage>('GET', `/runs/${encodeURIComponent(id)}/tables/${name}?limit=5000`),
};

export interface UploadPart {
  path: string; // relative to the folder, "/"-separated, manifest.toml at the root
  file: Blob;
}

/** Upload a dataset folder as multipart (field "files", each named by its relative path). */
export function uploadFolder(
  parts: UploadPart[],
  onProgress?: (sent: number, total: number) => void,
): Promise<Dataset> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const { path, file } of parts) form.append('files', file, path);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API}/datasets/upload`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(e.loaded, e.total);
    };
    xhr.onload = () => {
      let body: unknown = xhr.responseText;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* keep the text */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as Dataset);
      else reject(problemOf(body, xhr.status));
    };
    xhr.onerror = () => reject(new ApiError('The upload could not be sent.', 0));
    xhr.send(form);
  });
}

/** A number of the contract (which may arrive as "Infinity" or "NaN"), or null. */
export function real(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined) return null;
  if (typeof v === 'number') return v;
  if (v === 'Infinity') return Infinity;
  if (v === '-Infinity') return -Infinity;
  if (v === 'NaN') return NaN;
  const n = Number(v);
  return Number.isNaN(n) ? null : n;
}

/** The rows of a table page as records keyed by column. */
export function records(page: TablePage): Record<string, string>[] {
  return page.rows.map((row) =>
    Object.fromEntries(page.columns.map((c, i) => [c, row[i] ?? ''])),
  );
}

/** Follow a pull's progress messages (`pull.progress` events) until it ends; returns a
 *  function that stops listening. */
export function followPull(pullId: string, onMessage: (message: string) => void): () => void {
  const source = new EventSource(`${API}/pulls/${encodeURIComponent(pullId)}/events`);
  source.addEventListener('pull.progress', (e) => {
    try {
      onMessage(String((JSON.parse((e as MessageEvent<string>).data) as { message: string }).message));
    } catch {
      /* not a progress event of this contract: ignore it */
    }
  });
  source.addEventListener('pull.status', (e) => {
    const { status } = JSON.parse((e as MessageEvent<string>).data) as { status: string };
    if (status === 'SUCCEEDED' || status === 'FAILED') source.close();
  });
  source.onerror = () => source.close(); // the status poll still reports the end
  return () => source.close();
}
