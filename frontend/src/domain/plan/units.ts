// The Plan page's units (planning frontend spec 4, W-2): what a person types, what the API
// takes, and how the page shows the API's numbers. Every conversion is here, tested both ways.

/** The effect as a fold change of the top-to-bottom bin ratio <-> as the API's log ratio. */
export const foldToEffect = (fold: number): number => Math.log(fold);
export const effectToFold = (effect: number): number => Math.exp(effect);

/** A percent the person types <-> the share the API takes. */
export const percentToShare = (percent: number): number => percent / 100;
export const shareToPercent = (share: number): number => share * 100;

/** A number as the API takes it: a finite number, or "Infinity" for an infinite one. */
export function toApiReal(x: number): number | 'Infinity' {
  return x === Infinity ? 'Infinity' : x;
}

const SUFFIX: Record<string, number> = { k: 1e3, K: 1e3, M: 1e6, G: 1e9 };
// Digits with optional thousands commas (in groups of three) or plain digits, an optional
// fraction and exponent, an optional k/M/G suffix. No sign: every amount is >= 0.
const AMOUNT = /^((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?([kKMG])?$/;

/**
 * A non-negative amount as typed: "20M", "2e7", "20,000,000", "1.5k" -> its number; anything
 * else (text, a sign, a misplaced comma) -> null.
 */
export function parseAmount(text: string): number | null {
  const match = AMOUNT.exec(text.trim());
  if (match === null) return null;
  const [whole, , suffix] = match;
  const digits = (suffix === undefined ? whole : whole.slice(0, -1)).replaceAll(',', '');
  const value = Number(digits) * (suffix === undefined ? 1 : (SUFFIX[suffix] ?? 1));
  return Number.isFinite(value) ? value : null;
}

// Rounding works on decimal fractions held in binary (0.29 * 100 is 28.999999999999996). These
// nudges undo that representation error and are far below any digit that is shown.
const NUDGE = 1e-9; // absolute, on values of a few hundred at most
const RELATIVE_NUDGE = 1e-12; // relative: a power of 1 - 1e-11 still shows as 99%

/** W-2: a power down to a whole percent ("79%" for 0.796); "—" for a missing value. */
export function fmtPower(p: number | null): string {
  if (p === null || !Number.isFinite(p)) return '—';
  return `${Math.floor(p * 100 * (1 + RELATIVE_NUDGE))}%`;
}
/** W-2: a fold up to two decimals, thousands grouped ("1.33×" for 1.3201, "22,026.47×"). */
export function fmtFold(fold: number): string {
  if (fold === Infinity) return '∞×';
  if (Number.isNaN(fold)) return '—';
  const up = Math.ceil(fold * 100 - NUDGE) / 100;
  return `${up.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}×`;
}

/** An exact count with thousands grouped ("10,000"). */
export const fmtCount = (n: number): string => n.toLocaleString('en-US');

/** A number with `digits` significant digits, thousands grouped ("2,000", "0.405", "∞"). */
export function fmtValue(x: number, digits = 3): string {
  if (x === Infinity) return '∞';
  if (!Number.isFinite(x)) return '—';
  return x.toLocaleString('en-US', { maximumSignificantDigits: digits });
}

/** A cost: thousands grouped, at most two decimals ("3,600", "12.5"). */
export function fmtCost(x: number): string {
  if (x === Infinity) return '∞';
  if (!Number.isFinite(x)) return '—';
  return x.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

/** A count up to two significant figures, never below the count (25,310 -> 26,000). */
export function roundUpTwoFigures(n: number): number {
  if (n < 100) return Math.ceil(n);
  const step = 10 ** (Math.floor(Math.log10(n)) - 1);
  return Math.ceil(n / step - NUDGE) * step;
}

/** W-2: a number of variants, rounded up, as "about 26,000". */
export const fmtVariants = (n: number): string => `about ${fmtCount(roundUpTwoFigures(n))}`;

/** A count down to two significant figures, never above the count (22,026 -> 22,000). */
export function roundDownTwoFigures(n: number): number {
  if (n < 100) return Math.floor(n);
  const step = 10 ** (Math.floor(Math.log10(n)) - 1);
  return Math.floor(n / step + NUDGE) * step;
}
