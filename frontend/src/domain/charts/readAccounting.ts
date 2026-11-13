import type { ReadsInfo } from '../../api/service';
import { READ_BUCKETS, readBuckets } from '../qc';
import { VEGA_LITE_SCHEMA, type ChartSpec } from './common';

/** One stacked horizontal bar per replicate x channel: its reads in the four buckets. */
export function readAccounting(reads: readonly ReadsInfo[]): ChartSpec {
  const values = reads.flatMap((r) =>
    readBuckets(r).map((b) => ({ row: `${r.replicate} · ${r.channel}`, ...b })),
  );
  return {
    spec: {
      $schema: VEGA_LITE_SCHEMA,
      title: 'Read accounting per replicate and channel',
      data: { values },
      mark: { type: 'bar' },
      encoding: {
        y: { field: 'row', type: 'nominal', sort: null, title: 'replicate · channel' },
        x: { field: 'reads', type: 'quantitative', stack: 'zero', title: 'reads' },
        color: { field: 'bucket', type: 'nominal', sort: [...READ_BUCKETS], title: 'bucket' },
        tooltip: [
          { field: 'row', title: 'replicate · channel' },
          { field: 'bucket' },
          { field: 'reads', type: 'quantitative' },
          { field: 'share', type: 'quantitative', format: '.1%' },
        ],
      },
    },
    note: null,
  };
}
