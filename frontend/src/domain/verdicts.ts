// Verdicts: order, tone and wording (spec 5.3). The wording awaits review by the owner of the
// statistics (spec section 10, open points).
import type { Modifier, SkipReason, Verdict, VerdictLabel } from '../api/service';
import { fmtCI, fmtNum, fmtP, toNumber } from './real';

export type Tone = 'good' | 'neutral' | 'warning' | 'critical' | 'muted';

export const LABEL_ORDER: readonly VerdictLabel[] = [
  'RECOVERABLE',
  'ABSENT_AT_ADEQUATE_POWER',
  'UNDERPOWERED',
  'NON_IDENTIFIABLE',
  'NOT_EVALUATED',
];

const TONES: Record<VerdictLabel, Tone> = {
  RECOVERABLE: 'good',
  ABSENT_AT_ADEQUATE_POWER: 'neutral',
  UNDERPOWERED: 'warning',
  NON_IDENTIFIABLE: 'critical',
  NOT_EVALUATED: 'muted',
};

export const LABEL_TEXT: Record<VerdictLabel, string> = {
  RECOVERABLE:
    'The effect is detected on held-out data and every cross-replicate pair agrees on its sign.',
  ABSENT_AT_ADEQUATE_POWER:
    'No effect is detected, and the design has enough power to detect one of the target size.',
  UNDERPOWERED:
    'Inconclusive: the effect does not transfer consistently, or the design lacks the power to rule it out.',
  NON_IDENTIFIABLE:
    'The hypothesis cannot be separated from the baseline: its contrast has an infinite standard error.',
  NOT_EVALUATED: 'The hypothesis could not be tested; the reason says why.',
};

export const MODIFIER_TEXT: Record<Modifier, string> = {
  TRANSFER_INCONSISTENT: 'At least one cross-replicate pair has a gain of zero or less.',
  TRANSFER_IMPRECISE: 'The interval of the cross-replicate gain reaches zero, or is undefined.',
  MULTINOMIAL_COMPATIBLE: 'The counts show no overdispersion beyond multinomial sampling.',
  RESOLUTION_LIMITED:
    'The feature changes on a finer scale than the effective resolution of the data.',
  WEAKLY_IDENTIFIED: 'The contrast is identified, but its standard error exceeds se_max.',
  POWER_FROM_FORECAST: 'The power comes from the analytic forecast, not from simulation.',
  POWER_UNKNOWN: 'No power estimate is available.',
};

export const REASON_TEXT: Record<SkipReason, string> = {
  NO_CROSS_PAIR: 'Fewer than two independent replicates, so there is no cross-replicate pair.',
  NO_HELD_OUT_GROUP:
    'Fewer than two groups (or fewer than two folds), so no group can be held out.',
  NO_DISPERSION: 'The dispersion cannot be estimated with fewer than two independent replicates.',
  NOT_APPLICABLE: 'The forecast applies only to the log-likelihood metric.',
  NO_PLANT: 'No planted effect is defined for this hypothesis.',
  NO_MECHANISTIC_MODEL: 'The adapter has no mechanistic reference model for this hypothesis.',
  UPSTREAM_FAILED: 'A task this one depends on failed.',
  RECOVERABLE: 'Not needed: the hypothesis is already recoverable.',
};

/** The sentence for a code, or the code itself when the map has none (e.g. a FAILED task's message). */
function textOf(texts: Readonly<Record<string, string>>, code: string): string {
  return Object.hasOwn(texts, code) ? (texts[code] ?? code) : code;
}

export const labelText = (code: string): string => textOf(LABEL_TEXT, code);
export const modifierText = (code: string): string => textOf(MODIFIER_TEXT, code);
export const reasonText = (code: string): string => textOf(REASON_TEXT, code);

export function labelTone(label: VerdictLabel): Tone {
  return TONES[label];
}

/** RECOVERABLE whose cross-replicate interval still reaches zero. Not a contradiction: the
 * label needs every pair's gain > 0 and p <= alpha, while the interval resamples units, and the
 * pairs share their held-out units (core SC-06: the interval is evidence, not a gate). */
export function isImpreciseRecovery(v: Pick<Verdict, 'label' | 'modifiers'>): boolean {
  return v.label === 'RECOVERABLE' && v.modifiers.includes('TRANSFER_IMPRECISE');
}

export const IMPRECISE_RECOVERY_TEXT =
  'Detected and consistent across replicate pairs, but the size of the gain is uncertain ' +
  'across units: its interval reaches zero.';

/** The tone of one verdict: its label's tone, except an imprecise recovery, which warns. */
export function verdictTone(v: Pick<Verdict, 'label' | 'modifiers'>): Tone {
  return isImpreciseRecovery(v) ? 'warning' : labelTone(v.label);
}

/** The sentence for one verdict: its label's text, or the imprecise-recovery text. */
export function verdictText(v: Pick<Verdict, 'label' | 'modifiers'>): string {
  return isImpreciseRecovery(v) ? IMPRECISE_RECOVERY_TEXT : labelText(v.label);
}

function byP(a: Verdict, b: Verdict): number {
  const pa = toNumber(a.evidence.p);
  const pb = toNumber(b.evidence.p);
  if (pa === null || pb === null) return (pa === null ? 1 : 0) - (pb === null ? 1 : 0);
  return pa - pb;
}

/** By LABEL_ORDER, then p ascending (null last), then hypothesis name. */
export function sortVerdicts(verdicts: readonly Verdict[]): Verdict[] {
  return [...verdicts].sort(
    (a, b) =>
      LABEL_ORDER.indexOf(a.label) - LABEL_ORDER.indexOf(b.label) ||
      byP(a, b) ||
      a.hypothesis.localeCompare(b.hypothesis),
  );
}

export function countByLabel(verdicts: readonly Verdict[]): Record<VerdictLabel, number> {
  const counts = Object.fromEntries(LABEL_ORDER.map((l) => [l, 0])) as Record<VerdictLabel, number>;
  for (const v of verdicts) counts[v.label] += 1;
  return counts;
}

export interface EvidenceRow {
  label: string;
  value: string;
}

/** The evidence for the detail panel, in a fixed order; absent (null) values are left out. */
export function evidenceRows(v: Verdict): EvidenceRow[] {
  const e = v.evidence;
  const g = toNumber(e.g_rw);
  const ci = e.ci_rw;
  const p = toNumber(e.p);
  const power = toNumber(e.power);
  const beta = toNumber(e.beta);
  const rows: EvidenceRow[] = [];
  if (g !== null) {
    const interval = ci === null ? '' : ` ${fmtCI(toNumber(ci[0]), toNumber(ci[1]))}`;
    rows.push({ label: 'Effect g_rw', value: `${fmtNum(g)}${interval}` });
  }
  if (p !== null) rows.push({ label: 'p', value: fmtP(p) });
  if (power !== null) rows.push({ label: 'Power', value: `${fmtNum(power)} (${e.power_source})` });
  if (beta !== null) rows.push({ label: 'Dispersion beta', value: fmtNum(beta) });
  return rows;
}
