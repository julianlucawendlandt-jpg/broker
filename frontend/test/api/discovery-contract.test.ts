// DC-01 and DC-03 to DC-05 (discovery spec 10.4; DS-24: discovery runs on datasets):
// HttpAnalysisService's discovery methods against MSW handlers backed by the fake, on the
// captured demo dataset.
import { describe, expect, it } from 'vitest';

import { ApiError, type DiscoveryRequest, type Problem } from '../../src/api/service';
import { FakeAnalysisService } from '../fake-service';
import { discovery } from '../tiny-discovery';
import { withMswBackend } from './msw-server';

const DATASET = discovery.dataset.id;
const RUN = discovery.runDetail.run_id;
const REQUEST: DiscoveryRequest = {
  dataset: DATASET,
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
  const { job_id: job } = await backend.http.startDiscovery(REQUEST);
  backend.fake.advanceJob(job, discovery.jobReview.length);
  return job;
}

describe('DC-01 discovery requests', () => {
  it('sends the method, path and body of each call and resolves with the DTO', async () => {
    const s = backend.http;
    expect(await s.listDiscoveryModules()).toEqual(discovery.modules);
    const job = await reviewed();
    expect(await s.getJob(job)).toEqual({ ...discovery.jobDone, id: job });
    expect(await s.listDiscoveryRuns(DATASET)).toEqual(discovery.runs);
    expect(await s.getDiscoveryRun(RUN)).toEqual(discovery.runDetail);
    const body = { selection: { kind: 'all_strong' as const }, name_prefix: 'disc_' };
    expect(await s.createLearnedSet(RUN, body)).toEqual(discovery.learnedSet);
    const spec = await s.getFeatureSpec('ribo.default', '1.0.0');
    expect(spec.name).toBe('ribo.default');

    expect(backend.requests).toEqual([
      'GET /api/v1/discovery/modules',
      'POST /api/v1/discovery/runs',
      `GET /api/v1/jobs/${job}`,
      `GET /api/v1/discovery/runs?dataset=${DATASET}`,
      `GET /api/v1/discovery/runs/${RUN}`,
      `POST /api/v1/discovery/runs/${RUN}/learned-sets`,
      'GET /api/v1/feature-specs/ribo.default?version=1.0.0',
    ]);
    // What the handlers parsed from the bodies and queries reached the fake unchanged.
    expect(backend.fake.callsOf('startDiscovery')).toEqual([[REQUEST]]);
    expect(backend.fake.callsOf('listDiscoveryRuns')).toEqual([[DATASET]]);
    expect(backend.fake.callsOf('createLearnedSet')).toEqual([[RUN, body]]);
    expect(backend.fake.callsOf('getFeatureSpec')).toEqual([['ribo.default', '1.0.0']]);
  });
});

describe('DC-03 discovery errors', () => {
  const s = () => backend.http;
  const cases: [string, () => Promise<unknown>, number, Problem['code']][] = [
    [
      'module unknown',
      () => s().startDiscovery({ ...REQUEST, module: 'nope' }),
      404,
      'DISCOVERY_MODULE_UNKNOWN',
    ],
    [
      'blind with a profile-using module',
      () => s().startDiscovery({ ...REQUEST, scheme: { type: 'blind', seed: 1 } }),
      422,
      'SCHEME_NOT_ALLOWED',
    ],
    [
      'insample via the API',
      () => s().startDiscovery({ ...REQUEST, scheme: { type: 'insample', seed: 1 } }),
      422,
      'SCHEME_NOT_ALLOWED',
    ],
    [
      'dataset unknown',
      () => s().startDiscovery({ ...REQUEST, dataset: 'nope' }),
      404,
      'NOT_FOUND',
    ],
    ['run unknown', () => s().getDiscoveryRun('nope'), 404, 'RUN_NOT_FOUND'],
    [
      'a learned set of a run unknown',
      () => s().createLearnedSet('nope', { selection: { kind: 'all_strong' } }),
      404,
      'RUN_NOT_FOUND',
    ],
    ['job unknown', () => s().getJob('nope'), 404, 'NOT_FOUND'],
    ['feature spec unknown', () => s().getFeatureSpec('nope'), 404, 'NOT_FOUND'],
  ];
  it.each(cases)('%s', async (_, call, status, code) => {
    expect(await rejection(call())).toMatchObject({ status, code });
  });

  it('a selection the run refuses: CANDIDATE_UNKNOWN', async () => {
    await reviewed();
    const keys = { selection: { kind: 'keys' as const, keys: ['kmer:NOPE'] } };
    expect(await rejection(backend.http.createLearnedSet(RUN, keys))).toMatchObject({
      status: 422,
      code: 'CANDIDATE_UNKNOWN',
    });
  });

  it('a 500 keeps its code', async () => {
    backend.fake.failNext('getDiscoveryRun', {
      title: 'Discovery module failed',
      status: 500,
      code: 'DISCOVERY_MODULE_FAILED',
      detail: 'extract raised ValueError',
    });
    expect(await rejection(backend.http.getDiscoveryRun(RUN))).toMatchObject({
      status: 500,
      code: 'DISCOVERY_MODULE_FAILED',
    });
  });
});

describe('DC-04 the fake answers as the service did', () => {
  it('the demo run gives the captured runs, review and learned set', async () => {
    expect(await backend.http.listDiscoveryRuns(DATASET)).toEqual([]);
    await reviewed();
    expect(await backend.http.listDiscoveryRuns(DATASET)).toEqual(discovery.runs);
    expect(await backend.http.getDiscoveryRun(RUN)).toEqual(discovery.runDetail);
    const made = await backend.http.createLearnedSet(RUN, { selection: { kind: 'all_strong' } });
    expect(made).toEqual(discovery.learnedSet);
  });
});

describe('DC-05 one job per dataset; JobRef names its kind', () => {
  it('a discovery job refuses another with JOB_ACTIVE until it ended', async () => {
    const ref = await backend.http.startDiscovery(REQUEST);
    expect(ref).toEqual({ job_id: ref.job_id, kind: 'discover' });
    expect(await backend.http.getJob(ref.job_id)).toMatchObject({
      kind: 'discover',
      subject: DATASET,
      status: 'RUNNING',
      result: null,
    });
    expect(await rejection(backend.http.startDiscovery(REQUEST))).toMatchObject({
      status: 409,
      code: 'JOB_ACTIVE',
    });
    backend.fake.advanceJob(ref.job_id, discovery.jobReview.length);
    expect(await backend.http.startDiscovery(REQUEST)).toMatchObject({ kind: 'discover' });
  });
});
