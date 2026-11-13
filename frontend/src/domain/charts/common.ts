// Shared parts of the Vega-Lite spec builders (spec 5.7): pure functions of typed records.
import type { TopLevelSpec } from 'vega-lite';

import type { TableRecord } from '../tables';

export const VEGA_LITE_SCHEMA = 'https://vega.github.io/schema/vega-lite/v6.json';

/** A spec with inline data, and the note shown under it (null when nothing was left out). */
export interface ChartSpec {
  spec: TopLevelSpec;
  note: string | null;
}

export interface Plottable {
  values: TableRecord[];
  dropped: number; // non-finite values among the plotted fields
}

/**
 * The rows whose plotted `fields` are all finite or absent (null). A row with an infinite or
 * NaN value is left out; each such value is counted.
 */
export function finiteRows(rows: readonly TableRecord[], fields: readonly string[]): Plottable {
  let dropped = 0;
  const values = rows.filter((row) => {
    const bad = fields.filter((f) => {
      const v = row[f];
      return typeof v === 'number' && !Number.isFinite(v);
    }).length;
    dropped += bad;
    return bad === 0;
  });
  return { values, dropped };
}

export function droppedNote(dropped: number): string | null {
  if (dropped === 0) return null;
  return `${dropped} ${dropped === 1 ? 'value' : 'values'} not finite, not plotted`;
}

export function ofHypothesis(rows: readonly TableRecord[], hypothesis: string): TableRecord[] {
  return rows.filter((r) => r.hypothesis === hypothesis);
}
