// Step-pattern discovery as this app shows it (DS-24 in docs/DATA_SPEC_CHANGES.md). Discovery
// runs on a workflow's dataset and writes a learned set: the patterns it found and the cases it
// used. Naming the set in an analysis adds its patterns as markers and drops the runs of those
// cases, so no pattern is tested on the runs it was found on.
import type { Dataset, FeatureSelection, FeaturesUsed, Job, LearnedSetInfo } from '../api/client';

/** A learned set as offered for one workflow. */
export interface OfferedSet {
  set: LearnedSetInfo;
  /** Found on this very data (same manifest fingerprint), not on an earlier pull of it. */
  sameData: boolean;
  /** Patterns in the set. */
  nPatterns: number;
  /** Cases and runs discovery looked at, and the share and seed of the split (null: unknown). */
  cases: number | null;
  runs: number | null;
  share: number | null;
  seed: number | null;
  minSupport: number | null;
}

type Json = Record<string, unknown>;

const obj = (x: unknown): Json => (typeof x === 'object' && x !== null ? (x as Json) : {});
const num = (x: unknown): number | null => (typeof x === 'number' ? x : null);

/** What a set's discovery record says about its split. */
function describe(set: LearnedSetInfo, sameData: boolean): OfferedSet {
  const discovery = obj(set.discovery);
  const info = obj(discovery.info);
  const scheme = obj(discovery.scheme);
  return {
    set,
    sameData,
    nPatterns: set.features.length,
    cases: num(info.discovery_cases),
    runs: num(info.discovery_runs),
    share: num(scheme.share) ?? num(info.share),
    seed: num(scheme.seed) ?? num(info.seed),
    minSupport: num(info.min_support),
  };
}

/**
 * The learned sets of step patterns found on this workflow: those whose source is this
 * dataset id (the workflow's name in its manifest). A set found on an earlier pull of the same
 * workflow still applies (its cases are dropped by case), so it is offered after the sets found
 * on this data. Sets of other scorers or workflows are left out.
 */
export function setsFor(sets: readonly LearnedSetInfo[], ds: Dataset): OfferedSet[] {
  const mine = sets
    .filter((s) => s.scorer === 'workflow_strand')
    .filter((s) => obj(s.source).dataset_id === ds.dataset_id)
    .map((s) => describe(s, obj(s.source).manifest_fingerprint === ds.fingerprint));
  return [...mine.filter((o) => o.sameData), ...mine.filter((o) => !o.sameData)];
}

/** The features of an analysis: the default spec with these learned sets (none: undefined). */
export function selection(setIds: readonly string[]): FeatureSelection | undefined {
  return setIds.length === 0 ? undefined : { learned_sets: [...setIds] };
}

/** Runs left out because discovery used their cases: summed over the sets. */
export function heldBack(used: FeaturesUsed | null | undefined): number {
  return Object.values(used?.exclusions ?? {}).reduce(
    (n, e) => n + (e.dropped ?? 0) + (e.masked ?? 0),
    0,
  );
}

/** The sets an earlier analysis used that are still offered: the default choice. */
export function lastUsed(
  runs: readonly { created_at: string; features?: FeaturesUsed | null }[],
  offered: readonly OfferedSet[],
): string[] {
  const ids = new Set(offered.map((o) => o.set.id));
  const newest = [...runs].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  return (newest?.features?.learned_sets ?? []).filter((id) => ids.has(id));
}

export type JobOutcome =
  | { state: 'running' }
  | { state: 'found'; setId: string }
  | { state: 'failed'; message: string };

/** Where a step-discovery job stands, from GET /jobs/{id}. */
export function jobOutcome(job: Job): JobOutcome {
  if (job.status === 'QUEUED' || job.status === 'RUNNING') return { state: 'running' };
  const setId = obj(job.result).learned_set;
  if (job.status === 'SUCCEEDED' && typeof setId === 'string') return { state: 'found', setId };
  if (job.status === 'CANCELLED') return { state: 'failed', message: 'The search was cancelled.' };
  return { state: 'failed', message: failureText(job.problem?.detail ?? '') };
}

/** A discovery failure in plain words; the detail stays for the specific cases. */
export function failureText(detail: string): string {
  if (/no pattern/i.test(detail)) {
    return 'No step pattern was frequent enough. Lower the minimum support, or give discovery a larger share of the cases.';
  }
  if (/no case for discovery or for testing/i.test(detail)) {
    return 'The split left no case on one side. Choose a share between the extremes.';
  }
  if (/the runs have no steps/i.test(detail)) {
    return 'The runs carry no steps to search. Pull them again with “Keep the steps of each run”.';
  }
  return detail || 'The search failed.';
}
