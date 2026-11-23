// The planning part of the port (planning frontend spec 2): GET /plan-presets and POST /plans,
// against the fake itself and against HttpAnalysisService over MSW (as CL-03).
import { describe, expect, it } from 'vitest';

import { ApiError, type AnalysisService } from '../../src/api/service';
import { plans } from '../plan-fixtures';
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

describe.each([
  ['FakeAnalysisService', (): AnalysisService => backend.fake],
  ['HttpAnalysisService', (): AnalysisService => backend.http],
])('plans %s', (_, service) => {
  it('lists the presets', async () => {
    expect(await service().listPlanPresets()).toEqual(plans.presets);
  });

  it('answers a plan with its captured response', async () => {
    expect(await service().createPlan(plans.short.body)).toEqual(plans.short.response);
  });

  it('an invalid plan is PLAN_INVALID with its problem lines', async () => {
    const e = await rejection(service().createPlan(plans.problemInvalid.body));
    expect([e.status, e.code]).toEqual([422, 'PLAN_INVALID']);
    expect(e.problems).toEqual(plans.problemInvalid.problem.problems);
  });
});

describe('plans over HTTP', () => {
  it('posts the body to /api/v1/plans and gets the presets from /api/v1/plan-presets', async () => {
    await backend.http.listPlanPresets();
    await backend.http.createPlan(plans.defaults.body);
    expect(backend.requests).toEqual(['GET /api/v1/plan-presets', 'POST /api/v1/plans']);
    expect(backend.fake.callsOf('createPlan')[0]?.[0]).toEqual(plans.defaults.body);
  });

  it('an aborted request rejects with an ApiError', async () => {
    const controller = new AbortController();
    controller.abort();
    const e = await rejection(backend.http.createPlan(plans.defaults.body, controller.signal));
    expect(e.status).toBe(0);
  });
});
