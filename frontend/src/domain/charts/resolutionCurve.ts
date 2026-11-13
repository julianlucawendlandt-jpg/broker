import type { TableRecord } from '../tables';
import { droppedNote, finiteRows, VEGA_LITE_SCHEMA, type ChartSpec } from './common';

/**
 * Agreement r against bin width w (table `resolution`), one line per depth fraction, with its
 * interval as a band; each fraction's effective width as a dashed rule.
 */
export function resolutionCurve(rows: readonly TableRecord[]): ChartSpec {
  const { values, dropped } = finiteRows(rows, ['w', 'r', 'ci_lo', 'ci_hi', 'effective_width']);
  const x = { field: 'w', type: 'quantitative', title: 'bin width w' } as const;
  const color = { field: 'fraction', type: 'nominal', title: 'depth fraction' } as const;
  return {
    spec: {
      $schema: VEGA_LITE_SCHEMA,
      title: 'Resolution: agreement by bin width',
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
            y: { field: 'r', type: 'quantitative', title: 'agreement r' },
            tooltip: [
              { field: 'fraction', type: 'quantitative' },
              { field: 'w', type: 'quantitative' },
              { field: 'r', type: 'quantitative', format: '.3g' },
              { field: 'ci_lo', type: 'quantitative', format: '.3g' },
              { field: 'ci_hi', type: 'quantitative', format: '.3g' },
              { field: 'effective_width', type: 'quantitative' },
            ],
          },
        },
        {
          transform: [
            { filter: 'isValid(datum.effective_width)' },
            {
              aggregate: [{ op: 'min', field: 'effective_width', as: 'effective_width' }],
              groupby: ['fraction'],
            },
          ],
          mark: { type: 'rule', strokeDash: [4, 4] },
          encoding: { x: { field: 'effective_width', type: 'quantitative' }, color },
        },
      ],
    },
    note: droppedNote(dropped),
  };
}
