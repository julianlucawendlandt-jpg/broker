// A table of parsed records (spec 7.7, 7.8): sorting with compareCells and a text filter on the
// rows given (one page when paged), numbers right-aligned with fmtNum, the raw value on hover;
// optionally a checkbox per row (discovery's candidate selection).
import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type FilterFn,
  type SortingState,
} from '@tanstack/react-table';
import { useMemo, useState, type ReactNode } from 'react';

import { fmtNum, type Cell } from '../domain/real';
import { columnKind, compareCells, type ColumnKind, type TableRecord } from '../domain/tables';

export const PAGE_SIZES = [50, 200, 500] as const;

export interface Paging {
  offset: number;
  limit: number;
  total: number;
  onOffset: (offset: number) => void;
  onLimit: (limit: number) => void;
}

/** A checkbox per row: the row's `keyColumn` value names it. */
export interface RowSelect {
  keyColumn: string;
  selected: ReadonlySet<string>;
  onToggle: (key: string) => void;
  /** Whether the row can be selected (default: every row). */
  enabled?: (row: TableRecord) => boolean;
}

export interface DataTableProps {
  columns: readonly string[];
  rows: readonly TableRecord[];
  paging?: Paging;
  /** Extra toolbar content (download buttons and the like). */
  actions?: ReactNode;
  onRowClick?: (row: TableRecord) => void;
  caption?: string;
  /** The filter text the table opens with. */
  initialFilter?: string;
  select?: RowSelect;
}

/** A cell as shown. */
export function showCell(c: Cell): string {
  if (c === null) return '—';
  if (typeof c === 'number') return fmtNum(c);
  if (typeof c === 'boolean') return c ? 'TRUE' : 'FALSE';
  if (Array.isArray(c)) return c.join(', ');
  return c;
}

/** A cell as the server wrote it (full precision; lists `;`-joined). */
export function rawCell(c: Cell): string {
  if (c === null) return '';
  if (Array.isArray(c)) return c.join(';');
  return String(c);
}

const matches: FilterFn<TableRecord> = (row, _columnId, query: string) => {
  const q = query.trim().toLowerCase();
  if (q === '') return true;
  return Object.values(row.original).some((c) => {
    const shown = showCell(c).toLowerCase();
    return shown.includes(q) || rawCell(c).toLowerCase().includes(q);
  });
};

export function DataTable({
  columns,
  rows,
  paging,
  actions,
  onRowClick,
  caption,
  initialFilter = '',
  select,
}: DataTableProps) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [filter, setFilter] = useState(initialFilter);

  const kinds = useMemo(
    () =>
      Object.fromEntries(
        columns.map((c) => [c, columnKind(rows.map((r) => r[c] ?? null))]),
      ) as Record<string, ColumnKind>,
    [columns, rows],
  );

  const columnDefs = useMemo<ColumnDef<TableRecord>[]>(
    () =>
      columns.map((name) => ({
        id: name,
        header: name,
        accessorFn: (r) => r[name] ?? null,
        sortingFn: (a, b, id) => compareCells(a.getValue<Cell>(id), b.getValue<Cell>(id)),
        sortUndefined: false,
        sortDescFirst: false, // the first click sorts ascending, whatever the kind
      })),
    [columns],
  );

  // eslint-disable-next-line react-hooks/incompatible-library -- no React Compiler in this build; TanStack Table re-renders through its own state
  const table = useReactTable<TableRecord>({
    data: rows as TableRecord[],
    columns: columnDefs,
    state: { sorting, globalFilter: filter },
    onSortingChange: setSorting,
    onGlobalFilterChange: setFilter,
    globalFilterFn: matches,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
  });

  const shown = table.getRowModel().rows;
  const scope = paging ? 'this page' : 'these rows';

  return (
    <div>
      <div className="row spread" style={{ marginBottom: '0.5rem' }}>
        <div className="row">
          <input
            type="search"
            aria-label="Filter rows"
            placeholder="Filter"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <small className="muted">
            Sorting and filter apply to {scope} only
            {filter.trim() === '' ? '' : ` · ${shown.length} of ${rows.length} rows match`}
          </small>
        </div>
        {actions ? <div className="row">{actions}</div> : null}
      </div>
      <div className="table-wrap">
        <table>
          {caption ? <caption className="visually-hidden">{caption}</caption> : null}
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {select ? (
                  <th>
                    <span className="visually-hidden">Selected</span>
                  </th>
                ) : null}
                {group.headers.map((header) => {
                  const sorted = header.column.getIsSorted();
                  const numeric = kinds[header.id] === 'number';
                  return (
                    <th
                      key={header.id}
                      className={numeric ? 'num' : undefined}
                      aria-sort={
                        sorted === 'asc' ? 'ascending' : sorted === 'desc' ? 'descending' : 'none'
                      }
                    >
                      <button type="button" onClick={header.column.getToggleSortingHandler()}>
                        {flexRender(header.column.columnDef.header, header.getContext())}
                        {sorted === 'asc' ? ' ▲' : sorted === 'desc' ? ' ▼' : ''}
                      </button>
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {shown.map((row) => (
              <tr
                key={row.id}
                className={onRowClick ? 'clickable' : undefined}
                onClick={onRowClick ? () => onRowClick(row.original) : undefined}
              >
                {select ? <SelectCell select={select} row={row.original} /> : null}
                {row.getVisibleCells().map((cell) => {
                  const value = cell.getValue<Cell>();
                  return (
                    <td
                      key={cell.id}
                      className={kinds[cell.column.id] === 'number' ? 'num' : undefined}
                      title={rawCell(value)}
                    >
                      {showCell(value)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {paging ? <Pager {...paging} /> : null}
    </div>
  );
}

function SelectCell({ select, row }: { select: RowSelect; row: TableRecord }) {
  const key = rawCell(row[select.keyColumn] ?? null);
  return (
    <td>
      <input
        type="checkbox"
        aria-label={`Select ${key}`}
        checked={select.selected.has(key)}
        disabled={!(select.enabled?.(row) ?? true)}
        onClick={(e) => e.stopPropagation()}
        onChange={() => select.onToggle(key)}
      />
    </td>
  );
}

function Pager({ offset, limit, total, onOffset, onLimit }: Paging) {
  const last = Math.min(offset + limit, total);
  return (
    <div className="row spread" style={{ marginTop: '0.5rem' }}>
      <span className="muted">
        {total === 0 ? 'No rows' : `Rows ${offset + 1}–${last} of ${total}`}
      </span>
      <div className="row">
        <label className="row" style={{ gap: '0.35rem' }}>
          Page size
          <select value={limit} onChange={(e) => onLimit(Number(e.target.value))}>
            {PAGE_SIZES.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          disabled={offset === 0}
          onClick={() => onOffset(Math.max(0, offset - limit))}
        >
          Previous
        </button>
        <button type="button" disabled={last >= total} onClick={() => onOffset(offset + limit)}>
          Next
        </button>
      </div>
    </div>
  );
}
