// MSW handlers that serve API spec section 6 from a FakeAnalysisService, so HttpAnalysisService
// is tested against the same in-memory backend as the screens (CL-03).
import { http, HttpResponse, type HttpResponseResolver, type JsonBodyType } from 'msw';

import {
  toApiError,
  type AnalysisSettings,
  type ApplyDiscovery,
  type CreateDraft,
  type RenameDraft,
  type DiscoveryRequest,
  type PlanRequestBody,
  type TableName,
} from '../../src/api/service';
import type { FakeAnalysisService } from '../fake-service';

export const ORIGIN = 'http://service.test';
export const BASE = `${ORIGIN}/api/v1`;

/** The response for a port call: its DTO, or the Problem of the ApiError it rejected with. */
async function respond(work: () => Promise<unknown>, status = 200): Promise<Response> {
  try {
    const body = await work();
    // The fake returns DTOs (JSON values); getRunRecord's is typed unknown by the port.
    return status === 204
      ? new HttpResponse(null, { status })
      : HttpResponse.json(body as JsonBodyType, { status });
  } catch (error) {
    const e = toApiError(error);
    const problem = {
      type: 'about:blank',
      title: e.title,
      status: e.status,
      code: e.code,
      detail: e.detail ?? '',
      problems: e.problems,
      location: e.location,
    };
    return HttpResponse.json(problem, { status: e.status });
  }
}

async function json<T>(request: Request): Promise<T> {
  return (await request.json()) as T;
}

const param = (value: string | readonly string[] | undefined): string => String(value);

/** The files of a multipart body's `field` parts, named by their filenames. */
async function filesOf(request: Request, field: string) {
  const form = await request.formData();
  return form
    .getAll(field)
    .filter((f): f is File => f instanceof File)
    .map((file) => ({ path: file.name, file }));
}

export function handlers(fake: FakeAnalysisService) {
  const get = (path: string, resolver: HttpResponseResolver) =>
    http.get(`${BASE}${path}`, resolver);
  const post = (path: string, resolver: HttpResponseResolver) =>
    http.post(`${BASE}${path}`, resolver);
  return [
    get('/health', () => respond(() => fake.health())),
    get('/adapters', () => respond(() => fake.listAdapters())),
    post('/datasets', async ({ request }) => {
      const body = await json<{ snapshot_id: string }>(request);
      return respond(() => fake.registerDataset(body.snapshot_id), 201);
    }),
    post('/datasets/upload', async ({ request }) => {
      const files = await filesOf(request, 'files');
      return respond(() => fake.uploadDataset(files), 201);
    }),
    get('/datasets', () => respond(() => fake.listDatasets())),
    get('/datasets/:id', ({ params }) => respond(() => fake.getDataset(param(params.id)))),
    http.delete(`${BASE}/datasets/:id`, ({ params }) =>
      respond(() => fake.deleteDataset(param(params.id)), 204),
    ),
    get('/snapshots', () => respond(() => fake.listSnapshots())),
    http.delete(`${BASE}/snapshots/:id`, ({ params }) =>
      respond(() => fake.deleteSnapshot(param(params.id)), 204),
    ),
    post('/datasets/:id/preview', async ({ params, request }) => {
      const settings = await json<AnalysisSettings>(request);
      return respond(() => fake.previewSpecs(param(params.id), settings));
    }),
    post('/runs', async ({ request }) => {
      const body = await json<{ dataset: string; settings?: AnalysisSettings }>(request);
      return respond(() => fake.createRun(body.dataset, body.settings), 202);
    }),
    get('/runs', ({ request }) => {
      const dataset = new URL(request.url).searchParams.get('dataset') ?? undefined;
      return respond(() => fake.listRuns(dataset));
    }),
    get('/runs/:id', ({ params }) => respond(() => fake.getRun(param(params.id)))),
    post('/runs/:id/cancel', ({ params }) => respond(() => fake.cancelRun(param(params.id)))),
    get('/runs/:id/verdicts', ({ params }) => respond(() => fake.getVerdicts(param(params.id)))),
    get('/runs/:id/tables', ({ params }) => respond(() => fake.listTables(param(params.id)))),
    get('/runs/:id/tables/:name', ({ params, request }) => {
      const query = new URL(request.url).searchParams;
      const name = param(params.name) as TableName;
      const offset = Number(query.get('offset') ?? 0);
      const limit = Number(query.get('limit') ?? 500);
      return respond(() => fake.getTablePage(param(params.id), name, offset, limit));
    }),
    get('/runs/:id/record', ({ params }) => respond(() => fake.getRunRecord(param(params.id)))),
    get('/plan-presets', () => respond(() => fake.listPlanPresets())),
    post('/plans', async ({ request }) => {
      const body = await json<PlanRequestBody>(request);
      return respond(() => fake.createPlan(body));
    }),
    ...builderHandlers(fake),
  ];
}

