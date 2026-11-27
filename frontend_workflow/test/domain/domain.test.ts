import { describe, expect, it } from 'vitest';
import type { Verdict } from '../../src/api/client';
import {
  findings,
  holm,
  likelihoodGain,
  oddsRatio,
  outcomeOf,
  permutationsNeeded,
} from '../../src/domain/findings';
import { parseMarker } from '../../src/domain/markers';

describe('holm', () => {
  it('matches core/verdict.py holm', () => {
    // Reference values from core.verdict.holm on the same input.
    const p = new Map([
      ['a', 0.01],
      ['b', 0.04],
      ['c', 0.03],
      ['d', 0.2],
      ['e', 0.0014285714285714286],
      ['f', 0.0014285714285714286],
    ]);
    const want = { e: 0.008571428571428572, f: 0.008571428571428572, a: 0.04, c: 0.09, b: 0.09, d: 0.2 };
    const got = holm(p);
    for (const [h, q] of Object.entries(want)) expect(got.get(h)).toBeCloseTo(q, 15);
  });
});

describe('permutationsNeeded', () => {
  // The cases of test_holm_raises_the_permutations_until_alpha_is_reachable (core).
  it.each([
    [2, 0.05, 19, 39],
    [6, 0.05, 99, 119],
    [36, 0.05, 99, 719],
    [36, 0.05, 999, 999],
    [3, 0.01, 99, 299],
    [1, 0.05, 9, 19],
  ])('m=%i alpha=%f n_perm=%i -> %i', (m, alpha, n, want) => {
    expect(permutationsNeeded(m, alpha, n)).toBe(want);
  });
});

describe('parseMarker', () => {
  it('reads case inputs', () => {
    expect(parseMarker('case.language=de')).toMatchObject({ kind: 'input', subject: 'language = de' });
    expect(parseMarker('case.pages>3')).toMatchObject({ kind: 'input', subject: 'pages > 3' });
    expect(parseMarker('case.doc_type')).toMatchObject({ kind: 'input', subject: 'doc_type' });
    expect(parseMarker('version').kind).toBe('version');
  });

  it('reads node paths and step values', () => {
    const path = parseMarker('step.step: [Answer Valid? > Invoice Agent (retry)]');
    expect(path.kind).toBe('path');
    expect(path.sequence?.map((t) => t.raw)).toEqual(['Answer Valid?', 'Invoice Agent (retry)']);
    const data = parseMarker('step.out.valid: [N/A > false > N/A]');
    expect(data).toMatchObject({ kind: 'data', subject: 'out.valid' });
    expect(data.sequence?.map((t) => t.kind)).toEqual(['absent', 'value', 'absent']);
    const text = parseMarker('step.out.text: [N/A > N/A > <text Mt>]');
    expect(text.sequence?.[2]?.note).toBe('a text of 20 to 199 characters, mostly not digits');
  });

  it('reads gapped pairs and suffixes', () => {
    const g = parseMarker('step.step: [Check Answer] then [gpt-4o-mini] 2-3 steps later');
    expect(g.then).toMatchObject({ gap: '2-3' });
    expect(g.then?.second.map((t) => t.raw)).toEqual(['gpt-4o-mini']);
    const s = parseMarker('step.tool_out.response: [9] #2');
    expect(s.suffix).toBe('2');
    expect(s.sequence?.map((t) => t.raw)).toEqual(['9']);
  });
});

function verdict(h: string, label: Verdict['label'], p: number | null, mods: string[] = []): Verdict {
  return {
    spec_id: 's1',
    hypothesis: h,
    label,
    reason: null,
    modifiers: mods as Verdict['modifiers'],
    evidence: { g_rw: 0.05, ci_rw: [0.02, 0.08], p, power: 0.6, power_source: 'SIMULATION', beta: 1.7 },
  };
}

describe('findings', () => {
  const ctx = { alpha: 0.05, holm: true, deltaStar: 0.5, powerTarget: 0.8 };

  it('groups labels without re-deciding them', () => {
    expect(outcomeOf(verdict('a', 'RECOVERABLE', 0.01))).toBe('confirmed');
    expect(outcomeOf(verdict('a', 'RECOVERABLE', 0.01, ['TRANSFER_IMPRECISE']))).toBe(
      'confirmed-uncertain',
    );
    expect(outcomeOf(verdict('a', 'ABSENT_AT_ADEQUATE_POWER', 0.5))).toBe('ruled-out');
    expect(outcomeOf(verdict('a', 'UNDERPOWERED', 0.5))).toBe('inconclusive');
    expect(outcomeOf(verdict('a', 'NOT_EVALUATED', null))).toBe('not-tested');
  });

  it('flags a pass exactly at the threshold of the shuffle resolution', () => {
    // 18 markers, 359 shuffles: the smallest adjusted p is 18 / 360 = 0.05.
    const vs = Array.from({ length: 18 }, (_, k) => verdict(`h${k}`, 'RECOVERABLE', 1 / 360));
    const fs = findings(vs, ctx, new Map(vs.map((v) => [v.hypothesis, 359])));
    expect(fs.every((f) => f.atResolutionLimit && f.atThreshold)).toBe(true);
    expect(fs[0]?.evidence.pAdjusted).toBeCloseTo(0.05, 12);
  });

  it('leaves the adjusted p out without the correction', () => {
    const fs = findings([verdict('a', 'RECOVERABLE', 0.01)], { ...ctx, holm: false });
    expect(fs[0]?.evidence.pAdjusted).toBeNull();
  });

  it('translates exactly', () => {
    expect(likelihoodGain(Math.log(1.25))).toBeCloseTo(0.25, 12);
    expect(oddsRatio(0.5)).toBeCloseTo(1.6487, 4);
  });
});
