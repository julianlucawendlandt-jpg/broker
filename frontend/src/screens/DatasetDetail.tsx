// /datasets/:id (spec 7.4): overview, QC, hypotheses and the runs of one dataset.
import { useMemo } from 'react';
import { Link, useParams } from 'react-router';

import type { Dataset, ReadsInfo } from '../api/service';
import { readAccounting } from '../domain/charts/readAccounting';
import { dropsByReason, keptShare, readBuckets } from '../domain/qc';
import { fmtNum, toNumber } from '../domain/real';
import type { TableRecord } from '../domain/tables';
import { useDataset, useRuns } from '../state/hooks';
import { Chart } from '../ui/Chart';
import { StatusChip } from '../ui/chips';
import { DataTable } from '../ui/DataTable';
import { Skeleton, Spinner } from '../ui/feedback';
import { HashText } from '../ui/HashText';
import { ProblemPanel } from '../ui/ProblemPanel';
import { fmtTime, LoadFailure } from './common';

const READ_COLUMNS = [
  'replicate',
  'channel',
  'total',
  'assigned',
  'assigned_share',
  'out_of_window',
  'unknown_unit',
  'dropped_unit',
  'median_reads',
  'mean_reads',
] as const;

function readRecord(r: ReadsInfo): TableRecord {
  const assigned = readBuckets(r).find((b) => b.bucket === 'assigned');
  return {
    replicate: r.replicate,
    channel: r.channel,
    total: r.total,
    assigned: r.assigned,
    assigned_share: assigned?.share ?? null,
    out_of_window: r.out_of_window,
    unknown_unit: r.unknown_unit,
    dropped_unit: r.dropped_unit,
    median_reads: toNumber(r.median_reads),
    mean_reads: toNumber(r.mean_reads),
  };
}

export function DatasetDetail() {
  const id = useParams().id ?? '';
  const dataset = useDataset(id);
  if (dataset.isPending) return <Skeleton height="6rem" lines={3} />;
  if (dataset.isError) return <LoadFailure error={dataset.error} />;
  const ds = dataset.data;
  return (
    <>
      <div className="row spread">
        <h1>
          {ds.dataset_id} {dataset.isFetching ? <Spinner /> : null}
        </h1>
        <Link className="button primary" to={`/datasets/${encodeURIComponent(ds.id)}/run`}>
          New run
        </Link>
      </div>
      <Overview ds={ds} />
      <Qc ds={ds} />
      <Hypotheses ds={ds} />
      <Runs datasetId={ds.id} />
    </>
  );
}

function Overview({ ds }: { ds: Dataset }) {
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>Overview</h2>
      <dl className="facts">
        <dt>Id</dt>
        <dd>
          <code>{ds.id}</code>
        </dd>
        <dt>Adapter</dt>
        <dd>
          {ds.adapter.name} {ds.adapter.version}
        </dd>
        <dt>Source</dt>
        <dd>{ds.source}</dd>
        <dt>Manifest</dt>
        <dd>
          <code>{ds.manifest_path}</code>
        </dd>
        <dt>Fingerprint</dt>
        <dd>
          <HashText value={ds.fingerprint} />
        </dd>
        <dt>Dataset hash</dt>
        <dd>
          <HashText value={ds.dataset_hash} />
        </dd>
        <dt>Units</dt>
        <dd>{ds.n_units}</dd>
        <dt>Groups</dt>
        <dd>{ds.n_groups}</dd>
        <dt>Channels</dt>
        <dd>{ds.channels.join(', ')}</dd>
        <dt>Replicates</dt>
        <dd>
          {ds.replicates
            .map((r) => (r.parent ? `${r.id} (${r.kind} of ${r.parent})` : `${r.id} (${r.kind})`))
            .join(', ')}
        </dd>
        <dt>Registered</dt>
        <dd>{fmtTime(ds.created_at)}</dd>
      </dl>
    </section>
  );
}

const SHOWN_IDS = 20; // unit ids listed per drop reason

function Qc({ ds }: { ds: Dataset }) {
  const { qc } = ds;
  const share = keptShare(qc);
  const drops = useMemo(() => dropsByReason(qc), [qc]);
  const chart = useMemo(() => readAccounting(qc.reads), [qc.reads]);
  const reads = useMemo(() => qc.reads.map(readRecord), [qc.reads]);
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>Quality control</h2>
      <p>
        Units kept: <strong>{qc.units_kept}</strong> of {qc.units_annotated}
        {share === null ? '' : ` (${fmtNum(share * 100)} %)`}
      </p>
      <h3>Dropped units</h3>
      {drops.length === 0 ? (
        <p className="muted">No unit was dropped.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Reason</th>
                <th className="num">Units</th>
                <th>Unit ids</th>
              </tr>
            </thead>
            <tbody>
              {drops.map((d) => (
                <tr key={d.reason}>
                  <td>{d.reason}</td>
                  <td className="num">{d.count}</td>
                  <td>
                    {d.units.slice(0, SHOWN_IDS).join(', ')}
                    {d.count > SHOWN_IDS ? `, … and ${d.count - SHOWN_IDS} more` : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3>Reads</h3>
      <Chart spec={chart.spec} note={chart.note} />
      <DataTable columns={READ_COLUMNS} rows={reads} caption="Reads per replicate and channel" />
    </section>
  );
}

function Hypotheses({ ds }: { ds: Dataset }) {
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>Hypotheses</h2>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Components</th>
              <th>Stratum</th>
              <th>Description</th>
            </tr>
          </thead>
          <tbody>
            {ds.hypotheses.map((h) => (
              <tr key={h.name}>
                <td>{h.name}</td>
                <td>{h.components.join(', ')}</td>
                <td>{h.stratum ?? '—'}</td>
                <td style={{ whiteSpace: 'normal' }}>{h.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Runs({ datasetId }: { datasetId: string }) {
  const runs = useRuns({ dataset: datasetId });
  const newestFirst = useMemo(
    () => [...(runs.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [runs.data],
  );
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>Runs {runs.isFetching && runs.data ? <Spinner /> : null}</h2>
      {runs.isPending ? (
        <Skeleton height="1.5rem" lines={2} />
      ) : runs.isError ? (
        <ProblemPanel error={runs.error} />
      ) : newestFirst.length === 0 ? (
        <p className="muted">No runs yet.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>Status</th>
                <th>Created</th>
                <th>Finished</th>
              </tr>
            </thead>
            <tbody>
              {newestFirst.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link to={`/runs/${encodeURIComponent(r.id)}`}>{r.id}</Link>
                  </td>
                  <td>
                    <StatusChip status={r.status} />
                  </td>
                  <td>{fmtTime(r.created_at)}</td>
                  <td>{fmtTime(r.finished_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
