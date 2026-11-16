// CB-01 to CB-03 and CB-05 (builder spec 9.1): HttpAnalysisService's builder methods against
// MSW handlers backed by the fake. The multipart uploads (CB-04) are in upload.test.ts.
import { describe, expect, it } from 'vitest';

import { HttpAnalysisService } from '../../src/api/http-service';
import { ApiError, type Problem } from '../../src/api/service';
import { FakeAnalysisService, problem } from '../fake-service';
import { builder } from '../tiny-builder';
import { withMswBackend } from './msw-server';

const STORED = builder.published.name; // mpra_polysome_stored
const DRAFT = builder.draft.id;

/** TinyRibo, the MPRA draft, and its 1.0.0 published as a stored adapter. */
function published(): FakeAnalysisService {
  const fake = FakeAnalysisService.tinyBuilder();
  fake.addStored(builder.published);
  return fake;
}

const backend = withMswBackend(published);

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error('the call did not reject');
}

/** The draft's validation job, run to its end. */
async function validatedJob(): Promise<string> {
  const { job_id: job } = await backend.http.validateDraft(DRAFT);
  backend.fake.advanceJob(job, builder.jobPassed.length);
  return job;
}

describe('CB-01 builder requests', () => {
  it('sends the method, path and body of builder spec section 2 and resolves with the DTO', async () => {
    const s = backend.http;
    expect(await s.getAdapter(STORED)).toEqual(builder.published);
    expect(await s.listAdapterVersions(STORED)).toEqual([builder.published]);
    expect((await s.listDrafts()).map((d) => d.id)).toEqual([DRAFT]);
    expect(await s.getDraft(DRAFT)).toEqual(builder.draft);
    const created = await s.createDraft({
      name: STORED,
      version: '1.0.1',
      base: { name: STORED, version: '1.0.0' },
    });
    expect(created).toMatchObject({ name: STORED, version: '1.0.1', active_job: null });
    const renamed = await s.renameDraft(created.id, { name: 'renamed_adapter', version: '1.0.2' });
    expect(renamed).toMatchObject({ id: created.id, name: 'renamed_adapter', version: '1.0.2' });
    expect(await s.getDraftFile(DRAFT, 'adapter.yaml')).toEqual({
      path: 'adapter.yaml',
      text: builder.files['adapter.yaml'],
    });
    const put = await s.putDraftFile(DRAFT, 'logic/extra.star', 'x = 1\n');
    expect(put.files.map((f) => f.path)).toContain('logic/extra.star');
    expect((await s.deleteDraftFile(DRAFT, 'logic/extra.star')).files).toEqual(builder.draft.files);
    const job = await validatedJob();
    expect((await s.getDraft(DRAFT)).last_validation?.job_id).toBe(job);
    const report = await s.getValidation(DRAFT);
    expect([report.ok, report.stages.length]).toEqual([true, 4]);
    const preview = await s.previewFeature(DRAFT, 'uaug_oof', 3);
    expect(preview.units).toEqual(builder.preview.units.slice(0, 3));
    await s.deleteAdapter(STORED, '1.0.0');
    expect(await s.publishDraft(DRAFT)).toEqual(builder.published);
    await s.deleteDraft(created.id);

    const draft = `/api/v1/adapter-drafts/${DRAFT}`;
    expect(backend.requests).toEqual([
      `GET /api/v1/adapters/${STORED}`,
      `GET /api/v1/adapters/${STORED}/versions`,
      'GET /api/v1/adapter-drafts',
      `GET ${draft}`,
      'POST /api/v1/adapter-drafts',
      `PATCH /api/v1/adapter-drafts/${created.id}`,
      `GET ${draft}/files/adapter.yaml`,
      `PUT ${draft}/files/logic%2Fextra.star`,
      `DELETE ${draft}/files/logic%2Fextra.star`,
      `POST ${draft}/validate`,
      `GET ${draft}`,
      `GET ${draft}/validation`,
      `POST ${draft}/preview`,
      `DELETE /api/v1/adapters/${STORED}/1.0.0`,
      `POST ${draft}/publish`,
      `DELETE /api/v1/adapter-drafts/${created.id}`,
    ]);
    // What the handlers parsed from the bodies reached the fake unchanged.
    expect(backend.fake.callsOf('createDraft')).toEqual([
      [{ name: STORED, version: '1.0.1', base: { name: STORED, version: '1.0.0' } }],
    ]);
    expect(backend.fake.callsOf('putDraftFile')).toEqual([[DRAFT, 'logic/extra.star', 'x = 1\n']]);
    expect(backend.fake.callsOf('renameDraft')).toEqual([
      [created.id, { name: 'renamed_adapter', version: '1.0.2' }],
    ]);
    expect(backend.fake.callsOf('previewFeature')).toEqual([[DRAFT, 'uaug_oof', 3]]);
  });
});

