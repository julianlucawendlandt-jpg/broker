import { describe, expect, it } from 'vitest';

import { dropsByReason, keptShare, QCInvariantError, readBuckets } from '../../src/domain/qc';
import { tiny } from '../tiny-ribo';

const qc = tiny.dataset.qc;

describe('qc', () => {
  it('QC-01 readBuckets of R1', () => {
    const r1 = qc.reads.find((r) => r.replicate === 'R1');
    if (r1 === undefined) throw new Error('no R1');
    const buckets = readBuckets(r1);
    expect(buckets.map((b) => [b.bucket, b.reads])).toEqual([
      ['assigned', 10],
      ['out_of_window', 5],
      ['unknown_unit', 0],
      ['dropped_unit', 7],
    ]);
    expect(buckets.reduce((s, b) => s + b.share, 0)).toBeCloseTo(1, 12);
  });

  it('QC-01 buckets that do not sum to the total throw', () => {
    const [row] = qc.reads;
    if (row === undefined) throw new Error('no reads');
    expect(() => readBuckets({ ...row, total: row.total + 1 })).toThrow(QCInvariantError);
    const empty = {
      ...row,
      total: 0,
      assigned: 0,
      out_of_window: 0,
      unknown_unit: 0,
      dropped_unit: 0,
    };
    expect(readBuckets(empty).every((b) => b.share === 0)).toBe(true);
  });

  it('QC-02 dropsByReason', () => {
    expect(dropsByReason(qc)).toEqual([
      { reason: 'BAD_START', count: 1, units: ['t5'] },
      { reason: 'EXCLUDED_GROUP', count: 1, units: ['t4'] },
      { reason: 'NO_READS', count: 1, units: ['t6'] },
      { reason: 'SHORT_LEADER', count: 1, units: ['t3'] },
    ]);
    const twice = { ...qc, drops: [...qc.drops, { unit_id: 't9', reason: 'NO_READS' }] };
    expect(dropsByReason(twice)[0]).toEqual({ reason: 'NO_READS', count: 2, units: ['t6', 't9'] });
  });

  it('QC-02 dropsByReason is linear in the drops (FC-17)', () => {
    const drops = Array.from({ length: 200_000 }, (_, k) => ({
      unit_id: `u${k}`,
      reason: k % 4 === 0 ? 'LOW_READS' : 'SUBSAMPLED',
    }));
    const start = performance.now();
    const groups = dropsByReason({ ...qc, drops });
    expect(performance.now() - start).toBeLessThan(1000);
    expect(groups.map((g) => [g.reason, g.count])).toEqual([
      ['SUBSAMPLED', 150_000],
      ['LOW_READS', 50_000],
    ]);
    expect(groups[1]?.units.slice(0, 2)).toEqual(['u0', 'u4']);
  });

  it('keptShare', () => {
    expect(keptShare(qc)).toBeCloseTo(2 / 6, 12);
    expect(keptShare({ ...qc, units_annotated: 0, units_kept: 0 })).toBeNull();
  });
});
