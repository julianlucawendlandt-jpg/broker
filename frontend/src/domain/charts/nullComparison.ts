import type { TableRecord } from '../tables';
import { droppedNote, finiteRows, ofHypothesis, VEGA_LITE_SCHEMA, type ChartSpec } from './common';

/** Per stratum of `hypothesis` (table `nulls`): null mean +- 1 sd as a range, g_obs as a point. */
export function nullComparison(rows: readonly TableRecord[], hypothesis: string): ChartSpec {
  const { values, dropped } = finiteRows(ofHypothesis(rows, hypothesis), [
    'g_obs',
    'null_mean',
    'null_sd',
  ]);
  const data = values.map((r) => ({
    ...r,
    stratum: r.stratum === null ? 'all units' : String(r.stratum),
  }));
  const y = { field: 'stratum', type: 'nominal', sort: null, title: 'stratum' } as const;
  const tooltip = [
    { field: 'stratum' },
    { field: 'g_obs', type: 'quantitative', format: '.3g' },
    { field: 'null_mean', type: 'quantitative', format: '.3g' },
    { field: 'null_sd', type: 'quantitative', format: '.3g' },
    { field: 'n_perm', type: 'quantitative' },
    { field: 'p', type: 'quantitative', format: '.2g' },
  ] as const;
  return {
    spec: {
      $schema: VEGA_LITE_SCHEMA,
      title: `Observed gain of ${hypothesis} against its permutation null`,
      data: { values: data },
      transform: [
        { calculate: 'datum.null_mean - datum.null_sd', as: 'null_lo' },
        { calculate: 'datum.null_mean + datum.null_sd', as: 'null_hi' },
      ],
      layer: [
        {
          transform: [{ filter: 'isValid(datum.null_mean) && isValid(datum.null_sd)' }],
          mark: { type: 'rule', strokeWidth: 6, opacity: 0.35 },
          encoding: {
            y,
            x: { field: 'null_lo', type: 'quantitative', title: 'g' },
            x2: { field: 'null_hi' },
            tooltip: [...tooltip],
          },
        },
        {
          transform: [{ filter: 'isValid(datum.null_mean)' }],
          mark: { type: 'tick' },
          encoding: { y, x: { field: 'null_mean', type: 'quantitative' }, tooltip: [...tooltip] },
        },
        {
          mark: { type: 'point', filled: true, size: 90 },
          encoding: { y, x: { field: 'g_obs', type: 'quantitative' }, tooltip: [...tooltip] },
        },
      ],
    },
    note: droppedNote(dropped),
  };
}
