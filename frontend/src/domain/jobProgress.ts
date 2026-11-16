// A builder job's progress, folded from its events (builder spec 5.4): a validation job's four
// stages, or a discovery job's stages as they finish (docs/DISCOVERY_SPEC_CHANGES.md).
import type {
  JobEvent,
  JobStatus,
  Problem,
  Stage,
  StageResult,
  ValidationReport,
} from '../api/service';

export const STAGES: readonly Stage[] = ['spec', 'logic', 'build', 'conformance'];

export type StageStatus = 'WAITING' | 'RUNNING' | StageResult;

export interface StageRow {
  /** A validation's Stage, or a discovery job's: check, build_data, run_id, step_0 .., write, apply. */
  stage: string;
  status: StageStatus;
  durationMs: number | null;
}

export interface JobProgress {
  status: JobStatus;
  stages: StageRow[]; // validation: the four STAGES, in order; discovery: those finished
  checks: { check: string; passed: boolean }[]; // in arrival order
  error: Problem | null;
  /** Stages are listed as they finish (a discovery job; its steps are known only then). */
  open: boolean;
}

export function isJobTerminal(status: JobStatus): boolean {
  return status === 'SUCCEEDED' || status === 'FAILED' || status === 'CANCELLED';
}

export function beforeJobEvents(): JobProgress {
  return {
    status: 'QUEUED',
    stages: STAGES.map((stage) => ({ stage, status: 'WAITING', durationMs: null })),
    checks: [],
    error: null,
    open: false,
  };
}

/** Before a discovery job's events: no stage yet. */
export function beforeDiscoveryEvents(): JobProgress {
  return { status: 'QUEUED', stages: [], checks: [], error: null, open: true };
}

/** The first WAITING stage RUNNING, unless one already runs. */
function startNext(stages: StageRow[]): StageRow[] {
  if (stages.some((s) => s.status === 'RUNNING')) return stages;
  const next = stages.findIndex((s) => s.status === 'WAITING');
  return stages.map((s, i) => (i === next ? { ...s, status: 'RUNNING' } : s));
}

/**
 * The progress after one event; `p` is not changed. RUNNING starts the first stage; each
 * finished stage starts the next; at the terminal status a stage still running ends FAILED
 * (or SKIPPED when the job was cancelled). An event for an unknown stage changes nothing,
 * unless the progress is open: then the stage is added as it finished.
 */
export function applyJobEvent(p: JobProgress, e: JobEvent): JobProgress {
  switch (e.type) {
    case 'job.status': {
      const status = e.data.status;
      let stages = p.stages;
      if (status === 'RUNNING') stages = startNext(stages);
      if (isJobTerminal(status)) {
        const ended: StageStatus = status === 'CANCELLED' ? 'SKIPPED' : 'FAILED';
        stages = stages.map((s) => (s.status === 'RUNNING' ? { ...s, status: ended } : s));
      }
      return { ...p, status, stages };
    }
    case 'stage.finished': {
      const { stage, status, duration_ms: durationMs } = e.data;
      if (!p.stages.some((s) => s.stage === stage)) {
        return p.open ? { ...p, stages: [...p.stages, { stage, status, durationMs }] } : p;
      }
      const stages = p.stages.map((s) => (s.stage === stage ? { stage, status, durationMs } : s));
      return { ...p, stages: startNext(stages) };
    }
    case 'check.finished':
      return { ...p, checks: [...p.checks, { check: e.data.check, passed: e.data.passed }] };
    case 'job.error':
      return { ...p, error: e.data };
  }
}

/** The four stage rows of a finished report; a stage it does not list was SKIPPED. */
export function stagesOfReport(report: ValidationReport): StageRow[] {
  return STAGES.map((stage) => {
    const found = report.stages.find((s) => s.stage === stage);
    return found === undefined
      ? { stage, status: 'SKIPPED', durationMs: null }
      : { stage, status: found.status, durationMs: found.duration_ms };
  });
}
