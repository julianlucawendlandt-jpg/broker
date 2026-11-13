import { describe, expect, it } from 'vitest';

import type { RunEvent } from '../../src/api/service';
import {
  applyEvent,
  beforeEvents,
  fraction,
  fromRun,
  isTerminal,
  skippedSummary,
  syncWithRun,
  type RunProgress,
} from '../../src/domain/progress';
import { copy, failedLog, tiny } from '../tiny-ribo';

const foldAll = (state: RunProgress, events: readonly RunEvent[]) =>
  events.reduce(applyEvent, state);

describe('progress', () => {
  it('PR-01 the fixture log folds to a finished run', () => {
    const state = foldAll(fromRun(tiny.runCreated), tiny.events);
    expect(state.status).toBe('SUCCEEDED');
    expect([state.tasksDone, state.specsDone, state.tasks.length]).toEqual([18, 1, 18]);
    expect(state.lastEventId).toBe(22);
    expect(fraction(state)).toBe(1);
  });

  it('PR-02 an event applied twice changes nothing', () => {
    let state = fromRun(tiny.runCreated);
    for (const e of tiny.events) {
      const once = applyEvent(state, e);
      expect(applyEvent(once, e)).toBe(once);
      state = once;
    }
  });

  it('PR-03 run.error then FAILED', () => {
    const state = foldAll(fromRun(tiny.runCreated), failedLog());
    expect(state.status).toBe('FAILED');
    expect(state.error?.detail).toBe('RuntimeError: planner broke');
    expect(state.tasks).toHaveLength(8);
    expect(isTerminal(state.status)).toBe(true);
    expect(['QUEUED', 'RUNNING'].map((s) => isTerminal(s as 'QUEUED'))).toEqual([false, false]);
    expect(['SUCCEEDED', 'CANCELLED'].map((s) => isTerminal(s as 'SUCCEEDED'))).toEqual([
      true,
      true,
    ]);
  });

  it('PR-04 skippedSummary counts by reason, most frequent first', () => {
    const task = (id: number, reason: string, status: 'SKIPPED' | 'RAN' = 'SKIPPED'): RunEvent => ({
      id,
      type: 'task.finished',
      data: { spec_id: 's', task: 'T6', hypothesis: 'AUG', status, reason },
    });
    const state = foldAll(fromRun(tiny.runCreated), [
      task(1, 'NO_PLANT'),
      task(2, 'NO_DISPERSION'),
      task(3, 'NO_PLANT'),
      task(4, 'ANY', 'RAN'),
      task(5, 'NO_CROSS_PAIR'),
    ]);
    expect(skippedSummary(state)).toEqual([
      { reason: 'NO_PLANT', count: 2 },
      { reason: 'NO_CROSS_PAIR', count: 1 },
      { reason: 'NO_DISPERSION', count: 1 },
    ]);
  });

  it('fromRun takes the DTO progress; beforeEvents starts the counts at 0', () => {
    const mid = { ...copy(tiny.runFinished), status: 'RUNNING' as const };
    expect(fromRun(mid)).toMatchObject({ tasksDone: 18, specsDone: 1, tasksTotal: 18 });
    const replayed = foldAll(beforeEvents(mid), tiny.events.slice(0, 12));
    expect(replayed.tasksDone).toBe(10);
  });

  it('fraction', () => {
    const state = fromRun(tiny.runCreated);
    expect(fraction(state)).toBe(0);
    expect(fraction({ ...state, tasksDone: 9 })).toBe(0.5);
    expect(fraction({ ...state, tasksTotal: 0 })).toBe(0);
  });

  it('syncWithRun takes the polled status and never lowers a count', () => {
    const state = foldAll(beforeEvents(tiny.runCreated), tiny.events.slice(0, 5));
    const polled = syncWithRun(state, tiny.runFinished);
    expect(polled).toMatchObject({ status: 'SUCCEEDED', tasksDone: 18, specsDone: 1 });
    expect(polled.tasks).toBe(state.tasks);
    const behind = syncWithRun({ ...state, tasksDone: 20 }, tiny.runCreated);
    expect(behind.tasksDone).toBe(20);
  });
});
