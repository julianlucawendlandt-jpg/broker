// The Plan page's results in words (planning frontend spec 5, 7): every number is a field of
// the PlanResponse (F-2), rounded against hope (W-2); which sentence applies is decided on the
// unrounded numbers.
import type {
  PlanAssumption,
  PlanDesign,
  PlanResponse,
  PlanSummary,
  PresetInfo,
} from '../../api/service';
import { parseCell, toNumber } from '../real';
import {
  fmtCost,
  fmtCount,
  fmtFold,
  fmtPower,
  fmtValue,
  fmtVariants,
  roundDownTwoFigures,
} from './units';

/** core.prospective.MDE_MAX: the largest effect (log ratio) the MDE search considers. */
export const MDE_MAX = 10;
/** core.prospective.MAX_UNIT_FACTOR: the largest factor on the variants it considers. */
export const MAX_UNIT_FACTOR = 1000;

export type HeadlineCase = 'reaches' | 'short' | 'unreachable';

export interface Headline {
  kind: HeadlineCase;
  sentence: string;
  /** "Smallest effect detectable at 80% power: 1.32×" */
  mde: string;
  /** "Variants needed for 80% power: about 26,000" */
  variants: string;
}

const num = (x: PlanSummary['power']) => toNumber(x) ?? NaN;

/** The sentence beside the effect input, for a typed fold above 1; empty otherwise. */
export function effectSentence(fold: number | null): string {
  if (fold === null || fold <= 1) return '';
  return `Variants with the feature have ${fold}× the top-to-bottom bin read ratio of those without.`;
}

/** "about 26,000", or "more than 1,000× the library" when no number of variants up to it does. */
export function variantsNeeded(summary: PlanSummary): string {
  return summary.required_units === null
    ? `more than ${fmtCount(MAX_UNIT_FACTOR)}× the library`
    : fmtVariants(summary.required_units);
}

/** Section 5.1: the sentence the response calls for, then the numbers it rests on. */
export function headline(response: PlanResponse): Headline {
  const s = response.summary;
  const target = fmtPower(num(s.power_target));
  const effect = fmtFold(num(s.effect_fold));
  const detects = `This design detects a ${effect} effect with ${fmtPower(num(s.power))} power.`;
  const largest = fmtCount(roundDownTwoFigures(Math.exp(MDE_MAX)));
  const mdeFold = toNumber(s.mde_fold);
  const mde = `Smallest effect detectable at ${target} power: ${
    mdeFold === null ? `above ${largest}×` : fmtFold(mdeFold)
  }`;
  const variants = `Variants needed for ${target} power: ${variantsNeeded(s)}`;
  if (mdeFold === null) {
    const sentence = `No effect up to ${largest}× reaches ${target} power with this design.`;
    return { kind: 'unreachable', sentence, mde, variants };
  }
  if (num(s.power) >= num(s.power_target))
    return { kind: 'reaches', sentence: detects, mde, variants };
  const ways = [
    ...(s.required_units === null ? [] : [`${fmtVariants(s.required_units)} variants`]),
    ...(response.designs.some((d) => d.reaches_target) ? ['one of the designs below'] : []),
  ];
  const needs =
    ways.length === 0
      ? `Reaching ${target} needs more than this design and the designs below offer.`
      : `Reaching ${target} needs ${ways.join(', or ')}.`;
  return { kind: 'short', sentence: `${detects} ${needs}`, mde, variants };
}

// --- Assumptions ------------------------------------------------------------------------------

export type Badge = 'you' | 'preset' | 'default' | 'derived';

export interface AssumptionRow {
  name: string;
  label: string;
  /** null for a row that reads as one sentence (the label) instead. */
  value: string | null;
  badge: Badge;
  /** The preset's name when the badge is "preset". */
  preset: string | null;
  /** A value from a placeholder preset (or a preset the page has no info for): W-3. */
  guess: boolean;
}

const REPLICATES_AFFECT_POWER = 'replicates_affect_power';
export const REPLICATE_NOTE = 'Replicate count affects cost, not forecast power';

/** replicates_affect_power reads as one sentence instead of a label and a value. */
function replicateSentence(value: string): string {
  return value === 'FALSE' ? REPLICATE_NOTE : 'Replicate count affects cost and forecast power';
}

const LABELS: Readonly<Record<string, string>> = {
  beta: 'Replicate agreement (β)',
  n_eff_max: 'Most replicates a variant is worth (1 + β)',
  depth_spread: 'Library unevenness',
  depth_p90_p10: 'Reads of a variant at the 90th percentile over one at the 10th',
  baseline: 'Read share per bin without the feature',
  prevalence: 'Variants with the feature',
  n_flagged: 'Variants with the feature (count)',
  effect: 'Effect (log ratio)',
  effect_fold: 'Effect (fold change of the bin ratio)',
  n_folds: 'Folds',
  reads_per_unit_mean: 'Reads per variant (mean)',
};

