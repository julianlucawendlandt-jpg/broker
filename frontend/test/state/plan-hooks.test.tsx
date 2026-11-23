// FE-12 (planning frontend spec 8): the plan's requests: debounced, never repeated, aborted when
// replaced, and only the newest answer applied; and the presets.
import { act, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlanRequestBody, PlanResponse } from '../../src/api/service';
import { PLAN_DEBOUNCE_MS, usePlan, usePlanPresets } from '../../src/state/plan-hooks';
import { FakeAnalysisService, problem } from '../fake-service';
import { plans } from '../plan-fixtures';
import { renderWithState } from '../render';
import { copy } from '../tiny-ribo';

interface Props {
  body: PlanRequestBody | null;
}

/** A body like the default one with another number of variants. */
const withUnits = (n: number): PlanRequestBody => {
  const body = copy(plans.defaults.body);
  body.scenario.n_units = n;
  return body;
};

/** Let the debounce run out (and the answers that are ready arrive). */
const settle = () => act(() => vi.advanceTimersByTimeAsync(PLAN_DEBOUNCE_MS));

function mount(fake: FakeAnalysisService, body: PlanRequestBody | null) {
  const onAnswered = vi.fn<(body: PlanRequestBody) => void>();
  const view = renderWithState(fake, ({ body: b }: Props) => usePlan(b, onAnswered), {
    initialProps: { body },
  });
  return { ...view, onAnswered };
}

/** createPlan answers only when the test says so. */
function deferPlans(fake: FakeAnalysisService) {
  const calls: {
    body: PlanRequestBody;
    signal: AbortSignal | undefined;
    answer: (r: PlanResponse) => void;
  }[] = [];
  vi.spyOn(fake, 'createPlan').mockImplementation(
    (body, signal) => new Promise((resolve) => calls.push({ body, signal, answer: resolve })),
  );
  return calls;
}

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => vi.useRealTimers());

describe('FE-12 usePlan', () => {
  it('five changes inside 400 ms send one request, of the last body', async () => {
    const fake = FakeAnalysisService.empty();
    const { rerender, result, onAnswered } = mount(fake, withUnits(1000));
    for (const n of [2000, 3000, 4000, 5000]) {
      await act(() => vi.advanceTimersByTimeAsync(PLAN_DEBOUNCE_MS / 5));
      rerender({ body: withUnits(n) });
    }
    expect(result.current.updating).toBe(true);
    await settle();
    expect(fake.callsOf('createPlan').map(([b]) => b)).toEqual([withUnits(5000)]);
    await waitFor(() => expect(result.current.response).toEqual(plans.defaults.response));
    expect(result.current).toMatchObject({ updating: false, responseBody: withUnits(5000) });
    expect(onAnswered).toHaveBeenCalledExactlyOnceWith(withUnits(5000));
  });

  it('an unchanged body sends no request', async () => {
    const fake = FakeAnalysisService.empty();
    const { rerender, result } = mount(fake, plans.short.body);
    await settle();
    await waitFor(() => expect(result.current.response).toEqual(plans.short.response));
    rerender({ body: copy(plans.short.body) }); // equal, not the same object
    await settle();
    expect(fake.callsOf('createPlan')).toHaveLength(1);
    expect(result.current.updating).toBe(false);
  });

  it('a body the browser holds back (null) sends nothing', async () => {
    const fake = FakeAnalysisService.empty();
    const { result } = mount(fake, null);
    await settle();
    expect(fake.callsOf('createPlan')).toHaveLength(0);
    expect(result.current).toMatchObject({ response: null, updating: false });
  });

  it('a newer request aborts the older; a late older answer is not shown', async () => {
    const fake = FakeAnalysisService.empty();
    const calls = deferPlans(fake);
    const { rerender, result, onAnswered } = mount(fake, plans.short.body);
    await settle();
    rerender({ body: plans.ceiling.body });
    await settle();
    expect(calls.map((c) => c.body)).toEqual([plans.short.body, plans.ceiling.body]);
    expect(calls[0]?.signal?.aborted).toBe(true);
    expect(calls[1]?.signal?.aborted).toBe(false);

    await act(async () => calls[1]?.answer(plans.ceiling.response));
    expect(result.current.response).toEqual(plans.ceiling.response);
    await act(async () => calls[0]?.answer(plans.short.response)); // too late
    expect(result.current.response).toEqual(plans.ceiling.response);
    expect(onAnswered).toHaveBeenCalledExactlyOnceWith(plans.ceiling.body);
  });

  it('the URL is written only after a success', async () => {
    const fake = FakeAnalysisService.empty();
    const calls = deferPlans(fake);
    const { result, onAnswered } = mount(fake, plans.short.body);
    await settle();
    expect(calls).toHaveLength(1);
    expect(onAnswered).not.toHaveBeenCalled();
    expect(result.current.updating).toBe(true);
    await act(async () => calls[0]?.answer(plans.short.response));
    expect(onAnswered).toHaveBeenCalledOnce();
  });

  it('a failure is kept with its body; Retry sends the same body again', async () => {
    const fake = FakeAnalysisService.empty();
    fake.failNext('createPlan', problem(500, 'INTERNAL', 'broke'));
    const { result, onAnswered } = mount(fake, plans.short.body);
    await settle();
    await waitFor(() => expect(result.current.error?.code).toBe('INTERNAL'));
    expect(result.current).toMatchObject({ updating: false, response: null });
    expect(onAnswered).not.toHaveBeenCalled();

    act(() => result.current.retry());
    expect(result.current.updating).toBe(true);
    await settle();
    await waitFor(() => expect(result.current.response).toEqual(plans.short.response));
    expect(result.current.error).toBeNull();
    expect(fake.callsOf('createPlan')).toHaveLength(2);
  });

  it('unmounting aborts the request in flight', async () => {
    const fake = FakeAnalysisService.empty();
    const calls = deferPlans(fake);
    const { unmount } = mount(fake, plans.short.body);
    await settle();
    unmount();
    expect(calls[0]?.signal?.aborted).toBe(true);
  });
});

describe('usePlanPresets', () => {
  it('asks once and keeps the answer', async () => {
    const fake = FakeAnalysisService.empty();
    const { result, rerender } = renderWithState(fake, () => usePlanPresets());
    await waitFor(() => expect(result.current.data).toEqual(plans.presets));
    rerender();
    expect(fake.callsOf('listPlanPresets')).toHaveLength(1);
  });
});
