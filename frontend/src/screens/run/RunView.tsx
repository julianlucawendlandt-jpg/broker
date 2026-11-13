// /runs/:id (spec 7.6, 7.7): live progress while the run is active, its results once it
// SUCCEEDED, on the same route without a reload.
import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';

import type { ApiError, Run } from '../../api/service';
import { isTerminal, type RunProgress } from '../../domain/progress';
import { useCancelRun, useRun, useRunProgress } from '../../state/hooks';
import { StatusChip } from '../../ui/chips';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { Tabs } from '../../ui/Tabs';
import { useToast } from '../../ui/Toast';
import { fmtTime, LoadFailure } from '../common';
import { isResultTab, RESULT_TABS, type ResultTab } from './data';
import { PlotsTab } from './PlotsTab';
import { ProgressView } from './ProgressView';
import { RecordTab } from './RecordTab';
import { TablesTab } from './TablesTab';
import { VerdictsTab } from './VerdictsTab';

export function RunView() {
  const id = useParams().id ?? '';
  const run = useRun(id);
  const progress = useRunProgress(id);
  if (run.isError) return <LoadFailure error={run.error} />;
  if (run.data === undefined || progress === undefined) return <Skeleton height="4rem" lines={3} />;
  return (
    <>
      <Header run={run.data} progress={progress} />
      {progress.status === 'SUCCEEDED' ? (
        <Results run={run.data} />
      ) : (
        <ProgressView run={run.data} progress={progress} />
      )}
    </>
  );
}

function Header({ run, progress }: { run: Run; progress: RunProgress }) {
  const cancel = useCancelRun();
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  const [failure, setFailure] = useState<ApiError | null>(null);

  function confirmCancel() {
    setConfirming(false);
    setFailure(null);
    cancel.mutate(run.id, {
      onError: (error) =>
        error.code === 'CONFLICT' ? toast(error.detail ?? error.title) : setFailure(error),
    });
  }

  return (
    <section className="section">
      <div className="row spread">
        <h1 style={{ margin: 0 }}>
          Run <code>{run.id}</code>
        </h1>
        <div className="row">
          <StatusChip status={progress.status} />
          {isTerminal(progress.status) ? null : (
            <button
              type="button"
              className="danger"
              disabled={cancel.isPending}
              onClick={() => setConfirming(true)}
            >
              Cancel
            </button>
          )}
        </div>
      </div>
      <p className="visually-hidden" aria-live="polite">
        Run status: {progress.status}
      </p>
      <dl className="facts" style={{ marginTop: '0.75rem' }}>
        <dt>Dataset</dt>
        <dd>
          <Link to={`/datasets/${encodeURIComponent(run.dataset)}`}>{run.dataset}</Link>
        </dd>
        <dt>Created</dt>
        <dd>{fmtTime(run.created_at)}</dd>
        <dt>Started</dt>
        <dd>{fmtTime(run.started_at)}</dd>
        {run.finished_at ? (
          <>
            <dt>Finished</dt>
            <dd>{fmtTime(run.finished_at)}</dd>
          </>
        ) : null}
      </dl>
      {failure ? <ProblemPanel error={failure} /> : null}
      {confirming ? (
        <ConfirmDialog
          title="Cancel run"
          body={
            <p>
              Cancel run <code>{run.id}</code>? A cancelled run has no results.
            </p>
          }
          confirmLabel="Cancel run"
          danger
          onConfirm={confirmCancel}
          onCancel={() => setConfirming(false)}
        />
      ) : null}
    </section>
  );
}

function Results({ run }: { run: Run }) {
  const [params, setParams] = useSearchParams();
  const requested = params.get('tab');
  const tab: ResultTab = isResultTab(requested) ? requested : 'verdicts';
  const status = 'SUCCEEDED';
  return (
    <>
      <Tabs
        label="Results"
        tabs={RESULT_TABS}
        selected={tab}
        onSelect={(next) => setParams({ tab: next })}
      />
      <div role="tabpanel" aria-label={RESULT_TABS.find((t) => t.id === tab)?.title}>
        {tab === 'verdicts' ? <VerdictsTab run={run} status={status} /> : null}
        {tab === 'tables' ? <TablesTab runId={run.id} status={status} /> : null}
        {tab === 'plots' ? <PlotsTab run={run} status={status} /> : null}
        {tab === 'record' ? <RecordTab runId={run.id} status={status} /> : null}
      </div>
    </>
  );
}
