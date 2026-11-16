// Feature discovery's domain units (discovery spec 10.4): DD-01 to DD-08, the owned entries of
// the outline (YA-04) and the progress of a discovery job (JP-04), on the captured demo.
import { describe, expect, it } from 'vitest';

import type { CandidateRow, DiscoveryState, DraftInfo, Selection } from '../../src/api/service';
import { outline } from '../../src/domain/adapterYaml';
import {
  allowedSchemes,
  candidateRecords,
  consumptionText,
  discoveryStatus,
  initialValues,
  isOwned,
  paramsFormModel,
  paramsOf,
  rerunRequest,
  scoreText,
  selectionValid,
  shownIn,
  UnsupportedSchema,
  weakCostText,
  weakSelected,
} from '../../src/domain/discovery';
import { applyJobEvent, beforeDiscoveryEvents } from '../../src/domain/jobProgress';
import { featureRecords, summaryFacts } from '../../src/domain/validation';
import { discovery } from '../tiny-discovery';
import { copy } from '../tiny-ribo';

const APPLIED = discovery.filesApplied['adapter.yaml'] ?? '';

function row(key: string, status: CandidateRow['status']): CandidateRow {
  return {
    key,
    label: key,
    status,
    drop_reason: status === 'DROPPED' ? 'CONSTANT' : null,
    strength: status === 'DROPPED' ? null : 0.9,
    strength_by_step: [],
    first_step: 0,
    score: 1,
    support: 10,
    feature_name_preview: status === 'DROPPED' ? null : `disc_${key}`,
  };
}

// In final order: STRONG first, then WEAK; a dropped one last.
const ROWS = [row('a', 'STRONG'), row('b', 'STRONG'), row('c', 'WEAK'), row('d', 'DROPPED')];

const SCHEMA = {
  type: 'object',
  properties: {
    k: { type: 'integer', title: 'k-mer length', minimum: 3, maximum: 8 },
    alpha: { type: 'number', description: 'Smoothing', minimum: 0 },
    both: { type: 'boolean' },
    mode: { type: 'string', enum: ['fast', 'exact'] },
  },
  required: ['k'],
  additionalProperties: false,
};

