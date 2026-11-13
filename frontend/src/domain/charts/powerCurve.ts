import type { TableRecord } from '../tables';
import { droppedNote, finiteRows, ofHypothesis, VEGA_LITE_SCHEMA, type ChartSpec } from './common';

/**
 * Power against replicates R for `hypothesis` (table `power`), one line per depth m, with its
 * interval as a band; a dashed rule at `powerTarget` (the run's power_target) when given. The
 * table's `threshold` is the null threshold of the statistic, not a power: it is in the tooltip.
 */
export function powerCurve(
  rows: readonly TableRecord[],
  hypothesis: string,
  powerTarget?: number,
): ChartSpec {
  const { values, dropped } = finiteRows(ofHypothesis(rows, hypothesis), [
    'R',
    'power',
    'ci_lo',
    'ci_hi',
  ]);
  const x = { field: 'R', type: 'quantitative', title: 'replicates R' } as const;
  const color = { field: 'm', type: 'nominal', title: 'depth m' } as const;
  const target =
    powerTarget === undefined
      ? []
      : [
          {
            data: { values: [{ target: powerTarget }] },
            mark: { type: 'rule' as const, strokeDash: [6, 4] },
            encoding: { y: { field: 'target', type: 'quantitative' as const } },
          },
        ];
  return {
    spec: {
      $schema: VEGA_LITE_SCHEMA,
      title: `Power of ${hypothesis} by design`,
      data: { values },
      layer: [
        {
          mark: { type: 'area', opacity: 0.2 },
          encoding: {
            x,
            color,
            y: { field: 'ci_lo', type: 'quantitative' },
            y2: { field: 'ci_hi' },
          },
        },
        {
          mark: { type: 'line', point: true },
          encoding: {
            x,
            color,
            y: { field: 'power', type: 'quantitative', title: 'power', scale: { domain: [0, 1] } },
            tooltip: [
              { field: 'R', type: 'quantitative' },
              { field: 'm', type: 'quantitative' },
              { field: 'N', type: 'quantitative' },
              { field: 'power', type: 'quantitative', format: '.3g' },
              { field: 'ci_lo', type: 'quantitative', format: '.3g' },
              { field: 'ci_hi', type: 'quantitative', format: '.3g' },
              { field: 'threshold', type: 'quantitative', format: '.3g' },
              { field: 'n_sim', type: 'quantitative' },
            ],
          },
        },
        ...target,
      ],
    },
    note: droppedNote(dropped),
  };
}
