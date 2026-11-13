// Live run state folded from the event stream (spec 5.4).
import type { Problem, Run, RunEvent, RunStatus, TaskStatus } from '../api/service';

export interface TaskRow {
  spec_id: string;
  task: string;
  hypothesis: string | null;
  status: TaskStatus;
  reason: string | null;
}

export interface RunProgress {
  status: RunStatus;
  tasksDone: number;
  tasksTotal: number;
  specsDone: number;
  specsTotal: number;
  lastEventId: number;
  tasks: TaskRow[];
  error: Problem | null;
}

const TERMINAL: ReadonlySet<RunStatus> = new Set<RunStatus>(['SUCCEEDED', 'FAILED', 'CANCELLED']);

export function isTerminal(status: RunStatus): boolean {
  return TERMINAL.has(status);
}

/** The state shown for a run DTO, before any event: its status, progress and error. */
export function fromRun(run: Run): RunProgress {
  const p = run.progress;
  return {
    status: run.status,
    tasksDone: p.tasks_done ?? 0,
    tasksTotal: p.tasks_total,
    specsDone: p.specs_done ?? 0,
    specsTotal: p.specs_total,
    lastEventId: 0,
    tasks: [],
    error: run.error ?? null,
  };
}

/**
 * The state the run's whole event log is replayed onto. The log starts at id 1 and counts
 * every task and spec, so the counts start at 0 whatever the DTO says (a page opened mid-run
 * would count them twice otherwise).
 */
export function beforeEvents(run: Run): RunProgress {
  return { ...fromRun(run), tasksDone: 0, specsDone: 0 };
}

/** Pure reducer; an event already applied (id <= lastEventId) returns the same object. */
export function applyEvent(state: RunProgress, e: RunEvent): RunProgress {
  if (e.id <= state.lastEventId) return state;
  const next = { ...state, lastEventId: e.id };
  switch (e.type) {
    case 'run.status':
      return { ...next, status: e.data.status };
    case 'task.finished':
      return { ...next, tasks: [...state.tasks, { ...e.data }], tasksDone: state.tasksDone + 1 };
    case 'spec.finished':
      return { ...next, specsDone: state.specsDone + 1 };
    case 'run.error':
      return { ...next, error: e.data };
  }
}

/** The state updated from a polled run DTO (used when the event stream failed). */
export function syncWithRun(state: RunProgress, run: Run): RunProgress {
  const polled = fromRun(run);
  return {
    ...state,
    status: polled.status,
    tasksDone: Math.max(state.tasksDone, polled.tasksDone),
    specsDone: Math.max(state.specsDone, polled.specsDone),
    error: polled.error ?? state.error,
  };
}

export function fraction(state: RunProgress): number {
  if (state.status === 'SUCCEEDED') return 1;
  return state.tasksTotal === 0 ? 0 : state.tasksDone / state.tasksTotal;
}

export interface SkipCount {
  reason: string;
  count: number;
}

/** SKIPPED tasks by reason, most frequent first (ties by reason). */
export function skippedSummary(state: RunProgress): SkipCount[] {
  const counts = new Map<string, number>();
  for (const t of state.tasks) {
    if (t.status !== 'SKIPPED') continue;
    const reason = t.reason ?? '';
    counts.set(reason, (counts.get(reason) ?? 0) + 1);
  }
  return [...counts]
    .map(([reason, count]) => ({ reason, count }))
    .sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason));
}
