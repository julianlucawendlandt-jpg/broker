// A run while QUEUED or RUNNING, and how it ended when it did not succeed (spec 7.6).
import { useEffect, useRef } from 'react';
import { Link } from 'react-router';

import type { Run } from '../../api/service';
import { fraction, skippedSummary, type RunProgress } from '../../domain/progress';
import { reasonText } from '../../domain/verdicts';
import { StatusChip } from '../../ui/chips';
import { ProgressBar } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';

export const WAITING = 'Waiting for another run to finish';

export function progressLabel(p: RunProgress): string {
  return `${p.tasksDone} / ${p.tasksTotal} tasks · ${p.specsDone} / ${p.specsTotal} specs`;
}

export function ProgressView({ run, progress }: { run: Run; progress: RunProgress }) {
  const skipped = skippedSummary(progress);
  return (
    <>
      {progress.status === 'QUEUED' ? <p className="note">{WAITING}</p> : null}
      {progress.status === 'CANCELLED' ? (
        <div className="banner row spread">
          <span>Cancelled</span>
          <Link to={`/datasets/${encodeURIComponent(run.dataset)}/run`}>Run again</Link>
        </div>
      ) : null}
      {progress.status === 'FAILED' && progress.error ? (
        <ProblemPanel error={progress.error} />
      ) : null}
      <section className="section">
        <ProgressBar value={fraction(progress)} label="Run progress" />
        <p className="note">{progressLabel(progress)}</p>
        {skipped.length > 0 ? (
          <p className="note">
            Skipped:{' '}
            {skipped
              .map((s) => `${s.count} × ${s.reason ? reasonText(s.reason) : 'no reason'}`)
              .join(' ')}
          </p>
        ) : null}
        <TaskList progress={progress} />
      </section>
    </>
  );
}

/** One row per finished task, newest at the bottom; follows new rows unless scrolled up. */
function TaskList({ progress }: { progress: RunProgress }) {
  const box = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const count = progress.tasks.length;

  useEffect(() => {
    const el = box.current;
    if (el !== null && follow.current) el.scrollTop = el.scrollHeight;
  }, [count]);

  if (count === 0) return <p className="muted">No task has finished yet.</p>;
  return (
    <div
      ref={box}
      className="task-list table-wrap"
      onScroll={(e) => {
        const el = e.currentTarget;
        follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 8;
      }}
    >
      <table>
        <caption className="visually-hidden">Finished tasks</caption>
        <thead>
          <tr>
            <th>Task</th>
            <th>Hypothesis</th>
            <th>Status</th>
            <th>Reason</th>
          </tr>
        </thead>
        <tbody>
          {progress.tasks.map((t, i) => (
            <tr key={i}>
              <td>{t.task}</td>
              <td>{t.hypothesis ?? '—'}</td>
              <td>
                <StatusChip status={t.status} />
              </td>
              <td style={{ whiteSpace: 'normal' }}>{t.reason ? reasonText(t.reason) : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
