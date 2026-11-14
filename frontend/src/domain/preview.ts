// A feature preview as a table and a few facts (builder spec 5.6).
import type { FeaturePreview } from '../api/service';
import { fmtNum, toNumber, type Cell } from './real';
import type { TableRecord } from './tables';
import type { Fact } from './validation';

/** `id`, every unit field in first-seen order, then `value`. */
export function previewColumns(preview: FeaturePreview): string[] {
  const fields = new Set(preview.units.flatMap((u) => Object.keys(u.fields)));
  return ['id', ...fields, 'value'];
}

/** A JSON value as a table cell: lists and objects as compact JSON, scalars as they are. */
function cell(value: unknown): Cell {
  if (value !== null && typeof value === 'object') return JSON.stringify(value);
  return value as string | number | boolean | null;
}

export function previewRecords(preview: FeaturePreview): TableRecord[] {
  return preview.units.map((u) => ({
    id: u.id,
    ...Object.fromEntries(Object.entries(u.fields).map(([k, v]) => [k, cell(v)])),
    value: cell(u.value),
  }));
}

/** Units and missing values; the levels used (categorical) or the mean and SD (continuous). */
export function distributionFacts(preview: FeaturePreview): Fact[] {
  const d = preview.distribution;
  const facts: Fact[] = [
    { label: 'Units', value: String(d.n_units) },
    { label: 'Missing', value: String(d.n_missing) },
  ];
  if (d.levels_used !== null) facts.push({ label: 'Levels used', value: String(d.levels_used) });
  if (d.mean !== null) facts.push({ label: 'Mean', value: fmtNum(toNumber(d.mean)) });
  if (d.sd !== null) facts.push({ label: 'SD', value: fmtNum(toNumber(d.sd)) });
  return facts;
}
