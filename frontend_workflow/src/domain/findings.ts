// Findings: the core's verdicts, sorted into plain outcomes, with the numbers behind them.
//
// Nothing here re-decides a verdict. The label comes from the core (core/verdict.py); this
// module only groups labels, translates the evidence into words, and recomputes the one number
// the service does not send: the Holm-adjusted p (exactly core/verdict.py `holm`, over the
// hypotheses of one spec whose permutation test ran).
import { real, type Verdict } from '../api/client';
import { parseMarker, type Marker } from './markers';

export type Outcome =
  | 'confirmed'
  | 'confirmed-uncertain'
  | 'ruled-out'
  | 'inconclusive'
  | 'not-identifiable'
  | 'not-tested';

export const OUTCOME_ORDER: Outcome[] = [
  'confirmed',
  'confirmed-uncertain',
  'inconclusive',
  'ruled-out',
  'not-identifiable',
  'not-tested',
];

export const OUTCOME_TITLE: Record<Outcome, string> = {
  confirmed: 'Confirmed',
  'confirmed-uncertain': 'Confirmed, size uncertain',
  'ruled-out': 'Ruled out',
  inconclusive: 'Inconclusive',
  'not-identifiable': 'Cannot be separated',
  'not-tested': 'Not tested',
};

export const OUTCOME_BLURB: Record<Outcome, string> = {
  confirmed:
    'These markers predict whether a run fails, on cases the analysis had not seen, more than chance allows after correcting for the number of markers tested.',
  'confirmed-uncertain':
    'The link is confirmed by the shuffle test, but the range for its strength still reaches zero: it is real, but it may be small.',
  inconclusive:
    'The data cannot settle these yet: either the signal does not carry over to held-out cases, or there are too few runs to rule a link out.',
  'ruled-out':
    'No link found, and the analysis had enough runs to find one of the size it was set up to look for. The power figure does not include the correction for many markers, so “ruled out” is somewhat optimistic when many markers were tested.',
  'not-identifiable': 'The data cannot tell this marker apart from others it always occurs with.',
  'not-tested': 'A step of the analysis could not run for these markers; the reason is shown.',
};

export interface Evidence {
  gain: number | null; // g_rw: held-out gain, nats per run
  ciLow: number | null;
  ciHigh: number | null;
  p: number | null; // the permutation p
  pAdjusted: number | null; // Holm, when the run corrected for multiplicity
  power: number | null; // at the target effect (delta_star)
  powerSource: 'SIMULATION' | 'FORECAST' | 'NONE';
}

export interface Finding {
  marker: Marker;
  verdict: Verdict;
  outcome: Outcome;
  evidence: Evidence;
  /** Shuffles the permutation test ran for this marker (from the nulls table), if known. */
  permutations: number | null;
  /** p is the smallest value the shuffles allow: none of them matched the observed gain. */
  atResolutionLimit: boolean;
  /** Passed, but with the adjusted p exactly at alpha: one matching shuffle would fail it. */
  atThreshold: boolean;
}

export interface RunContext {
  alpha: number;
  holm: boolean;
  deltaStar: number;
  powerTarget: number;
}

/** Holm-adjusted p (core/verdict.py): ascending by (p, name), the i-th becomes
 *  min(1, max over j <= i of (m - j) p_(j)). */
export function holm(p: ReadonlyMap<string, number>): Map<string, number> {
  const order = [...p.keys()].sort((a, b) => {
    const d = (p.get(a) ?? 0) - (p.get(b) ?? 0);
    return d !== 0 ? d : a < b ? -1 : a > b ? 1 : 0;
  });
  const m = order.length;
  const out = new Map<string, number>();
  let running = 0;
  order.forEach((h, j) => {
    running = Math.max(running, Math.min(1, (m - j) * (p.get(h) ?? 1)));
    out.set(h, running);
  });
  return out;
}

export function outcomeOf(v: Verdict): Outcome {
  switch (v.label) {
    case 'RECOVERABLE':
      return v.modifiers.includes('TRANSFER_IMPRECISE') ? 'confirmed-uncertain' : 'confirmed';
    case 'ABSENT_AT_ADEQUATE_POWER':
      return 'ruled-out';
    case 'UNDERPOWERED':
      return 'inconclusive';
    case 'NON_IDENTIFIABLE':
      return 'not-identifiable';
    default:
      return 'not-tested';
  }
}

const EPS = 1e-12;

export function findings(
  verdicts: readonly Verdict[],
  ctx: RunContext,
  permutations: ReadonlyMap<string, number> = new Map(),
): Finding[] {
  const adjusted = new Map<string, number>();
  if (ctx.holm) {
    const bySpec = new Map<string, Map<string, number>>();
    for (const v of verdicts) {
      const p = real(v.evidence.p);
      if (p === null) continue;
      const group = bySpec.get(v.spec_id) ?? new Map<string, number>();
      group.set(v.hypothesis, p);
      bySpec.set(v.spec_id, group);
    }
    for (const [spec, group] of bySpec)
      for (const [h, q] of holm(group)) adjusted.set(`${spec}\u0000${h}`, q);
  }
  return verdicts.map((v) => {
    const e = v.evidence;
    const ci = e.ci_rw;
    const p = real(e.p);
    const pAdjusted = adjusted.get(`${v.spec_id}\u0000${v.hypothesis}`) ?? null;
    const n = permutations.get(v.hypothesis) ?? null;
    const atResolutionLimit = p !== null && n !== null && Math.abs(p - 1 / (n + 1)) < EPS;
    const outcome = outcomeOf(v);
    const passed = outcome === 'confirmed' || outcome === 'confirmed-uncertain';
    return {
      marker: parseMarker(v.hypothesis),
      verdict: v,
      outcome,
      evidence: {
        gain: real(e.g_rw),
        ciLow: ci ? real(ci[0]) : null,
        ciHigh: ci ? real(ci[1]) : null,
        p,
        pAdjusted,
        power: real(e.power),
        powerSource: e.power_source,
      },
      permutations: n,
      atResolutionLimit,
      atThreshold:
        passed && atResolutionLimit && pAdjusted !== null && Math.abs(pAdjusted - ctx.alpha) < 1e-9,
    };
  });
}

