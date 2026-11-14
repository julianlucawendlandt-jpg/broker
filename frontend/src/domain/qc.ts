// QC figures of a dataset (spec 5.6). Every number comes from the Dataset DTO.
import type { QcInfo, ReadsInfo } from '../api/service';

export const READ_BUCKETS = ['assigned', 'out_of_window', 'unknown_unit', 'dropped_unit'] as const;
export type ReadBucket = (typeof READ_BUCKETS)[number];

export interface BucketShare {
  bucket: ReadBucket;
  reads: number;
  share: number; // of the row's total; 0 when the total is 0
}

export class QCInvariantError extends Error {
  constructor(readonly row: ReadsInfo) {
    super(
      `reads of ${row.replicate}/${row.channel}: the buckets do not sum to the total ${row.total}`,
    );
    this.name = 'QCInvariantError';
  }
}

/** The four buckets of one reads row with their shares; they sum to `total` (data QC rule). */
export function readBuckets(r: ReadsInfo): BucketShare[] {
  const sum = READ_BUCKETS.reduce((n, b) => n + r[b], 0);
  if (sum !== r.total) throw new QCInvariantError(r);
  return READ_BUCKETS.map((bucket) => ({
    bucket,
    reads: r[bucket],
    share: r.total === 0 ? 0 : r[bucket] / r.total,
  }));
}

export interface DropGroup {
  reason: string;
  count: number;
  units: string[];
}

/** Dropped units grouped by reason, most frequent first, ties by reason. */
export function dropsByReason(qc: QcInfo): DropGroup[] {
  // Linear in the drops: a dataset may drop hundreds of thousands of units.
  const groups = new Map<string, string[]>();
  for (const d of qc.drops) {
    const units = groups.get(d.reason);
    if (units === undefined) groups.set(d.reason, [d.unit_id]);
    else units.push(d.unit_id);
  }
  return [...groups]
    .map(([reason, units]) => ({ reason, count: units.length, units }))
    .sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason));
}

export function keptShare(qc: QcInfo): number | null {
  return qc.units_annotated === 0 ? null : qc.units_kept / qc.units_annotated;
}
