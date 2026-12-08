import { describe, expect, it } from 'vitest';
import type { Dataset, FeaturesUsed, Job, LearnedSetInfo } from '../../src/api/client';
import {
  failureText,
  heldBack,
  jobOutcome,
  lastUsed,
  selection,
  setsFor,
} from '../../src/domain/discovery';

// A learned set as GET /learned-sets returns one for step discovery (fields as the service
// writes them: data/stepdiscovery.py).
function set(id: string, datasetId: string, fingerprint: string, scorer = 'workflow_strand'): LearnedSetInfo {
  return {
    id,
    adapter: 'workflow_runs',
    unit_contract: 'builtin:workflow_runs:1.0.0',
    scorer,
    exclusion: 'DROP',
    consumption_key: 'meta:case',
    n_consumed: 18,
    outcome_blind: false,
    source: { dataset_id: datasetId, manifest_fingerprint: fingerprint },
    discovery: {
      info: { discovery_cases: 18, discovery_runs: 54, min_support: 2, share: 0.5, seed: 0 },
      scheme: { type: 'case_split', share: 0.5, seed: 0 },
    },
    features: [
      { name: 'step.step: [Input > Lookup > Answer]', label: 'step: [Input > Lookup > Answer]', support: 32 },
      { name: 'step.found: [true > N/A > N/A]', label: 'found: [true > N/A > N/A]', support: 16 },
    ],
  };
}

const DS = { id: 'ds_1', dataset_id: 'wf', fingerprint: 'fp_now' } as Dataset;

describe('setsFor', () => {
  it('offers the step-pattern sets of this workflow, those of this data first', () => {
    const offered = setsFor(
      [
        set('ls_old', 'wf', 'fp_before'),
        set('ls_other', 'other_wf', 'fp_now'),
        set('ls_seq', 'wf', 'fp_now', 'sequence'),
        set('ls_now', 'wf', 'fp_now'),
      ],
      DS,
    );
    expect(offered.map((o) => [o.set.id, o.sameData])).toEqual([
      ['ls_now', true],
      ['ls_old', false],
    ]);
    expect(offered[0]).toMatchObject({
      nPatterns: 2,
      cases: 18,
      runs: 54,
      share: 0.5,
      seed: 0,
      minSupport: 2,
    });
  });
});

describe('selection and heldBack', () => {
  it('names the sets, or nothing for none', () => {
    expect(selection([])).toBeUndefined();
    expect(selection(['ls_a', 'ls_b'])).toEqual({ learned_sets: ['ls_a', 'ls_b'] });
  });

  it('sums the runs every set dropped or masked', () => {
    const used = {
      learned_sets: ['a', 'b'],
      exclusions: { a: { masked: 0, dropped: 54 }, b: { masked: 3, dropped: 0 } },
    } as unknown as FeaturesUsed;
    expect(heldBack(used)).toBe(57);
    expect(heldBack(null)).toBe(0);
  });
});

describe('lastUsed', () => {
  it('takes the sets of the newest analysis that are still offered', () => {
    const offered = setsFor([set('ls_now', 'wf', 'fp_now')], DS);
    const runs = [
      { created_at: '2026-01-01T00:00:00Z', features: { learned_sets: ['ls_gone'] } as FeaturesUsed },
      { created_at: '2026-02-01T00:00:00Z', features: { learned_sets: ['ls_now', 'ls_gone'] } as FeaturesUsed },
    ];
    expect(lastUsed(runs, offered)).toEqual(['ls_now']);
    expect(lastUsed([], offered)).toEqual([]);
  });
});

describe('jobOutcome', () => {
  const job = (status: Job['status'], result: Job['result'] = null, detail?: string): Job => ({
    id: 'job_1',
    kind: 'step_discovery',
    subject: 'ds_1',
    status,
    result,
    problem: detail ? ({ code: 'REQUEST_INVALID', detail } as Job['problem']) : null,
  });

  it('reads running, the set found, and failures in plain words', () => {
    expect(jobOutcome(job('RUNNING'))).toEqual({ state: 'running' });
    expect(jobOutcome(job('QUEUED'))).toEqual({ state: 'running' });
    expect(jobOutcome(job('SUCCEEDED', { learned_set: 'ls_new' }))).toEqual({
      state: 'found',
      setId: 'ls_new',
    });
    const none = jobOutcome(job('FAILED', null, 'step discovery found no pattern; nothing to write'));
    expect(none).toMatchObject({ state: 'failed' });
    expect(none.state === 'failed' && none.message).toMatch(/Lower the minimum support/);
  });

  it('turns the service messages into advice', () => {
    expect(failureText('the runs have no steps')).toMatch(/Keep the steps of each run/);
    expect(
      failureText('the split left no case for discovery or for testing; change the share or the seed'),
    ).toMatch(/share/);
    expect(failureText('something else')).toBe('something else');
  });
});
