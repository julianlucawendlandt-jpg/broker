// The tables tab (spec 7.7): one of the 12 tables, paged by the server.
import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router';

import type { RunStatus, TableInfo, TableName, TablePage } from '../../api/service';
import { skippedReasons, toRecords } from '../../domain/tables';
import { reasonText } from '../../domain/verdicts';
import { useTablePage, useTables, useTableTsvUrl } from '../../state/hooks';
import { copyText } from '../../ui/clipboard';
import { DataTable, PAGE_SIZES } from '../../ui/DataTable';
import { Skeleton, Spinner } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { useRecords } from './data';

export const DEFAULT_TABLE: TableName = 'verdicts';

/** The listed table `name` names; the server lists exactly the TableName values. */
function listed(tables: readonly TableInfo[], name: string | null): TableName | undefined {
  return tables.find((t) => t.name === name)?.name as TableName | undefined;
}

/** The page as the server sent it, tab-separated (raw cells, no formatting). */
function pageAsTsv(page: TablePage): string {
  return [page.columns, ...page.rows].map((row) => row.join('\t')).join('\n');
}

export function TablesTab({ runId, status }: { runId: string; status: RunStatus }) {
  const [params, setParams] = useSearchParams();
  const tables = useTables(runId, status);
  const filter = params.get('filter') ?? '';

  function select(next: TableName) {
    setParams((p) => {
      p.set('table', next);
      p.delete('filter');
      return p;
    });
  }

  if (tables.isError) return <ProblemPanel error={tables.error} />;
  if (tables.data === undefined) return <Skeleton height="1.6rem" lines={8} />;
  const name = listed(tables.data, params.get('table')) ?? DEFAULT_TABLE;
  return (
    <>
      <div className="row" style={{ marginBottom: '0.75rem' }}>
        <label className="row" style={{ gap: '0.4rem' }}>
          Table
          <select
            value={name}
            onChange={(e) => select(listed(tables.data, e.target.value) ?? DEFAULT_TABLE)}
          >
            {tables.data.map((t) => (
              <option key={t.name} value={t.name}>
                {`${t.name} (${t.n_rows})`}
              </option>
            ))}
          </select>
        </label>
      </div>
      <TableView
        key={`${name}/${filter}`}
        runId={runId}
        status={status}
        name={name}
        filter={filter}
      />
    </>
  );
}

function TableView({
  runId,
  status,
  name,
  filter,
}: {
  runId: string;
  status: RunStatus;
  name: TableName;
  filter: string;
}) {
  const [offset, setOffset] = useState(0);
  const [limit, setLimit] = useState<number>(PAGE_SIZES[0]);
  const page = useTablePage(runId, status, name, offset, limit);
  const tsvUrl = useTableTsvUrl(runId, name);
  const [copied, setCopied] = useState<boolean | null>(null);
  const rows = useMemo(() => (page.data ? toRecords(page.data) : []), [page.data]);

  if (page.isError) return <ProblemPanel error={page.error} />;
  if (page.data === undefined) return <Skeleton height="1.6rem" lines={8} />;
  const data = page.data;
  const actions = (
    <>
      {page.isFetching ? <Spinner label="Loading page" /> : null}
      {copied === null ? null : (
        <small className="muted">{copied ? 'Copied' : 'Copy failed'}</small>
      )}
      <button type="button" onClick={() => void copyText(pageAsTsv(data)).then(setCopied)}>
        Copy page as TSV
      </button>
      <a className="button" href={tsvUrl} download={`${name}.tsv`}>
        Download TSV
      </a>
    </>
  );
  if (data.total === 0) {
    return (
      <div className="section">
        <div className="row spread">
          <p style={{ margin: 0 }}>This table has no rows for this run.</p>
          <div className="row">{actions}</div>
        </div>
        <EmptyReason runId={runId} status={status} name={name} />
      </div>
    );
  }
  return (
    <DataTable
      columns={data.columns}
      rows={rows}
      initialFilter={filter}
      caption={`Table ${name}`}
      actions={actions}
      paging={{
        offset: data.offset,
        limit,
        total: data.total,
        onOffset: setOffset,
        onLimit: (n) => {
          setLimit(n);
          setOffset(0);
        },
      }}
    />
  );
}

function EmptyReason({
  runId,
  status,
  name,
}: {
  runId: string;
  status: RunStatus;
  name: TableName;
}) {
  const { records } = useRecords(runId, status, 'tasks');
  const reasons = records.data === undefined ? null : skippedReasons(name, records.data);
  if (reasons === null) return null;
  return (
    <p className="note">
      Every task feeding it was skipped: {reasons.map((r) => reasonText(r)).join(' ')}
    </p>
  );
}
