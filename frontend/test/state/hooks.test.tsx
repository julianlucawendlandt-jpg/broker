import { act, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AnalysisSettings, Run, RunStatus } from '../../src/api/service';
import {
  POLL_MS,
  PREVIEW_DEBOUNCE_MS,
  useDeleteDataset,
  useRunProgress,
  useSpecPreview,
  useVerdicts,
} from '../../src/state/hooks';
import { keys } from '../../src/state/keys';
import { FakeAnalysisService } from '../fake-service';
import { renderWithState } from '../render';
import { tiny } from '../tiny-ribo';

const ALL_EVENTS = tiny.events.length; // QUEUED, RUNNING, 18 tasks, 1 spec, SUCCEEDED

async function queuedRun(fake: FakeAnalysisService): Promise<string> {
  return (await fake.createRun(tiny.dataset.id)).id;
}

afterEach(() => vi.useRealTimers());

describe('useRunProgress', () => {
  it('HK-01 follows a run to SUCCEEDED, writes its status, and closes the stream', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const id = await queuedRun(fake);
    const { result, queryClient } = renderWithState(fake, () => useRunProgress(id));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    expect(result.current?.status).toBe('QUEUED');

    act(() => fake.advance(id, tiny.nTasks + 4));
    await waitFor(() => expect(result.current?.status).toBe('SUCCEEDED'));
    expect(ALL_EVENTS).toBe(tiny.nTasks + 4);
    expect(result.current).toMatchObject({ tasksDone: tiny.nTasks, specsDone: 1 });
    expect(queryClient.getQueryData<Run>(keys.run(id))?.status).toBe('SUCCEEDED');
    expect(fake.openSubscriptions).toBe(0);
  });

  it('HK-02 unmounting mid-run closes the subscription', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const id = await queuedRun(fake);
    const { result, unmount } = renderWithState(fake, () => useRunProgress(id));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    act(() => fake.advance(id, 5));
    await waitFor(() => expect(result.current?.tasksDone).toBe(3));
    unmount();
    expect(fake.openSubscriptions).toBe(0);
  });

  it('HK-03 a failed stream falls back to polling getRun every 2 s until terminal', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = FakeAnalysisService.tinyRibo();
    const id = await queuedRun(fake);
    const { result } = renderWithState(fake, () => useRunProgress(id));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));

    act(() => fake.failStream(id));
    act(() => fake.advance(id, 10)); // nobody listens: only polling can see this
    const before = fake.callsOf('getRun').length;
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await waitFor(() => expect(result.current?.tasksDone).toBe(8));
    expect(fake.callsOf('getRun').length).toBeGreaterThan(before);
    expect(fake.openSubscriptions).toBe(0);

    act(() => fake.advance(id, ALL_EVENTS));
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await waitFor(() => expect(result.current?.status).toBe('SUCCEEDED'));
    const polls = fake.callsOf('getRun').length;
    await act(() => vi.advanceTimersByTimeAsync(3 * POLL_MS));
    expect(fake.callsOf('getRun').length).toBe(polls);
  });
});

describe('result hooks', () => {
  it('HK-04 useVerdicts waits for SUCCEEDED, then fetches once', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const id = await queuedRun(fake);
    const { result, rerender } = renderWithState(
      fake,
      (status: RunStatus) => useVerdicts(id, status),
      {
        initialProps: 'RUNNING',
      },
    );
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(fake.callsOf('getVerdicts')).toHaveLength(0);

    fake.advance(id, ALL_EVENTS);
    rerender('SUCCEEDED');
    await waitFor(() => expect(result.current.data).toHaveLength(2));
    expect(fake.callsOf('getVerdicts')).toHaveLength(1);
  });
});

describe('dataset hooks', () => {
  it('HK-05 useDeleteDataset removes the dataset and invalidates the list', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const { result, queryClient } = renderWithState(fake, () => useDeleteDataset());
    const id = tiny.dataset.id;
    // A dataset without runs (the fixture run is terminal, so deleting is allowed).
    queryClient.setQueryData(keys.datasets, [tiny.dataset]);
    queryClient.setQueryData(keys.dataset(id), tiny.dataset);

    await act(() => result.current.mutateAsync(id));
    expect(queryClient.getQueryData(keys.dataset(id))).toBeUndefined();
    expect(queryClient.getQueryState(keys.datasets)?.isInvalidated).toBe(true);
    await expect(fake.getDataset(id)).rejects.toMatchObject({ code: 'NOT_FOUND' });
  });

  it('HK-06 five settings changes within 400 ms make one preview request', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const settings = (n: number): AnalysisSettings => ({ n_perm: n });
    const { result, rerender } = renderWithState(
      fake,
      (s: AnalysisSettings) => useSpecPreview(tiny.dataset.id, s, true),
      { initialProps: settings(1) },
    );
    for (let n = 2; n <= 5; n += 1) {
      await act(() => new Promise((r) => setTimeout(r, PREVIEW_DEBOUNCE_MS / 8)));
      rerender(settings(n));
    }
    expect(result.current.settling).toBe(true);
    await waitFor(() => expect(result.current.query.data).toBeDefined());
    await act(() => new Promise((r) => setTimeout(r, PREVIEW_DEBOUNCE_MS + 100)));
    expect(fake.callsOf('previewSpecs')).toEqual([[tiny.dataset.id, settings(5)]]);
    expect(result.current.settling).toBe(false);
  });
});