/** An assumption's value as shown: a share as a percent, a fold, a list, β = ∞ in words. */
export function assumptionValue(name: string, text: string): string {
  if (name === 'baseline')
    return text
      .split(';')
      .map((s) => fmtValue(Number(s)))
      .join(', ');
  const cell = parseCell(text);
  if (typeof cell !== 'number') return text; // TRUE / FALSE, or a text
  if (name === 'beta' && cell === Infinity) return '∞ (no extra noise)';
  if (name === 'prevalence') return `${fmtValue(cell * 100)}%`;
  if (name === 'effect_fold') return fmtFold(cell);
  if (name === 'depth_p90_p10') return `${fmtValue(cell, 2)}×`;
  if (name === 'n_flagged') return fmtCount(cell);
  return fmtValue(cell);
}

/** The source's badge: "user" -> you, "preset:<name>" -> preset, else default or derived. */
export function badgeOf(source: string): { badge: Badge; preset: string | null } {
  if (source === 'user') return { badge: 'you', preset: null };
  if (source.startsWith('preset:')) return { badge: 'preset', preset: source.slice(7) };
  return { badge: source === 'default' ? 'default' : 'derived', preset: null };
}

/** Whether a preset's values are a guess: a placeholder, or one the page knows nothing of. */
export function isGuess(preset: string, presets: readonly PresetInfo[]): boolean {
  return presets.find((p) => p.name === preset)?.placeholder ?? true;
}

/** Section 5.4: one row per assumption, in the response's order. */
export function assumptionRows(
  assumptions: readonly PlanAssumption[],
  presets: readonly PresetInfo[],
): AssumptionRow[] {
  return assumptions.map(({ name, value, source }) => {
    const { badge, preset } = badgeOf(source);
    const replicates = name === REPLICATES_AFFECT_POWER;
    return {
      name,
      label: replicates ? replicateSentence(value) : (LABELS[name] ?? name),
      value: replicates ? null : assumptionValue(name, value),
      badge,
      preset,
      guess: preset !== null && isGuess(preset, presets),
    };
  });
}

/** The value of one assumption as the service wrote it, or null if the response has none. */
export function assumptionText(response: PlanResponse, name: string): string | null {
  return response.assumptions.find((a) => a.name === name)?.value ?? null;
}

// --- Ceiling notice ---------------------------------------------------------------------------

export interface Ceiling {
  title: string;
  text: string;
  /** W-3: set when β came from a placeholder preset. */
  guessNote: string | null;
}

export const CEILING_TITLE = "More sequencing won't get you there.";
export const BETA_GUESS_NOTE =
  'β here is a guess; set it from your own replicates if you have them.';

/** Section 5.2: null unless more reads cannot reach the target. */
export function ceiling(response: PlanResponse, presets: readonly PresetInfo[]): Ceiling | null {
  const s = response.summary;
  if (s.depth_can_reach_target) return null;
  const target = fmtPower(num(s.power_target));
  const beta = response.assumptions.find((a) => a.name === 'beta');
  const betaText = beta === undefined ? '' : ` (β = ${assumptionValue('beta', beta.value)})`;
  const instead =
    s.required_units === null
      ? `Not even ${fmtCount(MAX_UNIT_FACTOR)}× the variants reach ${target}.`
      : `To reach ${target}, use ${fmtVariants(s.required_units)} variants instead of ${fmtCount(s.n_units)}.`;
  const text =
    `Even with unlimited reads, power stops at ${fmtPower(num(s.saturated_power))}, because ` +
    `replicates disagree more than sampling noise explains${betaText}. ${instead}`;
  const source = beta === undefined ? null : badgeOf(beta.source).preset;
  return {
    title: CEILING_TITLE,
    text,
    guessNote: source !== null && isGuess(source, presets) ? BETA_GUESS_NOTE : null,
  };
}

// --- Design frontier --------------------------------------------------------------------------

export interface DesignRow {
  R: number;
  m: number;
  cost: number;
  power: number;
  reachesTarget: boolean;
  chosen: boolean;
}

/** The designs as numbers, sorted by cost, then power descending (5.3). */
export function designRows(designs: readonly PlanDesign[]): DesignRow[] {
  return designs
    .map((d) => ({
      R: d.R,
      m: num(d.m),
      cost: num(d.cost),
      power: num(d.power),
      reachesTarget: d.reaches_target,
      chosen: d.chosen,
    }))
    .sort((a, b) => a.cost - b.cost || b.power - a.power);
}

/** Whether any price is set: some design costs more than 0. */
export const isPriced = (designs: readonly PlanDesign[]): boolean =>
  designs.some((d) => num(d.cost) > 0);

export const REPLICATE_FRONTIER_NOTE =
  'Replicates change the cost here, not the forecast power; the forecast treats every design as one train/test pair (see assumptions).';
export const UNPRICED_NOTE =
  'No prices are set, so the x axis is the depth multiplier; the replicate counts lie on top of each other.';

/** The line on the chosen design, and the INFEASIBLE sentence when no design reaches the target. */
export function choiceText(response: PlanResponse): string {
  const s = response.summary;
  const target = fmtPower(num(s.power_target));
  if (s.choice_status === 'INFEASIBLE') {
    return `No design in the grid reaches ${target}; the strongest is marked.`;
  }
  if (!isPriced(response.designs)) {
    return 'No prices are set, so the designs are not compared by cost.';
  }
  return (
    `Cheapest design that reaches ${target}: ${s.choice_R} replicates at ` +
    `${fmtValue(num(s.choice_m))}× depth, cost ${fmtCost(num(s.choice_cost))}, ` +
    `power ${fmtPower(num(s.choice_power))}.`
  );
}
