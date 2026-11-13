// Numbers as the API sends them, and how they are shown (spec 5.1).
import type { Real } from '../api/service';

/** A table cell after parsing; `;`-joined list columns become string[] (see tables.ts). */
export type Cell = string | number | boolean | null | string[];

const NON_FINITE: Record<string, number> = {
  Infinity: Infinity,
  '-Infinity': -Infinity,
  NaN: NaN,
};
// The texts data.export.fmt writes for non-finite floats (Python's repr).
const NON_FINITE_CELL: Record<string, number> = { inf: Infinity, '-inf': -Infinity, nan: NaN };
const DECIMAL = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const MINUS = '−';

export function toNumber(x: Real | null): number | null {
  if (x === null) return null;
  return typeof x === 'number' ? x : (NON_FINITE[x] ?? NaN);
}

/** The number a decimal text spells ("0.25", "-3", "1e-05"), or null for any other text. */
export function parseNumber(s: string): number | null {
  return DECIMAL.test(s) ? Number(s) : null;
}

/**
 * The inverse of data.export.fmt for one cell: "" -> null; TRUE / FALSE -> boolean; inf, -inf,
 * nan -> +-Infinity / NaN; a decimal number -> number; anything else unchanged. Lists are not
 * split here.
 */
export function parseCell(s: string): Cell {
  if (s === '') return null;
  if (s === 'TRUE') return true;
  if (s === 'FALSE') return false;
  const special = NON_FINITE_CELL[s];
  if (special !== undefined) return special;
  return parseNumber(s) ?? s;
}

/**
 * `digits` significant digits, trailing zeros kept; exponent form when |x| >= 1e4 or
 * 0 < |x| < 1e-3. An integer below 1e4 is shown as it is ("18", not "18.0").
 */
export function fmtNum(x: number | null, digits = 3): string {
  if (x === null) return '—';
  if (Number.isNaN(x)) return 'NaN';
  if (x === Infinity) return '∞';
  if (x === -Infinity) return `${MINUS}∞`;
  const size = Math.abs(x);
  if (size >= 1e4 || (size > 0 && size < 1e-3)) return x.toExponential(digits - 1);
  if (Number.isInteger(x)) return String(x);
  const fixed = x.toPrecision(digits);
  // toPrecision itself switches to an exponent when the integer part has more than `digits`
  // digits; below 1e4 the rounded value is shown as a plain number instead.
  return fixed.includes('e') ? String(Number(fixed)) : fixed;
}

/** A p value with 2 digits; the smallest attainable permutation p, 1 / (nPerm + 1), as "<= p". */
export function fmtP(p: number | null, nPerm?: number): string {
  const text = fmtNum(p, 2);
  if (p === null || nPerm === undefined) return text;
  return Math.abs(p - 1 / (nPerm + 1)) < 1e-12 ? `≤ ${text}` : text;
}

export function fmtCI(lo: number | null, hi: number | null): string {
  if (lo === null || hi === null) return '—';
  return `[${fmtNum(lo)}, ${fmtNum(hi)}]`;
}
