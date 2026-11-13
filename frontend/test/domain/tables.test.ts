import { describe, expect, it } from 'vitest';

import {
  columnKind,
  compareCells,
  fetchAll,
  skippedReasons,
  TableShapeError,
  toRecords,
} from '../../src/domain/tables';
import type { Cell } from '../../src/domain/real';
import { FakeAnalysisService } from '../fake-service';
import { tiny } from '../tiny-ribo';

describe('tables', () => {
  it('TB-01 toRecords on the verdicts page', () => {
    const records = toRecords(tiny.pages.verdicts);
    expect(records).toHaveLength(2);
    for (const r of records) {
      expect(Array.isArray(r.modifiers)).toBe(true);
      expect(typeof r.g_rw).toBe('number');
      expect(typeof r.p).toBe('number');
    }
    expect(records[1]?.modifiers).toEqual(['RESOLUTION_LIMITED', 'TRANSFER_INCONSISTENT']);
    expect(records[0]?.reason).toBeNull();
  });

  it('TB-01 a short row throws TableShapeError naming the row', () => {
    const page = { ...tiny.pages.verdicts, rows: [tiny.pages.verdicts.rows[0] ?? [], ['x']] };
    expect(() => toRecords(page)).toThrow(TableShapeError);
    expect(() => toRecords(page)).toThrow(/row 1/);
  });

  it('an empty list cell is an empty list', () => {
    const page = { ...tiny.pages.identifiability, rows: [['d', 's', 'AUG', 'OK', '1.0', 'X', '']] };
    expect(toRecords(page)[0]?.ranking).toEqual([]);
  });

  it('TB-02 compareCells is a total order', () => {
    const cells: Cell[] = [3, null, NaN, -Infinity, 'b', Infinity, 'a', 1];
    const sorted = [...cells].sort(compareCells);
    expect(sorted).toEqual([-Infinity, 1, 3, Infinity, NaN, 'a', 'b', null]);
  });

  it('compareCells orders booleans and lists', () => {
    const cells: Cell[] = [['b'], true, null, ['a'], false, 'x', 2];
    expect([...cells].sort(compareCells)).toEqual([2, false, true, 'x', ['a'], ['b'], null]);
    expect(compareCells(NaN, NaN)).toBe(0);
    expect(compareCells(1, 1)).toBe(0);
    expect(compareCells(null, null)).toBe(0);
  });

  it('TB-03 fetchAll pages through 12 001 rows', async () => {
    const fake = FakeAnalysisService.tinyRibo();
    const runId = fake.finishedRunId;
    const base = tiny.pages.tasks;
    const rows = Array.from({ length: 12_001 }, (_, i) => base.columns.map((c) => `${c}${i}`));
    fake.setTable(runId, { ...base, rows, total: rows.length });
    const info = { name: 'tasks', columns: base.columns, n_rows: rows.length };
    const records = await fetchAll(fake, runId, 'tasks', info);
    expect(fake.callsOf('getTablePage')).toEqual([
      [runId, 'tasks', 0, 5000],
      [runId, 'tasks', 5000, 5000],
      [runId, 'tasks', 10_000, 5000],
    ]);
    expect(records).toHaveLength(12_001);
    expect(records.map((r) => r.task)).toEqual(rows.map((r) => r[base.columns.indexOf('task')]));
  });

  it('columnKind', () => {
    expect(columnKind([1, null, NaN])).toBe('number');
    expect(columnKind([true, null])).toBe('boolean');
    expect(columnKind([['a'], []])).toBe('list');
    expect(columnKind(['a', 1])).toBe('text');
    expect(columnKind([null])).toBe('text');
  });
});

describe('skippedReasons', () => {
  const tasks = toRecords(tiny.pages.tasks);

  it('names the reason when every task feeding the table was skipped', () => {
    expect(skippedReasons('identifiability', tasks)).toEqual(['NO_MECHANISTIC_MODEL']);
  });

  it('is null when the task ran, or the table is not task output', () => {
    expect(skippedReasons('transfer', tasks)).toBeNull();
    expect(skippedReasons('qc_reads', tasks)).toBeNull();
    expect(skippedReasons('design', [])).toBeNull();
  });
});