describe('CB-02 builder errors', () => {
  const blank = (name: string) => ({ name, version: '1.0.0' });
  const cases: [string, () => Promise<unknown>, number, Problem['code']][] = [
    ['getAdapter unknown', () => backend.http.getAdapter('nope'), 404, 'NOT_FOUND'],
    ['versions unknown', () => backend.http.listAdapterVersions('nope'), 404, 'NOT_FOUND'],
    ['delete unknown', () => backend.http.deleteAdapter(STORED, '9.9.9'), 404, 'NOT_FOUND'],
    ['delete built-in', () => backend.http.deleteAdapter('ribo', '1.0.0'), 409, 'CONFLICT'],
    ['create taken', () => backend.http.createDraft(blank(STORED)), 409, 'ADAPTER_EXISTS'],
    ['create bad name', () => backend.http.createDraft(blank('Bad')), 422, 'SPEC_INVALID'],
    ['rename taken', () => backend.http.renameDraft(DRAFT, blank(STORED)), 409, 'ADAPTER_EXISTS'],
    ['rename bad name', () => backend.http.renameDraft(DRAFT, blank('Bad')), 422, 'SPEC_INVALID'],
    ['getDraft unknown', () => backend.http.getDraft('nope'), 404, 'NOT_FOUND'],
    ['file unknown', () => backend.http.getDraftFile(DRAFT, 'logic/x.star'), 404, 'NOT_FOUND'],
    ['bad path', () => backend.http.putDraftFile(DRAFT, '../x', ''), 422, 'SPEC_INVALID'],
    ['never validated', () => backend.http.getValidation(DRAFT), 409, 'CONFLICT'],
    ['unknown feature', () => backend.http.previewFeature(DRAFT, 'x', 5), 422, 'SPEC_INVALID'],
    ['not validated', () => backend.http.publishDraft(DRAFT), 409, 'DRAFT_NOT_VALIDATED'],
  ];
  it.each(cases)('%s', async (_, call, status, code) => {
    expect(await rejection(call())).toMatchObject({ status, code });
  });

  it('a running job refuses a second validation and the draft delete', async () => {
    await backend.http.validateDraft(DRAFT);
    const conflicts = [backend.http.validateDraft(DRAFT), backend.http.deleteDraft(DRAFT)];
    for (const call of conflicts) {
      expect(await rejection(call)).toMatchObject({ status: 409, code: 'CONFLICT' });
    }
  });

  it('a Problem with a location keeps it; 413 and 500 keep their codes', async () => {
    const located: Problem = {
      title: 'Starlark logic failed',
      status: 422,
      code: 'STARLARK_RUNTIME',
      detail: 'boom',
      location: { path: 'logic/features.star', line: 23, column: 12 },
    };
    backend.fake.failNext('previewFeature', located);
    expect(await rejection(backend.http.previewFeature(DRAFT, 'uaug_oof', 5))).toMatchObject({
      code: 'STARLARK_RUNTIME',
      location: located.location,
    });
    backend.fake.failNext('putDraftFile', problem(413, 'UPLOAD_TOO_LARGE', 'too big'));
    expect(await rejection(backend.http.putDraftFile(DRAFT, 'adapter.yaml', ''))).toMatchObject({
      status: 413,
      code: 'UPLOAD_TOO_LARGE',
    });
    backend.fake.failNext('getAdapter', problem(500, 'DEFINITION_MODIFIED', 'changed on disk'));
    expect(await rejection(backend.http.getAdapter(STORED))).toMatchObject({
      status: 500,
      code: 'DEFINITION_MODIFIED',
    });
  });
});

describe('CB-03 nested file paths', () => {
  it('putDraftFile then getDraftFile of logic/a.star returns the text', async () => {
    await backend.http.putDraftFile(DRAFT, 'logic/a.star', 'def a(unit):\n    return 1\n');
    expect(await backend.http.getDraftFile(DRAFT, 'logic/a.star')).toEqual({
      path: 'logic/a.star',
      text: 'def a(unit):\n    return 1\n',
    });
    expect(backend.requests.map((r) => r.split('/files/')[1])).toEqual([
      'logic%2Fa.star',
      'logic%2Fa.star',
    ]);
  });
});

describe('CB-05 adapterExportUrl', () => {
  it('encodes name and version under the API base; nothing is fetched', () => {
    expect(backend.http.adapterExportUrl(STORED, '1.0.0')).toBe(
      `http://service.test/api/v1/adapters/${STORED}/1.0.0/export`,
    );
    expect(new HttpAnalysisService('/api/v1').adapterExportUrl('a b', '1/0')).toBe(
      '/api/v1/adapters/a%20b/1%2F0/export',
    );
    expect(backend.requests).toEqual([]);
  });
});