describe('discovery', () => {
  it('DD-01 isOwned: an origin or a learned source', () => {
    expect(isOwned({ name: 'x', origin: { run: 'r', key: 'k' } })).toBe(true);
    expect(isOwned({ name: 'x', source: { learned: { file: 'learned/x.json' } } })).toBe(true);
    expect(isOwned({ name: 'x', source: { column: 'x' } })).toBe(false);
    expect([isOwned(null), isOwned('x'), isOwned([])]).toEqual([false, false, false]);
  });

  it('DD-02 paramsFormModel: fields in schema order with defaults; initialValues; paramsOf', () => {
    const fields = paramsFormModel(SCHEMA, { k: 5, mode: 'nope', both: 1 });
    expect(fields).toEqual([
      {
        name: 'k',
        label: 'k-mer length',
        description: null,
        required: true,
        kind: 'integer',
        default: 5,
        min: 3,
        max: 8,
      },
      {
        name: 'alpha',
        label: 'alpha',
        description: 'Smoothing',
        required: false,
        kind: 'number',
        default: null,
        min: 0,
        max: null,
      },
      {
        name: 'both',
        label: 'both',
        description: null,
        required: false,
        kind: 'boolean',
        default: null,
      },
      {
        name: 'mode',
        label: 'mode',
        description: null,
        required: false,
        kind: 'enum',
        options: ['fast', 'exact'],
        default: null,
      },
    ]);
    const values = initialValues(fields);
    expect(values).toEqual({ k: '5', alpha: '', both: false, mode: 'fast' });
    expect(paramsOf(fields, values)).toEqual({
      ok: true,
      params: { k: 5, both: false, mode: 'fast' }, // an empty optional number is left out
    });
    expect(paramsOf(fields, { ...values, k: '9', alpha: '-1' })).toEqual({
      ok: false,
      problems: ['k-mer length: in 3 .. 8', 'alpha: in 0 .. ∞'],
    });
    expect(paramsOf(fields, { ...values, k: '4.5' })).toEqual({
      ok: false,
      problems: ['k-mer length: an integer in 3 .. 8'],
    });
    expect(paramsOf(fields, { ...values, k: ' ' })).toEqual({
      ok: false,
      problems: ['k-mer length: required'],
    });
    expect(paramsFormModel({ type: 'object' }, {})).toEqual([]); // test_fixed's schema
  });

  it('DD-03 paramsFormModel refuses what the server refuses (schema_problems)', () => {
    const refused = (schema: unknown) => {
      try {
        paramsFormModel(schema, {});
      } catch (e) {
        if (e instanceof UnsupportedSchema) return e.problems;
        throw e;
      }
      return [];
    };
    expect(refused({ type: 'array' })).toHaveLength(1);
    expect(refused({ type: 'object', properties: [] })).toEqual(['properties: not a mapping']);
    expect(refused({ type: 'object', $defs: {}, additionalProperties: true })).toEqual([
      '$defs: unsupported keyword',
      'additionalProperties: only false is supported',
    ]);
    expect(
      refused({ type: 'object', properties: { a: { type: 'number' } }, required: ['b'] }),
    ).toEqual(['required: must list declared properties']);
    expect(
      refused({
        type: 'object',
        properties: {
          a: { type: 'array' },
          b: { type: 'number', default: 1 },
          c: { type: 'string' },
          d: { type: 'integer', enum: [1] },
          e: { type: 'boolean', minimum: 0 },
        },
      }),
    ).toEqual([
      'properties.a: type must be number, integer, boolean or string',
      'properties.b.default: unsupported keyword',
      'properties.c: a string needs a non-empty enum of strings',
      'properties.d.enum: only a string takes an enum',
      'properties.e: a boolean has no minimum or maximum',
    ]);
  });

  it('DD-04 allowedSchemes: adaptive, blind, then others by name; never insample', () => {
    const info = copy(discovery.modules[0]!);
    expect(
      allowedSchemes({
        ...info,
        allowed_schemes: ['zeta', 'insample', 'blind', 'adaptive', 'alpha'],
      }),
    ).toEqual(['adaptive', 'blind', 'alpha', 'zeta']);
    const fixed = discovery.modules.find((m) => m.name === 'test_fixed')!;
    expect(allowedSchemes(fixed)).toEqual(['adaptive']); // it sees profiles: no blind
  });

  it('DD-05 selectionValid decides as apply_run does', () => {
    const check = (s: Selection) => selectionValid(ROWS, s);
    expect(check({ kind: 'all_strong' })).toEqual({ ok: true, keys: ['a', 'b'] });
    expect(check({ kind: 'all_strong', include_weak: true })).toEqual({
      ok: true,
      keys: ['a', 'b', 'c'],
    });
    expect(check({ kind: 'top_n', n: 2 })).toEqual({ ok: true, keys: ['a', 'b'] });
    expect(check({ kind: 'top_n', n: 3 })).toMatchObject({ ok: false });
    expect(check({ kind: 'top_n', n: 9, include_weak: true })).toEqual({
      ok: true,
      keys: ['a', 'b', 'c'],
    });
    expect(check({ kind: 'top_n', n: 0 })).toMatchObject({ ok: false });
    expect(check({ kind: 'keys', keys: ['c', 'a', 'c'] })).toEqual({ ok: true, keys: ['c', 'a'] });
    expect(check({ kind: 'keys', keys: ['d'] })).toEqual({ ok: false, reason: 'd was dropped' });
    expect(check({ kind: 'keys', keys: ['z'] })).toEqual({
      ok: false,
      reason: 'z is not a candidate of the run',
    });
    expect(check({ kind: 'keys', keys: [] })).toEqual({
      ok: false,
      reason: 'the selection holds no candidate',
    });
    const strong = discovery.runDetail.candidates;
    expect(selectionValid(strong, { kind: 'all_strong' })).toEqual({
      ok: true,
      keys: discovery.draftApplied.discovery?.applied_keys,
    });
  });

  it('DD-06 weakSelected and the multiple-testing cost it states', () => {
    expect(weakSelected(ROWS, ['a', 'c'])).toBe(1);
    expect(weakSelected(ROWS, ['a', 'b'])).toBe(0);
    expect(weakCostText(0)).toBeNull();
    expect(weakCostText(1)).toMatch(/^Adds 1 WEAK candidate: each is one more hypothesis/);
    expect(weakCostText(2)).toMatch(/^Adds 2 WEAK candidates:/);
  });

  it('DD-07 discoveryStatus: each of the seven, in order', () => {
    const status = (draft: Partial<DraftInfo>, state: DiscoveryState) =>
      discoveryStatus({ ...discovery.draftData, ...draft }, state);
    const empty: DiscoveryState = { data: null, applied: null, runs: [] };
    const job = { job_id: 'job_1', kind: 'discover' as const };
    expect(status({ discovery_data: null }, empty)).toBe('NONE');
    expect(status({}, { ...empty, data: discovery.draftData.discovery_data })).toBe('READY');
    expect(status({ active_job: job }, discovery.stateProposed)).toBe('RUNNING');
    expect(status({ active_job: { ...job, kind: 'validate' } }, discovery.stateProposed)).toBe(
      'PROPOSED',
    );
    expect(status({ discovery_data: null }, discovery.stateProposed)).toBe('NO_DATA');
    expect(status({ discovery: discovery.draftApplied.discovery }, discovery.stateApplied)).toBe(
      'APPLIED',
    );
    expect(status({ discovery: discovery.draftStale.discovery }, discovery.stateStale)).toBe(
      'STALE',
    );
    const newestStale = copy(discovery.stateProposed);
    newestStale.runs[0]!.stale = true;
    expect(status({}, newestStale)).toBe('STALE');
  });

  it('DD-08 a run review: candidate rows, consumption, and the request that re-runs it', () => {
    const detail = discovery.runDetail;
    expect(candidateRecords(detail.candidates)[0]).toEqual({
      key: 'kmer:ATGAT',
      label: 'k-mer ATGAT',
      status: 'STRONG',
      strength: 1,
      first_step: 0,
      score: 0,
      support: 0,
      feature: 'disc_kmer_atgat',
    });
    expect(candidateRecords([row('d', 'DROPPED')])[0]?.status).toBe('DROPPED (CONSTANT)');
    expect(consumptionText(detail.consumption)).toBe(
      'Used 80% of the discovery units (1360) in 1 step; it stopped because it reached the cap.',
    );
    const request = rerunRequest(detail);
    expect(request).toEqual({
      module: 'test_fixed',
      params: {},
      scheme: {
        type: 'adaptive',
        seed: 7,
        cap: 0.8,
        schedule: [0.8],
        strength: { b: 5, method: 'stability', subsample: 0.8, threshold: 0.8 },
        saturation_tol: 0.05,
        redundancy_rho: 0.9,
      },
      sequence_field: 'seq',
    });
    // A run recorded before EC-08 has no redundancy_rho: its request leaves it to the default.
    const { redundancy_rho: _, ...older } = detail.scheme;
    expect(rerunRequest({ ...detail, scheme: older }).scheme).not.toHaveProperty('redundancy_rho');
    // A blind run records one step of every unit (cap 1): its request leaves both out.
    const blind = { ...detail, scheme: { ...detail.scheme, type: 'blind', cap: 1, schedule: [1] } };
    expect(rerunRequest(blind).scheme).not.toHaveProperty('cap');
    expect(rerunRequest(blind).scheme).not.toHaveProperty('schedule');
  });

  it("a run's score is described by its module, while the service offers it", () => {
    expect(scoreText(discovery.modules, 'test_fixed')).toBe(
      'Score: The score given with each fixed candidate.',
    );
    expect(scoreText(discovery.modules, 'gone')).toBeNull();
  });

  it('the hypotheses mode filters entries by ownership', () => {
    expect([shownIn('manual', false), shownIn('manual', true)]).toEqual([true, false]);
    expect([shownIn('discovered', false), shownIn('discovered', true)]).toEqual([false, true]);
    expect([shownIn('both', false), shownIn('both', true)]).toEqual([true, true]);
  });
});

