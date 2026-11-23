// FE-01 to FE-06 (planning frontend spec 8): the Plan page's pure functions; and the wording of
// its results (section 5), which the component tests FE-07 to FE-10 render.
import { parse as parseToml } from 'smol-toml';
import { describe, expect, it } from 'vitest';

import type { PlanRequestBody, PlanResponse } from '../../src/api/service';
import { planFrontier } from '../../src/domain/charts/planFrontier';
import { GLOSSARY } from '../../src/domain/plan/glossary';
import {
  browserProblems,
  choosePreset,
  DEFAULT_STATE,
  editText,
  fieldOf,
  fromQuery,
  MULTIPLIER_CHIPS,
  placeProblem,
  PRESET_FIELDS,
  QUERY_NOTICE,
  REPLICATE_CHIPS,
  setEven,
  setNoExtraNoise,
  setShare,
  TEXT_FIELDS,
  toBody,
  toggleChip,
  toQuery,
  withPreset,
  type PlanState,
  type PresetField,
  type TextField,
} from '../../src/domain/plan/planState';
import { planToml } from '../../src/domain/plan/planToml';
import {
  assumptionRows,
  assumptionText,
  assumptionValue,
  badgeOf,
  BETA_GUESS_NOTE,
  ceiling,
  CEILING_TITLE,
  choiceText,
  designRows,
  effectSentence,
  headline,
  isGuess,
  isPriced,
  REPLICATE_NOTE,
} from '../../src/domain/plan/results';
import {
  effectToFold,
  fmtCost,
  fmtCount,
  fmtFold,
  fmtPower,
  fmtValue,
  fmtVariants,
  foldToEffect,
  parseAmount,
  percentToShare,
  roundDownTwoFigures,
  roundUpTwoFigures,
  shareToPercent,
  toApiReal,
} from '../../src/domain/plan/units';
import { copy } from '../tiny-ribo';
import { PLAN_FIXTURES, plans } from '../plan-fixtures';

const PLACEHOLDER = plans.presets[0]!;

/** A response with its summary changed. */
function withSummary(response: PlanResponse, change: Partial<PlanResponse['summary']>) {
  const out = copy(response);
  Object.assign(out.summary, change);
  return out;
}

describe('FE-01 units', () => {
  it('fold <-> log ratio round-trips; 1.5× is sent as ln 1.5', () => {
    for (const fold of [1.0001, 1.05, 1.5, 2, 4.99, 5, 1234.5]) {
      expect(Math.abs(effectToFold(foldToEffect(fold)) - fold) / fold).toBeLessThan(1e-12);
    }
    for (const effect of [0.01, 0.405, 1.6, 9.9]) {
      expect(Math.abs(foldToEffect(effectToFold(effect)) - effect)).toBeLessThan(1e-12);
    }
    expect(toBody(DEFAULT_STATE).question.effect).toBe(Math.log(1.5));
  });

  it('reads amounts as typed', () => {
    for (const text of ['20M', '2e7', '20,000,000', ' 20000000 ', '0.02G', '20000k']) {
      expect(parseAmount(text)).toBe(2e7);
    }
    expect(parseAmount('1.5k')).toBe(1500);
    expect(parseAmount('.5')).toBe(0.5);
    for (const text of ['abc', '-1', '1,00', '20 M', '', '1e999', '2,0000']) {
      expect(parseAmount(text)).toBeNull();
    }
  });

  it('5% is sent as 0.05, and an infinite number as "Infinity"', () => {
    expect(percentToShare(5)).toBe(0.05);
    expect(shareToPercent(0.05)).toBe(5);
    expect(toBody(DEFAULT_STATE).scenario.prevalence).toBe(0.05);
    expect(toApiReal(Infinity)).toBe('Infinity');
    expect(toApiReal(3)).toBe(3);
  });

  it('formats against hope (W-2)', () => {
    expect(fmtPower(0.796)).toBe('79%');
    expect(fmtPower(0.29)).toBe('29%'); // 0.29 * 100 is 28.999999999999996 in binary
    expect(fmtPower(1 - 1e-11)).toBe('99%');
    expect(fmtPower(1)).toBe('100%');
    expect(fmtPower(null)).toBe('—');
    expect(fmtPower(NaN)).toBe('—');
    expect(fmtFold(1.3201)).toBe('1.33×');
    expect(fmtFold(1.1)).toBe('1.10×'); // 1.1 * 100 is 110.00000000000001
    expect(fmtFold(1.5)).toBe('1.50×');
    expect(fmtFold(22026.4658)).toBe('22,026.47×');
    expect(fmtFold(Infinity)).toBe('∞×');
    expect(fmtFold(NaN)).toBe('—');
    expect(fmtVariants(25_310)).toBe('about 26,000');
    expect(fmtVariants(26_000)).toBe('about 26,000');
    expect(fmtVariants(763)).toBe('about 770');
    expect(fmtVariants(7)).toBe('about 7');
    expect(roundUpTwoFigures(100)).toBe(100);
    expect(roundUpTwoFigures(101)).toBe(110);
    expect(roundDownTwoFigures(22_026.47)).toBe(22_000);
    expect(roundDownTwoFigures(99.5)).toBe(99);
    expect(roundDownTwoFigures(129)).toBe(120);
    expect(fmtCount(10_000)).toBe('10,000');
    expect(fmtValue(2000)).toBe('2,000');
    expect(fmtValue(0.4054651)).toBe('0.405');
    expect(fmtValue(12.97, 2)).toBe('13');
    expect(fmtValue(Infinity)).toBe('∞');
    expect(fmtValue(NaN)).toBe('—');
    expect(fmtCost(3600.123)).toBe('3,600.12');
    expect(fmtCost(Infinity)).toBe('∞');
    expect(fmtCost(-Infinity)).toBe('—');
  });
});

