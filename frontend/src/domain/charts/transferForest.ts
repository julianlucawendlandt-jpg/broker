import type { TableRecord } from '../tables';
import { droppedNote, finiteRows, ofHypothesis, VEGA_LITE_SCHEMA, type ChartSpec } from './common';

/** The `train` (and `test`) of the row data.export writes for the pooled cross-pair estimate. */
export const CROSS = 'CROSS';

/**
 * One row per train -> test pair of `hypothesis` (table `transfer`): g_rw as a point, its
 * interval as a rule where the table has one, a zero line. The CROSS headline row is drawn
 * last and larger.
 */
export function transferForest(rows: readonly TableRecord[], hypothesis: string): ChartSpec {
  const own = ofHypothesis(rows, hypothesis);
  const ordered = [
    ...own.filter((r) => r.train !== CROSS),
    ...own.filter((r) => r.train === CROSS),
  ];
  const { values, dropped } = finiteRows(ordered, ['g_rw', 'ci_rw_lo', 'ci_rw_hi']);
  const data = values.map((r) => ({
    ...r,
    pair: r.train === CROSS ? 'CROSS (pooled)' : `${String(r.train)} → ${String(r.test)}`,
    headline: r.train === CROSS,
  }));
  const y = { field: 'pair', type: 'nominal', sort: null, title: 'train → test' } as const;
  return {
    spec: {
      $schema: VEGA_LITE_SCHEMA,
      title: `Transfer of ${hypothesis}: g_rw per pair`,
      data: { values: data },
      layer: [
        {
          data: { values: [{}] },
          mark: { type: 'rule', strokeDash: [4, 4] },
          encoding: { x: { datum: 0 } },
        },
        {
          transform: [{ filter: 'isValid(datum.ci_rw_lo) && isValid(datum.ci_rw_hi)' }],
          mark: { type: 'rule', strokeWidth: 2 },
          encoding: {
            y,
            x: { field: 'ci_rw_lo', type: 'quantitative', title: 'g_rw' },
            x2: { field: 'ci_rw_hi' },
          },
        },
        {
          mark: { type: 'point', filled: true },
          encoding: {
            y,
            x: { field: 'g_rw', type: 'quantitative', title: 'g_rw' },
            size: {
              field: 'headline',
              type: 'nominal',
              scale: { domain: [false, true], range: [40, 160] },
              legend: null,
            },
            tooltip: [
              { field: 'pair', title: 'pair' },
              { field: 'g_rw', type: 'quantitative', format: '.3g' },
              { field: 'g_eu', type: 'quantitative', format: '.3g' },
              { field: 'ci_rw_lo', type: 'quantitative', format: '.3g' },
              { field: 'ci_rw_hi', type: 'quantitative', format: '.3g' },
              { field: 'n_units', type: 'quantitative' },
            ],
          },
        },
      ],
    },
    note: droppedNote(dropped),
  };
}
