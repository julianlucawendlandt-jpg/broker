import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

import Ajv from 'ajv';
import { describe, expect, it } from 'vitest';

import { droppedNote, type ChartSpec } from '../../src/domain/charts/common';
import { nullComparison } from '../../src/domain/charts/nullComparison';
import { powerCurve } from '../../src/domain/charts/powerCurve';
import { readAccounting } from '../../src/domain/charts/readAccounting';
import { resolutionCurve } from '../../src/domain/charts/resolutionCurve';
import { CROSS, transferForest } from '../../src/domain/charts/transferForest';
import { toRecords } from '../../src/domain/tables';
import { tiny } from '../tiny-ribo';

const schemaFile = createRequire(import.meta.url).resolve('vega-lite/vega-lite-schema.json');
const validate = new Ajv({ strict: false, allErrors: true }).compile(
  JSON.parse(readFileSync(schemaFile, 'utf8')) as object,
);

const records = (name: keyof typeof tiny.pages) => toRecords(tiny.pages[name]);
const valuesOf = (chart: ChartSpec) => {
  const data = chart.spec.data;
  if (!data || !('values' in data) || !Array.isArray(data.values)) {
    throw new Error('the spec has no inline values');
  }
  return data.values as Record<string, unknown>[];
};

const BUILT: Record<string, ChartSpec> = {
  transferForest: transferForest(records('transfer'), 'AUG'),
  nullComparison: nullComparison(records('nulls'), 'AUG'),
  powerCurve: powerCurve(records('power'), 'AUG', 0.8),
  resolutionCurve: resolutionCurve(records('resolution')),
  readAccounting: readAccounting(tiny.dataset.qc.reads),
};

describe('charts', () => {
  it.each(Object.entries(BUILT))(
    'CH-01 %s is valid Vega-Lite and matches its snapshot',
    (name, chart) => {
      expect(validate(chart.spec), JSON.stringify(validate.errors?.slice(0, 3))).toBe(true);
      expect(chart.note).toBeNull();
      expect(chart).toMatchSnapshot(name);
    },
  );

  it('CH-01 the transfer forest draws the CROSS row last', () => {
    const values = valuesOf(BUILT.transferForest as ChartSpec);
    expect(values.at(-1)).toMatchObject({ train: CROSS, headline: true });
    expect(values.filter((v) => v.headline)).toHaveLength(1);
  });

  it('CH-01 the read accounting has one bar per replicate and channel', () => {
    const rows = new Set(valuesOf(BUILT.readAccounting as ChartSpec).map((v) => v.row));
    expect(rows.size).toBe(2);
  });

  it('CH-02 non-finite values are not plotted, and counted', () => {
    const rows = records('transfer');
    const bad = rows.map((r, i) =>
      i === 0 ? { ...r, g_rw: Infinity } : i === 1 ? { ...r, g_eu: 1, g_rw: NaN } : r,
    );
    const chart = transferForest(bad, 'AUG');
    const values = valuesOf(chart);
    expect(values).toHaveLength(rows.filter((r) => r.hypothesis === 'AUG').length - 2);
    expect(values.some((v) => typeof v.g_rw === 'number' && !Number.isFinite(v.g_rw))).toBe(false);
    expect(chart.note).toBe('2 values not finite, not plotted');
    expect(droppedNote(1)).toBe('1 value not finite, not plotted');
  });

  it('the power target rule is drawn only when given', () => {
    const layers = (chart: ChartSpec) => ('layer' in chart.spec ? chart.spec.layer.length : 0);
    expect(layers(powerCurve(records('power'), 'AUG'))).toBe(2);
    expect(layers(BUILT.powerCurve as ChartSpec)).toBe(3);
  });

  it('a stratum-less null row is labelled', () => {
    const rows = records('nulls').map((r) => ({ ...r, stratum: null }));
    expect(valuesOf(nullComparison(rows, 'AUG'))[0]?.stratum).toBe('all units');
  });
});
