// The Plan page's design frontier (planning frontend spec 5.3): power against cost (or against
// the depth multiplier when no price is set), one line per replicate count, the target dashed,
// the chosen design the one accented point.
import type { DesignRow } from '../plan/results';
import { droppedNote, VEGA_LITE_SCHEMA, type ChartSpec } from './common';

const Q = 'quantitative' as const;

export function planFrontier(
  rows: readonly DesignRow[],
  target: number,
  priced: boolean,
): ChartSpec {
  const values = rows.filter((r) => Number.isFinite(r.cost) && Number.isFinite(r.power));
  const x = priced
    ? { field: 'cost', type: Q, title: 'cost' }
    : { field: 'm', type: Q, title: 'depth multiplier', scale: { type: 'log' as const, base: 2 } };
  const y = {
    field: 'power',
    type: Q,
    title: 'power',
    scale: { domain: [0, 1] },
    axis: { format: '.0%' },
  };
  const color = { field: 'R', type: 'ordinal' as const, title: 'replicates' };
  const tooltip = [
    { field: 'R', type: 'ordinal' as const, title: 'replicates' },
    { field: 'm', type: Q, title: 'depth ×' },
    { field: 'cost', type: Q, format: ',.2~f' },
    { field: 'power', type: Q, format: '.1%' },
  ];
  const chosen = { filter: 'datum.chosen' };
  return {
    spec: {
      $schema: VEGA_LITE_SCHEMA,
      title: priced ? 'Power and cost of every design' : 'Power of every design by depth',
      data: { values },
      layer: [
        {
          mark: { type: 'line', point: { size: 64, filled: true } },
          encoding: { x, y, color, detail: { field: 'R' }, order: { field: x.field }, tooltip },
        },
        {
          data: { values: [{ target }] },
          mark: { type: 'rule', strokeDash: [6, 4] },
          encoding: { y: { field: 'target', type: Q } },
        },
        {
          transform: [chosen],
          mark: { type: 'point', size: 220, strokeWidth: 2, filled: false },
          encoding: { x, y, color, tooltip },
        },
        {
          transform: [chosen],
          mark: { type: 'text', align: 'left', dx: 10, dy: -10, fontWeight: 600 },
          encoding: { x, y, text: { value: 'chosen' } },
        },
      ],
    },
    note: droppedNote(rows.length - values.length),
  };
}