/** A seeded generator of numbers in [0, 1) (mulberry32). */
function random(seed: number): () => number {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A random state the URL can hold: every value parses, preset fields as the edits leave them. */
function randomState(next: () => number): PlanState {
  const pick = <T>(xs: readonly T[]): T => xs[Math.floor(next() * xs.length)]!;
  const subset = <T>(xs: readonly T[]) => xs.filter(() => next() < 0.5);
  const preset = pick(['placeholder', 'other', null] as const);
  const touched: PresetField[] = preset === null ? [...PRESET_FIELDS] : subset(PRESET_FIELDS);
  const noExtraNoise = touched.includes('beta') && next() < 0.3;
  const text = { ...DEFAULT_STATE.text } as Record<TextField, string>;
  const numbers: Record<TextField, () => string> = {
    nUnits: () => pick(['500', '12,000', '2e4', '10k']),
    nBins: () => String(2 + Math.floor(next() * 63)),
    nReplicates: () => String(2 + Math.floor(next() * 6)),
    reads: () => pick(['20M', '2e7', '5,000,000', '1.5G']),
    prevalence: () => pick(['5', '0.5', '12.5%', '99']),
    beta: () => pick(['50', '5', '0.1', '1e3']),
    depthSpread: () => pick(['0', '1', '2.5', '3']),
    nFolds: () => String(2 + Math.floor(next() * 49)),
    seed: () => String(Math.floor(next() * 1e6)),
    fold: () => pick(['1.05', '1.5', '2', '4.2']),
    target: () => pick(['80', '90', '50.5']),
    alpha: () => pick(['0.05', '0.01', '0.1']),
    perLibrary: () => pick(['0', '300', '12.5']),
    perMillion: () => pick(['0', '4', '1,000']),
  };
  for (const field of Object.keys(TEXT_FIELDS) as TextField[]) {
    const preset_ = field === 'beta' || field === 'depthSpread';
    if (preset_ && !touched.includes(field)) continue; // a preset fills it: text stays ''
    if (field === 'beta' && noExtraNoise) continue;
    if (next() < 0.5 || preset_) text[field] = numbers[field]();
  }
  const baseline =
    touched.includes('baseline') && next() < 0.5 ? ['1', '2.5', '0.25', '1,000'] : null;
  return {
    preset,
    text,
    noExtraNoise,
    baseline,
    replicates: subset(REPLICATE_CHIPS),
    multipliers: subset(MULTIPLIER_CHIPS),
    touched,
  };
}

describe('FE-02 URL round trip', () => {
  it('fromQuery(toQuery(s)) equals s for 50 seeded random states', () => {
    const next = random(20261120);
    for (let i = 0; i < 50; i++) {
      const state = randomState(next);
      expect(fromQuery(toQuery(state))).toEqual({ state, notice: null });
    }
  });

  it('the default plan is the empty query, and reads back with or without "?"', () => {
    expect(toQuery(DEFAULT_STATE)).toBe('');
    expect(fromQuery('')).toEqual({ state: DEFAULT_STATE, notice: null });
    const query = toQuery(editText(DEFAULT_STATE, 'nBins', '8'));
    expect(query).toBe('v=1&bins=8');
    expect(fromQuery(`?${query}`).state.text.nBins).toBe('8');
  });

  it('equal plans give equal URLs', () => {
    const a = toggleChip(
      toggleChip(editText(DEFAULT_STATE, 'fold', '2'), 'replicates', 6),
      'replicates',
      5,
    );
    const b = editText(
      toggleChip(toggleChip(DEFAULT_STATE, 'replicates', 5), 'replicates', 6),
      'fold',
      '2',
    );
    expect(toQuery(a)).toBe(toQuery(b));
    expect(toQuery(a)).toBe('v=1&fold=2&rep=2%2C3%2C4%2C5%2C6');
  });

  it.each([
    ['an unknown key', 'v=1&colour=red&bins=8', { nBins: '8' }],
    ['a value that does not parse', 'v=1&units=abc&bins=8', { nBins: '8', nUnits: '10,000' }],
    ['a whole number with a fraction', 'v=1&bins=4.5', { nBins: '4' }],
    ['another query version', 'v=2&bins=8', { nBins: '8' }],
  ])('%s is ignored, with the notice', (_, query, text) => {
    const read = fromQuery(query);
    expect(read.notice).toBe(QUERY_NOTICE);
    expect(read.state.text).toMatchObject(text);
  });

  it('bad lists fall back to their defaults, with the notice', () => {
    for (const query of ['rep=2,11', 'mult=x', 'base=1;x']) {
      const read = fromQuery(query);
      expect(read.notice).toBe(QUERY_NOTICE);
      expect(read.state).toEqual(DEFAULT_STATE);
    }
  });

  it('reads beta = inf, an even baseline, preset None and an empty chip list', () => {
    const read = fromQuery('preset=&beta=inf&base=even&rep=');
    expect(read.notice).toBeNull();
    expect(read.state).toMatchObject({
      preset: null,
      noExtraNoise: true,
      baseline: null,
      replicates: [],
      touched: ['beta', 'depthSpread', 'baseline'],
    });
  });
});

describe('FE-03 request body', () => {
  it('the default plan is the captured default body: no scenario.beta, plan.id "web"', () => {
    const body = toBody(DEFAULT_STATE);
    expect(body).toEqual(plans.defaults.body);
    expect(body.scenario).not.toHaveProperty('beta');
    expect(body.scenario).not.toHaveProperty('baseline');
    expect(body.plan).toEqual({ id: 'web', preset: 'placeholder' });
  });

  it('a touched beta is sent; "No extra noise" sends "Infinity"', () => {
    const touched = editText(DEFAULT_STATE, 'beta', '7');
    expect(toBody(touched).scenario.beta).toBe(7);
    expect(toBody(setNoExtraNoise(touched, true)).scenario.beta).toBe('Infinity');
    // Turning it off again leaves beta to be entered: the browser holds the request back.
    const off = setNoExtraNoise(setNoExtraNoise(touched, true), false);
    expect(browserProblems(off)).toEqual([{ field: 'beta', message: 'Enter a value.' }]);
  });

  it('an even baseline is omitted; an entered one is sent per bin', () => {
    const uneven = setShare(setEven(DEFAULT_STATE, false), 3, '2');
    expect(uneven.baseline).toEqual(['1', '1', '1', '2']);
    expect(toBody(uneven).scenario.baseline).toEqual([1, 1, 1, 2]);
    expect(toBody(setEven(uneven, true)).scenario).not.toHaveProperty('baseline');
    // The baseline follows the number of bins.
    expect(editText(uneven, 'nBins', '6').baseline).toEqual(['1', '1', '1', '2', '1', '1']);
    expect(editText(uneven, 'nBins', '2').baseline).toEqual(['1', '1']);
    expect(editText(uneven, 'nBins', '99').baseline).toEqual(['1', '1', '1', '2']);
    expect(setEven(editText(DEFAULT_STATE, 'nBins', 'x'), false).baseline).toHaveLength(4);
  });

  it('preset None sends every value, and no preset', () => {
    const none = choosePreset(DEFAULT_STATE, null, PLACEHOLDER);
    const body = toBody(none);
    expect(body.plan).toEqual({ id: 'web' });
    expect(body.scenario).toMatchObject({ beta: 50, depth_spread: 1 });
    expect(body.scenario).not.toHaveProperty('baseline'); // the placeholder's is even
    // Choosing a preset again drops what was set for its fields.
    expect(choosePreset(none, 'placeholder', PLACEHOLDER)).toEqual(DEFAULT_STATE);
  });

  it('the form shows the preset values the person did not set', () => {
    const infinite = { ...PLACEHOLDER, beta: 'Infinity' as const, baseline: [1, 2] };
    expect(withPreset(DEFAULT_STATE, infinite)).toMatchObject({
      text: { beta: '', depthSpread: '1' },
      noExtraNoise: true,
      baseline: ['1', '2'],
    });
    const own = editText(DEFAULT_STATE, 'beta', '9');
    expect(withPreset(own, PLACEHOLDER).text.beta).toBe('9');
    expect(withPreset(own, undefined)).toBe(own);
  });

  it('every captured body is the body of its query', () => {
    for (const { query, body } of [...Object.values(PLAN_FIXTURES), plans.problemInvalid]) {
      const read = fromQuery(query);
      expect(read.notice).toBeNull();
      expect(toBody(read.state)).toEqual(body);
    }
  });

  it('refuses a state the browser checks hold back', () => {
    expect(() => toBody(editText(DEFAULT_STATE, 'nUnits', 'abc'))).toThrow(/nUnits/);
  });
});

describe('FE-04 problem paths', () => {
  const PATHS: [string, string][] = [
    ['plan.preset', 'preset'],
    ['scenario.n_units', 'nUnits'],
    ['scenario.n_bins', 'nBins'],
    ['scenario.n_replicates', 'nReplicates'],
    ['scenario.reads_per_library', 'reads'],
    ['scenario.prevalence', 'prevalence'],
    ['scenario.beta', 'beta'],
    ['scenario.depth_spread', 'depthSpread'],
    ['scenario.baseline', 'baseline'],
    ['scenario.n_folds', 'nFolds'],
    ['scenario.seed', 'seed'],
    ['question.effect', 'fold'],
    ['question.power_target', 'target'],
    ['question.alpha', 'alpha'],
    ['design_space.replicates', 'replicates'],
    ['design_space.depth_multipliers', 'multipliers'],
    ['prices.per_library', 'perLibrary'],
    ['prices.per_million_reads', 'perMillion'],
  ];

  it.each(PATHS)('%s -> %s', (path, field) => {
    expect(fieldOf(path)).toBe(field);
  });

  it('a path no field shows -> null', () => {
    for (const path of ['question.n_sim', 'question.seed', 'plan.id', 'scenario', 'nope']) {
      expect(fieldOf(path)).toBeNull();
    }
  });

  it('places a problem line under its field, or in the problem box', () => {
    const [line] = plans.problemInvalid.problem.problems ?? [];
    expect(placeProblem(line!)).toEqual({
      field: 'prevalence',
      message: 'must be a share flagging 1 .. 99 of 100 units (it flags 0), got 0.001',
    });
    expect(placeProblem('scenario.baseline[2]: must be above 0')).toEqual({
      field: 'baseline',
      message: 'must be above 0',
    });
    expect(placeProblem('question.n_sim: not offered')).toEqual({
      field: null,
      message: 'question.n_sim: not offered',
    });
    expect(placeProblem('no path here')).toEqual({ field: null, message: 'no path here' });
  });
});

describe('FE-05 browser checks', () => {
  it('a valid state has none', () => {
    expect(browserProblems(DEFAULT_STATE)).toEqual([]);
  });

  it.each([
    ['nBins', '', 'Enter a value.'],
    ['nBins', 'four', 'Enter a whole number.'],
    ['nBins', '2.5', 'Enter a whole number.'],
    ['nBins', '1', TEXT_FIELDS.nBins.rule],
    ['nBins', '65', TEXT_FIELDS.nBins.rule],
    ['reads', '20 reads', 'Enter a number.'],
    ['reads', '0', TEXT_FIELDS.reads.rule],
    ['prevalence', '100', TEXT_FIELDS.prevalence.rule],
    ['fold', '1', TEXT_FIELDS.fold.rule],
    ['alpha', '0.5', TEXT_FIELDS.alpha.rule],
    ['nFolds', '51', TEXT_FIELDS.nFolds.rule],
    ['nReplicates', '1', TEXT_FIELDS.nReplicates.rule],
    ['nUnits', '0', TEXT_FIELDS.nUnits.rule],
    ['target', '0', TEXT_FIELDS.target.rule],
    ['beta', '0', TEXT_FIELDS.beta.rule],
    ['depthSpread', '3.1', TEXT_FIELDS.depthSpread.rule],
  ] as [TextField, string, string][])('%s = "%s": %s', (field, text, message) => {
    expect(browserProblems(editText(DEFAULT_STATE, field, text))).toEqual([{ field, message }]);
  });

  it('checks a preset field only when it is sent', () => {
    expect(browserProblems(editText(DEFAULT_STATE, 'nUnits', '1'))).toEqual([]); // the service's
    const none = choosePreset(DEFAULT_STATE, null, undefined);
    expect(browserProblems(none).map((p) => p.field)).toEqual(['beta', 'depthSpread']);
    expect(browserProblems(setNoExtraNoise(none, true)).map((p) => p.field)).toEqual([
      'depthSpread',
    ]);
  });

  it('checks the baseline and the chips', () => {
    const shares = setShare(setEven(DEFAULT_STATE, false), 1, '0');
    expect(browserProblems(shares)).toEqual([
      { field: 'baseline', message: 'Enter a share above 0 for every bin.' },
    ]);
    const short = { ...setEven(DEFAULT_STATE, false), baseline: ['1', '1'] };
    expect(browserProblems(short)).toEqual([
      { field: 'baseline', message: 'Enter one share per bin.' },
    ]);
    const empty = toggleChip(
      [2, 3, 4].reduce((s, c) => toggleChip(s, 'replicates', c), DEFAULT_STATE),
      'multipliers',
      1,
    );
    const chipless = [0.5, 2, 4].reduce((s, c) => toggleChip(s, 'multipliers', c), empty);
    expect(browserProblems(chipless).map((p) => p.field)).toEqual(['replicates', 'multipliers']);
  });
});

/** The body with "Infinity" as the number TOML's `inf` reads as. */
function asToml(body: PlanRequestBody): unknown {
  return JSON.parse(JSON.stringify(body), (_k, v: unknown) => (v === 'Infinity' ? Infinity : v));
}

describe('FE-06 plan.toml', () => {
  const states: [string, PlanState][] = [
    ['the default plan', DEFAULT_STATE],
    ['no extra noise', setNoExtraNoise(DEFAULT_STATE, true)],
    ['an entered baseline', setShare(setEven(DEFAULT_STATE, false), 0, '2.5')],
    ['preset None', choosePreset(DEFAULT_STATE, null, PLACEHOLDER)],
    ['every captured plan', fromQuery(plans.short.query).state],
  ];

  it.each(states)('%s: parses as TOML and holds exactly the values of toBody', (_, state) => {
    const body = toBody(state);
    const text = planToml(body);
    expect(parseToml(text)).toEqual(asToml(body));
    expect(text.startsWith('[plan]\nid = "web"\n')).toBe(true);
  });

  it('writes ∞ as inf, and refuses NaN', () => {
    expect(planToml(toBody(setNoExtraNoise(DEFAULT_STATE, true)))).toContain('\nbeta = inf\n');
    const body = toBody(DEFAULT_STATE);
    expect(() => planToml({ ...body, prices: { per_library: NaN } })).toThrow(/NaN/);
  });
});

describe('results in words (section 5)', () => {
  it('the headline of each case (5.1)', () => {
    expect(headline(plans.defaults.response)).toEqual({
      kind: 'reaches',
      sentence: 'This design detects a 1.50× effect with 99% power.',
      mde: 'Smallest effect detectable at 80% power: 1.12×',
      variants: 'Variants needed for 80% power: about 770',
    });
    expect(headline(plans.short.response)).toMatchObject({
      kind: 'short',
      sentence:
        'This design detects a 1.50× effect with 51% power. Reaching 80% needs about 2,000 variants, or one of the designs below.',
    });
    expect(headline(plans.ceiling.response).sentence).toBe(
      'This design detects a 1.50× effect with 33% power. Reaching 80% needs about 6,300 variants.',
    );
    expect(headline(plans.unreachable.response)).toEqual({
      kind: 'unreachable',
      sentence: 'No effect up to 22,000× reaches 80% power with this design.',
      mde: 'Smallest effect detectable at 80% power: above 22,000×',
      variants: 'Variants needed for 80% power: more than 1,000× the library',
    });
  });

  it('decides on the unrounded numbers (W-2)', () => {
    const almost = withSummary(plans.defaults.response, { power: 0.796, power_target: 0.8 });
    expect(headline(almost)).toMatchObject({ kind: 'short' });
    expect(headline(almost).sentence).toMatch(/ with 79% power\. Reaching 80% needs /);
  });

  it('names neither way when neither more variants nor a design reaches the target', () => {
    const none = withSummary(plans.ceiling.response, { required_units: null });
    expect(headline(none).sentence).toMatch(
      /Reaching 80% needs more than this design and the designs below offer\.$/,
    );
  });

  it('the ceiling notice (5.2)', () => {
    expect(ceiling(plans.defaults.response, plans.presets)).toBeNull();
    expect(ceiling(plans.ceiling.response, plans.presets)).toEqual({
      title: CEILING_TITLE,
      text: 'Even with unlimited reads, power stops at 33%, because replicates disagree more than sampling noise explains (β = 5). To reach 80%, use about 6,300 variants instead of 2,000.',
      guessNote: null,
    });
    const guess = ceiling(plans.ceilingGuess.response, plans.presets);
    expect(guess?.text).toContain('(β = 50)');
    expect(guess?.guessNote).toBe(BETA_GUESS_NOTE);
    expect(ceiling(plans.unreachable.response, plans.presets)?.text).toMatch(
      /Not even 1,000× the variants reach 80%\.$/,
    );
    const noBeta = copy(plans.ceilingGuess.response);
    noBeta.assumptions = noBeta.assumptions.filter((a) => a.name !== 'beta');
    expect(ceiling(noBeta, plans.presets)).toMatchObject({ guessNote: null });
    expect(ceiling(noBeta, plans.presets)?.text).toContain('noise explains. To reach');
  });

  it('the assumptions with their badges (5.4)', () => {
    const rows = assumptionRows(plans.defaults.response.assumptions, plans.presets);
    expect(rows.map((r) => r.name)).toEqual(plans.defaults.response.assumptions.map((a) => a.name));
    const by = Object.fromEntries(rows.map((r) => [r.name, r]));
    expect(by.beta).toEqual({
      name: 'beta',
      label: 'Replicate agreement (β)',
      value: '50',
      badge: 'preset',
      preset: 'placeholder',
      guess: true,
    });
    expect(by.prevalence).toMatchObject({ value: '5%', badge: 'you', guess: false });
    expect(by.depth_p90_p10).toMatchObject({ value: '13×', badge: 'derived' });
    expect(by.baseline?.value).toBe('0.25, 0.25, 0.25, 0.25');
    expect(by.effect_fold?.value).toBe('1.50×');
    expect(by.n_flagged?.value).toBe('500');
    expect(by.reads_per_unit_mean?.value).toBe('2,000');
    expect(by.replicates_affect_power).toMatchObject({ label: REPLICATE_NOTE, value: null });
    const noNoise = assumptionRows(plans.noNoise.response.assumptions, plans.presets);
    expect(noNoise[0]).toMatchObject({ value: '∞ (no extra noise)', badge: 'you' });
  });

  it('labels and values beyond the known ones', () => {
    const rows = assumptionRows(
      [
        { name: 'replicates_affect_power', value: 'TRUE', source: 'derived' },
        { name: 'something_new', value: 'a text', source: 'default' },
      ],
      [],
    );
    expect(rows[0]?.label).toBe('Replicate count affects cost and forecast power');
    expect(rows[1]).toMatchObject({ label: 'something_new', value: 'a text', badge: 'default' });
    expect(assumptionValue('n_folds', '5')).toBe('5');
    expect(badgeOf('derived')).toEqual({ badge: 'derived', preset: null });
    expect(isGuess('measured', [{ ...PLACEHOLDER, name: 'measured', placeholder: false }])).toBe(
      false,
    );
    expect(isGuess('unknown', plans.presets)).toBe(true);
    expect(assumptionText(plans.defaults.response, 'nope')).toBeNull();
    expect(assumptionText(plans.defaults.response, 'n_folds')).toBe('5');
  });

  it('the designs and the choice (5.3)', () => {
    const rows = designRows(plans.short.response.designs);
    expect(rows).toHaveLength(plans.short.response.designs.length);
    for (let i = 1; i < rows.length; i++) {
      const [a, b] = [rows[i - 1]!, rows[i]!];
      expect(a.cost < b.cost || (a.cost === b.cost && a.power >= b.power)).toBe(true);
    }
    expect(rows.filter((r) => r.chosen)).toHaveLength(1);
    expect(isPriced(plans.short.response.designs)).toBe(true);
    expect(isPriced(plans.defaults.response.designs)).toBe(false);
    expect(choiceText(plans.short.response)).toBe(
      'Cheapest design that reaches 80%: 2 replicates at 4× depth, cost 600.32, power 80%.',
    );
    expect(choiceText(plans.ceiling.response)).toBe(
      'No design in the grid reaches 80%; the strongest is marked.',
    );
    expect(choiceText(plans.defaults.response)).toBe(
      'No prices are set, so the designs are not compared by cost.',
    );
  });

  it('the glossary has the tooltip of every term of section 7', () => {
    expect(Object.keys(GLOSSARY)).toEqual([
      'power',
      'mde',
      'fold',
      'beta',
      'unevenness',
      'ceiling',
    ]);
    expect(GLOSSARY.ceiling).toBe(
      'The power this design would reach with unlimited reads. Only more variants or quieter replicates move it.',
    );
  });

  it('the effect sentence', () => {
    expect(effectSentence(1.5)).toBe(
      'Variants with the feature have 1.5× the top-to-bottom bin read ratio of those without.',
    );
    expect(effectSentence(1)).toBe('');
    expect(effectSentence(null)).toBe('');
  });

  it('the frontier chart: cost or depth on x, non-finite rows left out', () => {
    const priced = planFrontier(designRows(plans.short.response.designs), 0.8, true);
    expect(JSON.stringify(priced.spec)).toContain('"field":"cost"');
    expect(priced.note).toBeNull();
    const rows = designRows(plans.defaults.response.designs);
    const unpriced = planFrontier([...rows, { ...rows[0]!, power: NaN }], 0.8, false);
    expect(JSON.stringify(unpriced.spec)).toContain('"title":"depth multiplier"');
    expect(unpriced.note).toBe('1 value not finite, not plotted');
  });
});
