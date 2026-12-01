import { describe, expect, it } from 'vitest';

import { HttpAnalysisService } from '../../src/api/http-service';
import { ApiError, type AnalysisService } from '../../src/api/service';
import { tiny } from '../tiny-ribo';
import { withMswBackend } from './msw-server';

const backend = withMswBackend();

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error('the call did not reject');
}

// CL-03: one suite against the fake itself and against HttpAnalysisService over MSW.
describe.each([
  ['FakeAnalysisService', (): AnalysisService => backend.fake],
  ['HttpAnalysisService', (): AnalysisService => backend.http],
])('CL-03 %s', (_, service) => {
  it('register returns the TinyRibo dataset', async () => {
    const ds = await service().registerDataset(tiny.dataset.snapshot.id);
    expect(ds).toMatchObject({
      dataset_id: 'tiny_ribo',
      snapshot: tiny.dataset.snapshot,
      label: null,
      fingerprint: tiny.dataset.fingerprint,
      dataset_hash: tiny.dataset.dataset_hash,
      n_runs: 0,
      latest_run: null,
    });
  });

  it('preview returns 1 spec with 18 tasks', async () => {
    const preview = await service().previewSpecs(tiny.dataset.id, {});
    expect(preview.specs).toHaveLength(1);
    expect(preview.n_tasks).toBe(18);
  });

  it('createRun returns QUEUED; its verdicts are not ready', async () => {
    const run = await service().createRun(tiny.dataset.id);
    expect(run.status).toBe('QUEUED');
    const e = await rejection(service().getVerdicts(run.id));
    expect([e.status, e.code]).toEqual([409, 'RUN_NOT_FINISHED']);
  });

  it('the finished run has the fixture results', async () => {
    const id = tiny.runFinished.id;
    const page = await service().getTablePage(id, 'transfer', 0, 50);
    expect(page.columns).toEqual(tiny.pages.transfer.columns);
    expect(page.rows).toEqual(tiny.pages.transfer.rows.slice(0, 50));
    expect(await service().getVerdicts(id)).toEqual(tiny.verdicts);
    expect(await service().listTables(id)).toEqual(tiny.tables);
    expect(await service().getRunRecord(id)).toEqual(tiny.record);
    expect((await service().listRuns(tiny.dataset.id)).map((r) => r.id)).toEqual([id]);
    expect(await service().listRuns('ds_none')).toEqual([]);
  });

  it('an unknown snapshot is NOT_FOUND', async () => {
    const e = await rejection(service().registerDataset('snap_none'));
    expect([e.status, e.code]).toEqual([404, 'NOT_FOUND']);
  });

  it('deleteDataset, then getDataset is NOT_FOUND', async () => {
    const ds = await service().registerDataset(tiny.dataset.snapshot.id);
    await service().deleteDataset(ds.id);
    const e = await rejection(service().getDataset(ds.id));
    expect([e.status, e.code]).toEqual([404, 'NOT_FOUND']);
  });

  it('a snapshot is deleted once no dataset is built from it', async () => {
    const id = tiny.dataset.snapshot.id;
    const [snapshot] = await service().listSnapshots();
    expect(snapshot).toMatchObject({ id, status: 'COMMITTED', manifest_dataset: 'tiny_ribo' });
    const e = await rejection(service().deleteSnapshot(id));
    expect([e.status, e.code]).toEqual([409, 'SNAPSHOT_IN_USE']);
    await service().deleteDataset(tiny.dataset.id);
    await service().deleteSnapshot(id);
    expect(await service().listSnapshots()).toEqual([]);
    expect((await rejection(service().registerDataset(id))).code).toBe('NOT_FOUND');
  });

  it('a dataset with an active run cannot be deleted', async () => {
    await service().createRun(tiny.dataset.id);
    const e = await rejection(service().deleteDataset(tiny.dataset.id));
    expect([e.status, e.code]).toEqual([409, 'CONFLICT']);
  });

  it('a queued run can be cancelled once', async () => {
    const run = await service().createRun(tiny.dataset.id, { n_perm: 9 });
    expect(run.settings.n_perm).toBe(9);
    expect((await service().cancelRun(run.id)).status).toBe('CANCELLED');
    expect((await service().getRun(run.id)).status).toBe('CANCELLED');
    expect((await rejection(service().cancelRun(run.id))).code).toBe('CONFLICT');
  });

  it('a failure set with failNext is the rejection', async () => {
    backend.fake.failNext('registerDataset', tiny.problemManifestInvalid);
    const e = await rejection(service().registerDataset(tiny.dataset.snapshot.id));
    expect(e).toMatchObject({
      status: 422,
      code: 'MANIFEST_INVALID',
      problems: tiny.problemManifestInvalid.problems,
    });
    expect((await service().registerDataset(tiny.dataset.snapshot.id)).snapshot).toEqual(
      tiny.dataset.snapshot,
    );
  });

  it('lists datasets with their run count', async () => {
    const [ds] = await service().listDatasets();
    expect(ds).toMatchObject({ id: tiny.dataset.id, n_runs: 1 });
    expect(ds?.latest_run).toEqual({ id: tiny.runFinished.id, status: 'SUCCEEDED' });
    expect(await service().health()).toEqual(tiny.health);
    expect(await service().listAdapters()).toEqual(tiny.adapters);
  });
});

