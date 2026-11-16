// DC-01 and DC-03 to DC-05 (discovery spec 10.4): HttpAnalysisService's discovery methods
// against MSW handlers backed by the fake, on the captured demo draft. The multipart upload of
// the discovery data (DC-02) is in upload.test.ts.
import { describe, expect, it } from 'vitest';

import { ApiError, type DiscoveryRequest, type Problem } from '../../src/api/service';
import { FakeAnalysisService } from '../fake-service';
import { discovery } from '../tiny-discovery';
import { withMswBackend } from './msw-server';

const DRAFT = discovery.draftData.id;
const RUN = discovery.runDetail.run_id;
const REQUEST: DiscoveryRequest = {
  module: 'test_fixed',
  scheme: {
    type: 'adaptive',
    seed: 7,
    cap: 0.8,
    schedule: [0.8],
    strength: { b: 5, subsample: 0.8 },
  },
};

const backend = withMswBackend(() => FakeAnalysisService.discoveryDemo());

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error('the call did not reject');
}

/** The demo's review run, started over HTTP and run to its end. */
async function reviewed(): Promise<string> {
  const { job_id: job } = await backend.http.startDiscovery(DRAFT, REQUEST);
  backend.fake.advanceJob(job, discovery.jobReview.length);
  return job;
}

describe('DC-01 discovery requests', () => {
  it('sends the method, path and body of discovery spec 9.1 and resolves with the DTO', async () => {
    const s = backend.http;
    expect(await s.listDiscoveryModules()).toEqual(discovery.modules);
    await reviewed();
    expect(await s.getDiscovery(DRAFT)).toEqual(discovery.stateProposed);
    expect(await s.getDiscoveryRun(DRAFT, RUN)).toEqual(discovery.runDetail);
    const body = { selection: { kind: 'all_strong' as const }, name_prefix: 'disc_' };
    const applied = await s.applyDiscoveryRun(DRAFT, RUN, body);
    expect(applied.discovery).toEqual(discovery.draftApplied.discovery);
    expect(await s.getDraftFile(DRAFT, 'adapter.yaml')).toEqual({
      path: 'adapter.yaml',
      text: discovery.filesApplied['adapter.yaml'],
    });
    expect((await s.clearDiscovery(DRAFT)).discovery).toBeNull();
    expect((await s.getDraftFile(DRAFT, 'adapter.yaml')).text).toBe(discovery.spec);
    expect((await s.deleteDiscoveryData(DRAFT)).discovery_data).toBeNull();

    const draft = `/api/v1/adapter-drafts/${DRAFT}`;
    expect(backend.requests).toEqual([
      'GET /api/v1/discovery/modules',
      `POST ${draft}/discover`,
      `GET ${draft}/discovery`,
      `GET ${draft}/discovery/runs/${RUN}`,
      `POST ${draft}/discovery/runs/${RUN}/apply`,
      `GET ${draft}/files/adapter.yaml`,
      `DELETE ${draft}/discovery`,
      `GET ${draft}/files/adapter.yaml`,
      `DELETE ${draft}/discovery-data`,
    ]);
    // What the handlers parsed from the bodies reached the fake unchanged.
    expect(backend.fake.callsOf('startDiscovery')).toEqual([[DRAFT, REQUEST]]);
    expect(backend.fake.callsOf('applyDiscoveryRun')).toEqual([[DRAFT, RUN, body]]);
  });
});