/** Builder spec section 2. A draft file's path arrives as one percent-encoded segment. */
function builderHandlers(fake: FakeAnalysisService) {
  const draft = `${BASE}/adapter-drafts/:id`;
  const file = `${draft}/files/:path`;
  const ids = (params: Record<string, string | readonly string[] | undefined>) => ({
    id: param(params.id),
    path: param(params.path),
  });
  return [
    http.post(`${BASE}/adapters/import`, async ({ request }) => {
      const [zip] = await filesOf(request, 'file');
      return respond(() => fake.importAdapter(zip?.file ?? new Blob()), 201);
    }),
    http.get(`${BASE}/adapters/:name`, ({ params }) =>
      respond(() => fake.getAdapter(param(params.name))),
    ),
    http.get(`${BASE}/adapters/:name/versions`, ({ params }) =>
      respond(() => fake.listAdapterVersions(param(params.name))),
    ),
    http.delete(`${BASE}/adapters/:name/:version`, ({ params }) =>
      respond(() => fake.deleteAdapter(param(params.name), param(params.version)), 204),
    ),
    http.get(`${BASE}/adapter-drafts`, () => respond(() => fake.listDrafts())),
    http.post(`${BASE}/adapter-drafts`, async ({ request }) => {
      const body = await json<CreateDraft>(request);
      return respond(() => fake.createDraft(body), 201);
    }),
    http.get(draft, ({ params }) => respond(() => fake.getDraft(param(params.id)))),
    http.patch(draft, async ({ params, request }) => {
      const body = await json<RenameDraft>(request);
      return respond(() => fake.renameDraft(param(params.id), body));
    }),
    http.delete(draft, ({ params }) => respond(() => fake.deleteDraft(param(params.id)), 204)),
    http.get(file, ({ params }) => {
      const { id, path } = ids(params);
      return respond(() => fake.getDraftFile(id, path));
    }),
    http.put(file, async ({ params, request }) => {
      const { id, path } = ids(params);
      const { text } = await json<{ text: string }>(request);
      return respond(() => fake.putDraftFile(id, path, text));
    }),
    http.delete(file, ({ params }) => {
      const { id, path } = ids(params);
      return respond(() => fake.deleteDraftFile(id, path));
    }),
    http.post(`${draft}/fixture`, async ({ params, request }) => {
      const files = await filesOf(request, 'files');
      return respond(() => fake.uploadFixture(param(params.id), files));
    }),
    http.post(`${draft}/validate`, ({ params }) =>
      respond(() => fake.validateDraft(param(params.id)), 202),
    ),
    http.get(`${draft}/validation`, ({ params }) =>
      respond(() => fake.getValidation(param(params.id))),
    ),
    http.post(`${draft}/preview`, async ({ params, request }) => {
      const body = await json<{ feature: string; n_units: number }>(request);
      return respond(() => fake.previewFeature(param(params.id), body.feature, body.n_units));
    }),
    http.post(`${draft}/publish`, ({ params }) =>
      respond(() => fake.publishDraft(param(params.id)), 201),
    ),
    // Feature discovery (docs/DISCOVERY_SPEC_CHANGES.md)
    http.get(`${BASE}/discovery/modules`, () => respond(() => fake.listDiscoveryModules())),
    http.put(`${draft}/discovery-data`, async ({ params, request }) => {
      const files = await filesOf(request, 'files');
      return respond(() => fake.putDiscoveryData(param(params.id), files));
    }),
    http.delete(`${draft}/discovery-data`, ({ params }) =>
      respond(() => fake.deleteDiscoveryData(param(params.id))),
    ),
    http.post(`${draft}/discover`, async ({ params, request }) => {
      const body = await json<DiscoveryRequest>(request);
      return respond(() => fake.startDiscovery(param(params.id), body), 202);
    }),
    http.get(`${draft}/discovery`, ({ params }) =>
      respond(() => fake.getDiscovery(param(params.id))),
    ),
    http.delete(`${draft}/discovery`, ({ params }) =>
      respond(() => fake.clearDiscovery(param(params.id))),
    ),
    http.get(`${draft}/discovery/runs/:run`, ({ params }) =>
      respond(() => fake.getDiscoveryRun(param(params.id), param(params.run))),
    ),
    http.post(`${draft}/discovery/runs/:run/apply`, async ({ params, request }) => {
      const body = await json<ApplyDiscovery>(request);
      return respond(() => fake.applyDiscoveryRun(param(params.id), param(params.run), body));
    }),
  ];
}
