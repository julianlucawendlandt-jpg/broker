// HK-07 to HK-14 (builder spec 9.3): autosave, job progress, validation, preview, publish.
import { act, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { DraftInfo } from '../../src/api/service';
import {
  AUTOSAVE_MS,
  useEditorBuffer,
  useFeaturePreview,
  useJobProgress,
  usePublishDraft,
  useValidation,
} from '../../src/state/builder-hooks';
import { POLL_MS } from '../../src/state/hooks';
import { keys } from '../../src/state/keys';
import { FakeAnalysisService, problem } from '../fake-service';
import { renderWithState } from '../render';
import { builder } from '../tiny-builder';

const ID = builder.draft.id;
const SPEC = 'adapter.yaml';
const pause = (ms: number) => act(() => new Promise((r) => setTimeout(r, ms)));

/** The fake's putDraftFile held until `release()`, counting saves in flight at once. */
function gated(fake: FakeAnalysisService) {
  const put = fake.putDraftFile.bind(fake);
  const gate = { release: (): void => undefined, inflight: 0, most: 0 };
  fake.putDraftFile = async (...args) => {
    gate.inflight += 1;
    gate.most = Math.max(gate.most, gate.inflight);
    await new Promise<void>((resolve) => (gate.release = resolve));
    gate.inflight -= 1;
    return put(...args);
  };
  return gate;
}

async function openBuffer(fake: FakeAnalysisService) {
  const view = renderWithState(fake, () => useEditorBuffer(ID, SPEC));
  await waitFor(() => expect(view.result.current.status).toBe('SAVED'));
  return view;
}

const puts = (fake: FakeAnalysisService) => fake.callsOf('putDraftFile').map((args) => args[2]);

afterEach(() => vi.useRealTimers());

describe('useEditorBuffer', () => {
  it('HK-07 five edits within 800 ms make one save of the last text', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { result, queryClient } = await openBuffer(fake);
    for (const n of [1, 2, 3, 4, 5]) {
      act(() => result.current.edit(`text ${n}`));
      await pause(AUTOSAVE_MS / 8);
    }
    expect(result.current.status).toBe('UNSAVED');
    await waitFor(() => expect(result.current.status).toBe('SAVED'));
    expect(puts(fake)).toEqual(['text 5']);
    const draft = queryClient.getQueryData<DraftInfo>(keys.draft(ID));
    expect(draft?.content_hash).toBe((await fake.getDraft(ID)).content_hash);
  });

  it('HK-08 an edit during a save is saved once after it; saves never overlap', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const gate = gated(fake);
    const { result } = await openBuffer(fake);
    act(() => result.current.edit('first'));
    await waitFor(() => expect(result.current.status).toBe('SAVING'), { timeout: 2000 });
    act(() => result.current.edit('second'));
    await pause(AUTOSAVE_MS * 1.5); // the first save is still held
    expect(puts(fake)).toEqual([]);
    act(() => gate.release());
    await waitFor(() => expect(puts(fake)).toEqual(['first']));
    expect(result.current.status).toBe('UNSAVED');
    await waitFor(() => expect(result.current.status).toBe('SAVING'), { timeout: 2000 });
    act(() => gate.release());
    await waitFor(() => expect(result.current.status).toBe('SAVED'));
    expect(puts(fake)).toEqual(['first', 'second']);
    expect(gate.most).toBe(1);
  });

  it('HK-09 flush resolves once the server has the text, and rejects with the save error', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { result } = await openBuffer(fake);
    act(() => result.current.edit('flushed'));
    await act(() => result.current.flush());
    expect((await fake.getDraftFile(ID, SPEC)).text).toBe('flushed');
    expect(result.current.status).toBe('SAVED');

    fake.failNext('putDraftFile', problem(413, 'UPLOAD_TOO_LARGE', 'too big'));
    act(() => result.current.edit('too big'));
    let failure: unknown;
    await act(() => result.current.flush().catch((e: unknown) => (failure = e)));
    expect(failure).toMatchObject({ code: 'UPLOAD_TOO_LARGE' });
    expect([result.current.status, result.current.text]).toEqual(['ERROR', 'too big']);
    await pause(AUTOSAVE_MS * 1.5); // a failed text is not saved again on its own
    expect(puts(fake)).toEqual(['flushed', 'too big']);
    await act(() => result.current.flush());
    expect(result.current.status).toBe('SAVED');
  });
});

