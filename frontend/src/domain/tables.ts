// Table pages to typed rows (spec 5.2).
import type { AnalysisService, TableInfo, TableName, TablePage } from '../api/service';
import { parseCell, type Cell } from './real';

export type TableRecord = Record<string, Cell>;
export type ColumnKind = 'number' | 'boolean' | 'list' | 'text';

/** Columns whose cells are `;`-joined lists (data.export.fmt of a sequence). */
export const LIST_COLUMNS: Readonly<Partial<Record<string, readonly string[]>>> = {
  verdicts: ['modifiers'],
  identifiability: ['ranking'],
};
export const FETCH_ALL_PAGE = 5000; // the API's largest page

export class TableShapeError extends Error {
  constructor(
    readonly table: string,
    readonly rowIndex: number,
  ) {
    super(`table ${table}: row ${rowIndex} does not have one cell per column`);
    this.name = 'TableShapeError';
  }
}

function isListColumn(table: string, column: string): boolean {
  return LIST_COLUMNS[table]?.includes(column) ?? false;
}

/** One record per row keyed by `page.columns`; cells parsed, list columns split. */
export function toRecords(page: TablePage): TableRecord[] {
  return page.rows.map((row, index) => {
    if (row.length !== page.columns.length)
      throw new TableShapeError(page.name, page.offset + index);
    const record: TableRecord = {};
    page.columns.forEach((column, i) => {
      const text = row[i] ?? '';
      record[column] = isListColumn(page.name, column)
        ? text === ''
          ? []
          : text.split(';')
        : parseCell(text);
    });
    return record;
  });
}

/** Every row of a table, in pages of FETCH_ALL_PAGE (for charts only). */
export async function fetchAll(
  service: Pick<AnalysisService, 'getTablePage'>,
  runId: string,
  name: TableName,
  info: TableInfo,
): Promise<TableRecord[]> {
  const out: TableRecord[] = [];
  for (let offset = 0; offset < info.n_rows; offset += FETCH_ALL_PAGE) {
    out.push(...toRecords(await service.getTablePage(runId, name, offset, FETCH_ALL_PAGE)));
  }
  return out;
}

export function columnKind(values: readonly Cell[]): ColumnKind {
  const present = values.filter((v) => v !== null);
  if (present.length === 0) return 'text';
  if (present.every((v) => typeof v === 'number')) return 'number';
  if (present.every((v) => typeof v === 'boolean')) return 'boolean';
  if (present.every((v) => Array.isArray(v))) return 'list';
  return 'text';
}

// The order of kinds when a column mixes them: numbers (NaN last among them), booleans,
// texts, lists, and null at the very end.
function rank(c: Cell): number {
  if (typeof c === 'number') return Number.isNaN(c) ? 1 : 0;
  if (typeof c === 'boolean') return 2;
  if (typeof c === 'string') return 3;
  if (Array.isArray(c)) return 4;
  return 5;
}

/** A total order: -Infinity < numbers < Infinity < NaN < booleans < texts < lists < null. */
export function compareCells(a: Cell, b: Cell): number {
  const ra = rank(a);
  const rb = rank(b);
  if (ra !== rb) return ra - rb;
  if (typeof a === 'number' && typeof b === 'number') {
    return ra === 1 || a === b ? 0 : a < b ? -1 : 1;
  }
  if (typeof a === 'boolean' && typeof b === 'boolean') return Number(a) - Number(b);
  if (typeof a === 'string' && typeof b === 'string') return a.localeCompare(b);
  if (Array.isArray(a) && Array.isArray(b)) return a.join(';').localeCompare(b.join(';'));
  return 0;
}

/** The core task whose results fill a table (data.export.BUILDERS); the others are not task output. */
export const SOURCE_TASK: Readonly<Partial<Record<TableName, string>>> = {
  dispersion: 'T3',
  transfer: 'T4',
  nulls: 'T5',
  forecast: 'T6',
  power: 'T7',
  resolution: 'T8',
  identifiability: 'T9',
  verdicts: 'T10',
  design: 'T11',
};

/**
 * Why a table has no rows: the distinct reasons of its source task when every row of that task
 * in the `tasks` table is SKIPPED; null when the table has no source task or one of them ran.
 */
export function skippedReasons(table: TableName, tasks: readonly TableRecord[]): string[] | null {
  const task = SOURCE_TASK[table];
  const rows = tasks.filter((t) => t.task === task);
  if (task === undefined || rows.length === 0 || rows.some((t) => t.status !== 'SKIPPED')) {
    return null;
  }
  return [...new Set(rows.map((t) => (typeof t.reason === 'string' ? t.reason : '')))].sort();
}
