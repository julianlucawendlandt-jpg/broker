// /datasets/:id (spec 7.4): overview, QC, hypotheses, the runs and feature discovery (DS-24)
// of one dataset.
import { useMemo } from 'react';
import { Link, useParams } from 'react-router';

import type { Dataset } from '../api/service';
import { useDataset, useRuns } from '../state/hooks';
import { StatusChip } from '../ui/chips';
import { Skeleton, Spinner } from '../ui/feedback';
import { HashText } from '../ui/HashText';
import { ProblemPanel } from '../ui/ProblemPanel';
import { adapterPath, fmtTime, LoadFailure } from './common';
import { DatasetDiscovery } from './DatasetDiscovery';
import { QcBlock } from './QcBlock';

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
      <QcBlock qc={ds.qc} />
      <Hypotheses ds={ds} />
      <Runs datasetId={ds.id} />
      <DatasetDiscovery dataset={ds} />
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
          <Link to={adapterPath(ds.adapter.name, ds.adapter.version)}>
            {ds.adapter.name} {ds.adapter.version}
          </Link>
        </dd>
        <dt>Data</dt>
        <dd>
          {ds.label ?? ds.snapshot.label ?? '—'} <code>{ds.snapshot.id}</code>{' '}
          <span className="muted">{ds.snapshot.origin}</span>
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
