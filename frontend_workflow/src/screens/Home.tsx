import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router';
import { api } from '../api/client';
import { ErrorBox, when } from '../ui/parts';

export const ADAPTER = 'workflow_runs';

const STATUS: Record<string, string> = {
  QUEUED: 'Waiting to start',
  RUNNING: 'Analysing…',
  SUCCEEDED: 'Results ready',
  FAILED: 'Analysis failed',
  CANCELLED: 'Cancelled',
};

export function Home() {
  const q = useQuery({ queryKey: ['datasets'], queryFn: api.datasets });
  const workflows = (q.data ?? []).filter((d) => d.adapter.name === ADAPTER);
  const others = (q.data ?? []).length - workflows.length;
  return (
    <>
      <section style={{ marginBottom: 26 }}>
        <h1>Why do runs fail?</h1>
        <p className="muted" style={{ maxWidth: 680 }}>
          Load the recorded runs of a workflow and this tool tests which case inputs, paths and
          step values are reliably linked to failure, checked on cases it has not seen, with a
          correction for testing many things at once.
        </p>
      </section>
      <ErrorBox error={q.error} />
      <div className="panel">
        <div style={{ display: 'flex', alignItems: 'center', marginBottom: 6 }}>
          <h2 style={{ margin: 0 }}>Workflows</h2>
          <span className="spacer" style={{ flex: 1 }} />
          <Link to="/add" className="btn primary">
            Add workflow data
          </Link>
        </div>
        {q.isLoading ? <p className="muted">Loading…</p> : null}
        {q.isSuccess && workflows.length === 0 ? (
          <div className="note">
            No workflow data yet. <Link to="/add">Add the runs of a workflow</Link> to start.
          </div>
        ) : null}
        <ul className="list">
          {workflows.map((d) => (
            <li key={d.id}>
              <div style={{ flex: 1 }}>
                <Link to={`/workflows/${d.id}`} style={{ fontWeight: 600 }}>
                  {d.dataset_id}
                </Link>
                <div className="muted small">
                  {d.n_units.toLocaleString()} runs to test · {d.n_groups.toLocaleString()} cases
                  · {d.hypotheses.length} case and version markers · added {when(d.created_at)}
                </div>
              </div>
              {d.latest_run ? (
                <Link to={`/analyses/${d.latest_run.id}`} className="chip neutral">
                  {STATUS[d.latest_run.status] ?? d.latest_run.status}
                </Link>
              ) : (
                <span className="muted small">not analysed yet</span>
              )}
            </li>
          ))}
        </ul>
        {others > 0 ? (
          <p className="muted small" style={{ marginTop: 10 }}>
            {others} dataset{others === 1 ? '' : 's'} of other kinds (not workflow runs) are
            hidden here.
          </p>
        ) : null}
      </div>
    </>
  );
}