/** exp(g) - 1: by how much, on average (geometric mean over held-out runs), the model with the
 *  marker raises the probability it gave to what actually happened. g is in nats per run. */
export function likelihoodGain(g: number): number {
  return Math.expm1(g);
}

/** The odds ratio a log-odds change delta stands for. */
export function oddsRatio(delta: number): number {
  return Math.exp(delta);
}

/** The fewest permutations at which Holm over m hypotheses can reach alpha: the service raises
 *  n_perm to this (core/planner.py `permutations`, SC-48). */
export function permutationsNeeded(m: number, alpha: number, nPerm: number): number {
  let n = nPerm;
  while (Math.min(1, m * (1 / (n + 1))) > alpha) n = Math.max(n + 1, Math.ceil(m / alpha) - 1);
  return n;
}

export function pct(x: number, digits = 1): string {
  return `${(x * 100).toFixed(digits)} %`;
}

export function fmtP(p: number | null): string {
  if (p === null || Number.isNaN(p)) return '–';
  if (p >= 0.1) return p.toFixed(2);
  if (p >= 0.001) return p.toFixed(4);
  return p.toExponential(1);
}

export function fmtNum(x: number | null, digits = 3): string {
  if (x === null || Number.isNaN(x)) return '–';
  if (!Number.isFinite(x)) return x > 0 ? '∞' : '−∞';
  if (x !== 0 && Math.abs(x) < 10 ** -digits) return x.toExponential(1);
  return x.toFixed(digits);
}

/** The headline sentence of a finding, for someone who does not read statistics. */
export function plainSummary(f: Finding, ctx: RunContext): string {
  const { gain, ciLow, ciHigh, power } = f.evidence;
  const odds = oddsRatio(ctx.deltaStar).toFixed(2);
  switch (f.outcome) {
    case 'confirmed':
      return gain === null
        ? 'Reliably linked to the outcome.'
        : `Reliably linked to the outcome. Knowing it improves the prediction of held-out runs by ${pct(likelihoodGain(gain))} on average (range ${pct(likelihoodGain(ciLow ?? gain))} to ${pct(likelihoodGain(ciHigh ?? gain))}).`;
    case 'confirmed-uncertain':
      return `Linked to the outcome beyond chance, but the improvement could be close to zero (range ${pct(likelihoodGain(ciLow ?? 0))} to ${pct(likelihoodGain(ciHigh ?? 0))}).`;
    case 'ruled-out':
      return `No link found. Had it changed the odds of failure by ${odds}× or more, this analysis would have found it with a probability of about ${power === null ? '–' : pct(power, 0)}.`;
    case 'inconclusive': {
      const pa = f.evidence.pAdjusted ?? f.evidence.p;
      if (pa !== null && pa <= ctx.alpha)
        return 'The shuffle test found a signal, but on held-out cases the predictions with the marker were not better than without it.';
      return `Not enough evidence either way. With these runs, a link that changes the odds of failure by ${odds}× would be found with a probability of only about ${power === null ? '–' : pct(power, 0)}.`;
    }
    case 'not-identifiable':
      return 'It always occurs together with something else, so its own effect cannot be measured.';
    default:
      return `Not tested: ${reasonText(f.verdict.reason)}`;
  }
}

export function reasonText(reason: string | null): string {
  switch (reason) {
    case 'NO_HELD_OUT_GROUP':
      return 'there were not enough cases to hold some out for testing.';
    case 'NO_CROSS_PAIR':
      return 'the data has no second, independent set of runs to test on.';
    case 'UPSTREAM_FAILED':
      return 'an earlier step of the analysis failed.';
    case 'NOT_APPLICABLE':
      return 'this check does not apply to workflow runs.';
    default:
      return reason ?? 'unknown reason.';
  }
}

export const MODIFIER_TEXT: Record<string, string> = {
  TRANSFER_INCONSISTENT:
    'On held-out cases, predictions with the marker were not better than without it (in at least one train/test pairing).',
  TRANSFER_IMPRECISE: 'The range for the improvement reaches zero or below.',
  MULTINOMIAL_COMPATIBLE:
    'The cases do not differ in their failure rates more than chance alone would explain.',
  RESOLUTION_LIMITED: 'The pattern changes faster than the analysis can resolve.',
  WEAKLY_IDENTIFIED: 'Its effect can be estimated only loosely.',
  POWER_FROM_FORECAST: 'The power figure is a forecast, not a simulation.',
  POWER_UNKNOWN: 'The power could not be estimated.',
};