describe('discovered entries in adapter.yaml', () => {
  it('YA-04 outline lists the owned features and catalog entries with the lines they span', () => {
    const lines = APPLIED.split('\n');
    const first = (s: string) => lines.indexOf(s) + 1;
    const o = outline(APPLIED);
    expect(o.owned.map((s) => s.name)).toEqual([
      'disc_kmer_atgat',
      'disc_kmer_ctgac',
      'disc_kmer_gcgcg',
      'DISC_KMER_ATGAT',
      'DISC_KMER_CTGAC',
      'DISC_KMER_GCGCG',
    ]);
    const atgat = o.owned[0]!;
    expect(atgat.line).toBe(first('  - name: disc_kmer_atgat'));
    expect(atgat.end).toBe(first('  - name: disc_kmer_ctgac') - 1); // through `status: STRONG`
    expect(lines[atgat.end - 1]).toBe('      status: STRONG');
    // The hand-written entries are not owned; an outline without discovery has none.
    expect(o.features.map((f) => f.name).slice(0, 2)).toEqual(['fraction', 'last3']);
    expect(outline(discovery.filesApplied['adapter.yaml']!.split('\nfeatures:')[0]!).owned).toEqual(
      [],
    );
  });
});

describe('a validation report with applied discovery', () => {
  it('names the overlap of the fixture with the run and the units each learned feature drops', () => {
    const summary = copy(discovery.reportApplied.dataset!);
    const run = discovery.runDetail.run_id;
    expect(summaryFacts(summary).at(-1)).toEqual({
      label: 'Discovery overlap',
      value: `no fixture unit was used by discovery run ${run}`,
    });
    summary.discovery_overlap = { run, n_overlap: 4, fraction: 0.1, independent: false };
    expect(summaryFacts(summary).at(-1)?.value).toBe(
      `4 fixture units were used by discovery run ${run}`,
    );
    const learned = summary.features.find((f) => f.name === 'disc_kmer_atgat')!;
    expect(featureRecords(summary).find((r) => r.name === 'disc_kmer_atgat')?.dropped).toBe('');
    learned.dropped = { SEQ_TOO_SHORT: 0, USED_FOR_DISCOVERY: 4 };
    expect(featureRecords(summary).find((r) => r.name === 'disc_kmer_atgat')?.dropped).toBe(
      'USED_FOR_DISCOVERY 4',
    );
  });
});

describe('discovery job progress', () => {
  it('JP-04 a discovery log adds each stage as it finishes, run_id and steps included', () => {
    const p = discovery.jobReview.reduce(applyJobEvent, beforeDiscoveryEvents());
    expect(p.status).toBe('SUCCEEDED');
    expect(p.stages.map((s) => [s.stage, s.status])).toEqual([
      ['check', 'OK'],
      ['build_data', 'OK'],
      ['run_id', 'OK'],
      ['step_0', 'OK'],
      ['write', 'OK'],
    ]);
    expect([p.checks, p.error]).toEqual([[], null]);
  });
});