describe('useJobProgress', () => {
  it('HK-10 follows a job to SUCCEEDED, closes the stream and refreshes the draft', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { job_id: job } = await fake.validateDraft(ID);
    const { result, queryClient } = renderWithState(fake, () => useJobProgress(ID, job));
    queryClient.setQueryData(keys.validation(ID), null);
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    expect(result.current?.stages[0]?.status).toBe('RUNNING');

    act(() => fake.advanceJob(job, builder.jobPassed.length));
    await waitFor(() => expect(result.current?.status).toBe('SUCCEEDED'));
    expect(result.current?.checks).toHaveLength(7);
    expect(fake.openSubscriptions).toBe(0);
    expect(queryClient.getQueryState(keys.validation(ID))?.isInvalidated).toBe(true);
    await waitFor(() =>
      expect(queryClient.getQueryData<DraftInfo>(keys.draft(ID))?.last_validation?.job_id).toBe(
        job,
      ),
    );
  });

  it('HK-10 unmounting mid-job closes the stream', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { job_id: job } = await fake.validateDraft(ID);
    const { unmount } = renderWithState(fake, () => useJobProgress(ID, job));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    act(() => fake.advanceJob(job, 3));
    unmount();
    expect(fake.openSubscriptions).toBe(0);
  });

  it('HK-11 a failed stream falls back to polling the draft until the job is its last', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = FakeAnalysisService.tinyBuilder();
    const { job_id: job } = await fake.validateDraft(ID);
    const { result } = renderWithState(fake, () => useJobProgress(ID, job));
    await waitFor(() => expect(fake.openSubscriptions).toBe(1));
    act(() => fake.failStream(job));
    expect(fake.openSubscriptions).toBe(0);
    const before = fake.callsOf('getDraft').length;
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    expect(fake.callsOf('getDraft').length).toBeGreaterThan(before);
    expect(result.current?.status).toBe('RUNNING');

    act(() => fake.advanceJob(job, builder.jobPassed.length)); // nobody listens
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await waitFor(() => expect(result.current?.status).toBe('SUCCEEDED'));
    const polls = fake.callsOf('getDraft').length;
    await act(() => vi.advanceTimersByTimeAsync(3 * POLL_MS));
    expect(fake.callsOf('getDraft').length).toBe(polls);
  });
});

describe('validation, preview and publish', () => {
  it('HK-12 useValidation is null on 409 and does not retry it', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { result } = renderWithState(fake, () => useValidation(ID));
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data).toBeNull();
    expect(fake.callsOf('getValidation')).toHaveLength(1);
  });

  it('HK-13 a preview of hash A is not current once the draft has hash B', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { result, rerender } = renderWithState(
      fake,
      ({ hash, enabled }: { hash: string; enabled: boolean }) =>
        useFeaturePreview(ID, 'uaug_oof', 5, hash, enabled),
      { initialProps: { hash: 'A', enabled: true } },
    );
    await waitFor(() => expect(result.current.data?.units).toHaveLength(5));
    rerender({ hash: 'B', enabled: false });
    expect(result.current.data).toBeUndefined();
    rerender({ hash: 'A', enabled: false });
    expect(result.current.data?.feature).toBe('uaug_oof');
    expect(fake.callsOf('previewFeature')).toHaveLength(1);
  });

  it('HK-14 publishing invalidates the adapters, the adapter, its versions and the drafts', async () => {
    const fake = FakeAnalysisService.tinyBuilder();
    const { job_id: job } = await fake.validateDraft(ID);
    fake.advanceJob(job, builder.jobPassed.length);
    const { result, queryClient } = renderWithState(fake, () => usePublishDraft(ID));
    const name = builder.draft.name;
    const cached = [keys.adapters, keys.adapter(name), keys.adapterVersions(name), keys.drafts];
    for (const key of cached) queryClient.setQueryData(key, []);

    await act(() => result.current.mutateAsync());
    for (const key of cached) expect(queryClient.getQueryState(key)?.isInvalidated).toBe(true);
    expect((await fake.listAdapters()).map((a) => a.name)).toContain(name);
  });
});
