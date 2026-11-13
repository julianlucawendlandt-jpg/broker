import { describe, expect, it } from 'vitest';

import {
  describeChange,
  diffSettings,
  formatValue,
  initialSettings,
  readOnlyKeys,
  settingsSchema,
  stableJson,
  toFormValues,
} from '../../src/domain/settings';
import { copy, ribo, tiny } from '../tiny-ribo';

const initial = () => initialSettings(ribo(), tiny.dataset);
const schema = () => settingsSchema(ribo(), tiny.dataset);

describe('settings', () => {
  it('ST-01 initialSettings: manifest values over adapter defaults', () => {
    expect(initial()).toMatchObject({
      n_perm: 3,
      n_sim: 2,
      n_boot: 5,
      min_total: 1,
      bin_widths: [1],
      depth_fractions: [1.0],
      n_folds: 5,
      alpha: 0.05,
      hypotheses: ['AUG', 'SW'],
    });
  });

  it('unknown manifest keys are kept and read-only', () => {
    const ds = copy(tiny.dataset);
    ds.manifest_analysis = { ...ds.manifest_analysis, legacy_flag: true };
    const values = initialSettings(ribo(), ds);
    expect(values.legacy_flag).toBe(true);
    expect(readOnlyKeys(ribo(), values)).toEqual(['legacy_flag']);
    expect(readOnlyKeys(ribo(), initial())).toEqual([]);
  });

  it('ST-02 settingsSchema rejects what is certainly wrong and accepts the initial settings', () => {
    const base = initial();
    expect(schema().safeParse(base).success).toBe(true);
    for (const bad of [{ alpha: 2 }, { n_perm: 0 }, { hypotheses: [] }, { hypotheses: ['XYZ'] }]) {
      expect(schema().safeParse({ ...base, ...bad }).success, JSON.stringify(bad)).toBe(false);
    }
  });

  it('the schema reads the form text', () => {
    const form = toFormValues(ribo(), initial());
    expect(form).toMatchObject({
      n_perm: '3',
      bin_widths: '1',
      strata: 'dist',
      hypotheses: ['AUG', 'SW'],
    });
    const parsed = schema().parse({
      ...form,
      n_perm: ' 199 ',
      n_folds: '',
      strata: '',
      bin_widths: '1, 5,10',
      baseline_covariates: 'dist_aug, dist_5p',
      design_space: '{"replicates": [2], "depth_multipliers": [1], "channels": []}',
    });
    expect(parsed).toMatchObject({
      n_perm: 199,
      n_folds: null,
      strata: null,
      bin_widths: [1, 5, 10],
      baseline_covariates: ['dist_aug', 'dist_5p'],
      design_space: { replicates: [2] },
    });
    expect(schema().parse({ ...form, bin_widths: '' }).bin_widths).toEqual([]);
  });

  it('the schema reports unreadable text', () => {
    const form = toFormValues(ribo(), initial());
    for (const bad of [
      { n_perm: 'many' },
      { n_perm: '' },
      { n_perm: '1.5' },
      { alpha: '1' },
      { delta_star: 'x' },
      { design_space: '{oops' },
      { design_space: '[1]' },
    ]) {
      expect(schema().safeParse({ ...form, ...bad }).success, JSON.stringify(bad)).toBe(false);
    }
  });

  it('ST-03 diffSettings', () => {
    const base = initial();
    expect(diffSettings(base, copy(base))).toEqual({});
    expect(diffSettings(base, { ...base, n_perm: 199 })).toEqual({ n_perm: 199 });
    expect(diffSettings(base, { ...base, hypotheses: ['SW', 'AUG'] })).toEqual({
      hypotheses: ['SW', 'AUG'],
    });
  });

  it('describeChange and formatValue', () => {
    expect(describeChange('n_perm', 99, 199)).toBe('n_perm: 99 → 199');
    expect(describeChange('strata', 'dist', null)).toBe('strata: dist → none');
    expect(formatValue([1, 5])).toBe('1, 5');
    expect(formatValue({ a: 1 })).toBe('{"a":1}');
    expect(formatValue(undefined)).toBe('');
    expect(formatValue(true)).toBe('true');
  });

  it('stableJson sorts object keys, not lists', () => {
    expect(stableJson({ b: 1, a: { d: 2, c: 3 } })).toBe('{"a":{"c":3,"d":2},"b":1}');
    expect(stableJson([2, 1])).toBe('[2,1]');
  });
});

describe('settingsSchema guard', () => {
  it('names a setting whose type the schema does not know (a newer server)', () => {
    const adapter = copy(ribo());
    adapter.settings = [{ name: 'flag', type: 'bool' as never, default: false }];
    expect(() => settingsSchema(adapter, tiny.dataset)).toThrow(
      'setting flag has an unknown type bool',
    );
  });
});