describe('CL-04 HttpAnalysisService requests', () => {
  it('sends the method and path of API spec section 6 for every port method', async () => {
    const s = backend.http;
    const ds = tiny.dataset.id;
    const run = tiny.runFinished.id;
    await s.health();
    await s.listAdapters();
    await s.listDatasets();
    await s.getDataset(ds);
    await s.previewSpecs(ds, { n_perm: 9 });
    await s.listRuns();
    await s.listRuns(ds);
    await s.getRun(run);
    await s.getVerdicts(run);
    await s.listTables(run);
    await s.getTablePage(run, 'power', 10, 20);
    await s.getRunRecord(run);
    const created = await s.createRun(ds);
    await s.cancelRun(created.id);
    const other = await s.registerDataset(tiny.dataset.snapshot.id);
    await s.deleteDataset(other.id);
    await s.listSnapshots();
    await rejection(s.deleteSnapshot('snap_none'));
    expect(backend.requests).toEqual([
      'GET /api/v1/health',
      'GET /api/v1/adapters',
      'GET /api/v1/datasets',
      `GET /api/v1/datasets/${ds}`,
      `POST /api/v1/datasets/${ds}/preview`,
      'GET /api/v1/runs',
      `GET /api/v1/runs?dataset=${ds}`,
      `GET /api/v1/runs/${run}`,
      `GET /api/v1/runs/${run}/verdicts`,
      `GET /api/v1/runs/${run}/tables`,
      `GET /api/v1/runs/${run}/tables/power?offset=10&limit=20`,
      `GET /api/v1/runs/${run}/record`,
      'POST /api/v1/runs',
      `POST /api/v1/runs/${created.id}/cancel`,
      'POST /api/v1/datasets',
      `DELETE /api/v1/datasets/${other.id}`,
      'GET /api/v1/snapshots?status=COMMITTED',
      'DELETE /api/v1/snapshots/snap_none',
    ]);
  });

  it('tableTsvUrl is a link; nothing is fetched', () => {
    expect(backend.http.tableTsvUrl('run_1', 'verdicts')).toBe(
      'http://service.test/api/v1/runs/run_1/tables/verdicts.tsv',
    );
    expect(new HttpAnalysisService('/api/v1/').tableTsvUrl('run_1', 'tasks')).toBe(
      '/api/v1/runs/run_1/tables/tasks.tsv',
    );
    expect(backend.requests).toEqual([]);
  });

  it('the base URL must end in /api/v1', () => {
    expect(() => new HttpAnalysisService('http://host/api')).toThrow(/must end in \/api\/v1/);
  });

  it('an HTML error page becomes HTTP_<status>', async () => {
    const html = `<html>${'gateway '.repeat(50)}</html>`;
    const failing = new HttpAnalysisService('http://service.test/api/v1', () =>
      Promise.resolve(
        new Response(html, { status: 502, headers: { 'Content-Type': 'text/html' } }),
      ),
    );
    const e = await rejection(failing.health());
    expect([e.status, e.code, e.detail]).toEqual([502, 'HTTP_502', html.slice(0, 200)]);
  });

  it('a failed connection becomes NETWORK', async () => {
    const offline = new HttpAnalysisService('http://service.test/api/v1', () =>
      Promise.reject(new TypeError('fetch failed')),
    );
    const e = await rejection(offline.listDatasets());
    expect([e.status, e.code]).toEqual([0, 'NETWORK']);
  });
});