describe('DC-03 discovery errors', () => {
  const s = () => backend.http;
  const cases: [string, () => Promise<unknown>, number, Problem['code']][] = [
    [
      'module unknown',
      () => s().startDiscovery(DRAFT, { ...REQUEST, module: 'nope' }),
      404,
      'DISCOVERY_MODULE_UNKNOWN',
    ],
    [
      'blind with a profile-using module',
      () => s().startDiscovery(DRAFT, { ...REQUEST, scheme: { type: 'blind', seed: 1 } }),
      422,
      'SCHEME_NOT_ALLOWED',
    ],
    [
      'insample via the API',
      () => s().startDiscovery(DRAFT, { ...REQUEST, scheme: { type: 'insample', seed: 1 } }),
      422,
      'SCHEME_NOT_ALLOWED',
    ],
    ['run unknown', () => s().getDiscoveryRun(DRAFT, 'nope'), 404, 'RUN_NOT_FOUND'],
    [
      'apply a run unknown',
      () => s().applyDiscoveryRun(DRAFT, 'nope', { selection: { kind: 'all_strong' } }),
      404,
      'RUN_NOT_FOUND',
    ],
    ['draft unknown', () => s().getDiscovery('nope'), 404, 'NOT_FOUND'],
  ];
  it.each(cases)('%s', async (_, call, status, code) => {
    expect(await rejection(call())).toMatchObject({ status, code });
  });

  it('no discovery data: DISCOVERY_DATA_MISSING', async () => {
    await backend.http.deleteDiscoveryData(DRAFT);
    expect(await rejection(backend.http.startDiscovery(DRAFT, REQUEST))).toMatchObject({
      status: 409,
      code: 'DISCOVERY_DATA_MISSING',
    });
  });

  it('a selection the run refuses: CANDIDATE_UNKNOWN; a stale run: RUN_STALE', async () => {
    await reviewed();
    const keys = { selection: { kind: 'keys' as const, keys: ['kmer:NOPE'] } };
    expect(await rejection(backend.http.applyDiscoveryRun(DRAFT, RUN, keys))).toMatchObject({
      status: 422,
      code: 'CANDIDATE_UNKNOWN',
    });
    backend.fake.makeDiscoveryStale(DRAFT);
    const all = { selection: { kind: 'all_strong' as const } };
    expect(await rejection(backend.http.applyDiscoveryRun(DRAFT, RUN, all))).toMatchObject({
      status: 409,
      code: 'RUN_STALE',
    });
  });

  it('a 500 keeps its code', async () => {
    backend.fake.failNext('getDiscoveryRun', {
      title: 'Discovery module failed',
      status: 500,
      code: 'DISCOVERY_MODULE_FAILED',
      detail: 'extract raised ValueError',
    });
    expect(await rejection(backend.http.getDiscoveryRun(DRAFT, RUN))).toMatchObject({
      status: 500,
      code: 'DISCOVERY_MODULE_FAILED',
    });
  });
});

describe('DC-04 the fake answers as the service did', () => {
  it('the demo run gives the captured state, review and applied draft', async () => {
    await reviewed();
    expect(await backend.http.getDiscovery(DRAFT)).toEqual(discovery.stateProposed);
    const applied = await backend.http.applyDiscoveryRun(DRAFT, RUN, {
      selection: { kind: 'all_strong' },
    });
    expect(applied.discovery).toEqual(discovery.draftApplied.discovery);
    expect(await backend.http.getDiscovery(DRAFT)).toEqual(discovery.stateApplied);
    backend.fake.makeDiscoveryStale(DRAFT);
    expect(await backend.http.getDiscovery(DRAFT)).toEqual(discovery.stateStale);
  });
});

describe('DC-05 one job per draft; JobRef names its kind', () => {
  it('a discovery job shows in active_job and refuses the discovery writes with JOB_ACTIVE', async () => {
    const ref = await backend.http.startDiscovery(DRAFT, REQUEST);
    expect(ref).toEqual({ job_id: ref.job_id, kind: 'discover' });
    expect((await backend.http.getDraft(DRAFT)).active_job).toEqual(ref);
    const refused = [
      backend.http.startDiscovery(DRAFT, REQUEST),
      backend.http.deleteDiscoveryData(DRAFT),
      backend.http.clearDiscovery(DRAFT),
      backend.http.applyDiscoveryRun(DRAFT, RUN, { selection: { kind: 'all_strong' } }),
    ];
    for (const call of refused) {
      expect(await rejection(call)).toMatchObject({ status: 409, code: 'JOB_ACTIVE' });
    }
    // Validation keeps its CONFLICT while any job runs.
    expect(await rejection(backend.http.validateDraft(DRAFT))).toMatchObject({
      status: 409,
      code: 'CONFLICT',
    });
    backend.fake.advanceJob(ref.job_id, discovery.jobReview.length);
    expect((await backend.http.getDraft(DRAFT)).active_job).toBeNull();
    expect(await backend.http.validateDraft(DRAFT)).toMatchObject({ kind: 'validate' });
  });
});
