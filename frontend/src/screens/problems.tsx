// Problems as the builder shows them (builder spec 7.6-7.8, 8): each with what to do about it
// and, when the server knows where it lies, a link to that line; and the stages of a validation
// or discovery job with the problems where it stopped. Shared with the dataset page's discovery
// panel, so it lives outside the lazily loaded builder screens (SB-05).
import type { Problem, SourceLocation } from '../api/service';
import type { StageRow } from '../domain/jobProgress';
import { problemHint } from '../domain/validation';
import { StageChip } from '../ui/chips';
import { Spinner } from '../ui/feedback';
import { ProblemPanel } from '../ui/ProblemPanel';

/** Opens the file of a location at its line. */
export type OnLocation = (location: SourceLocation) => void;

export function ProblemList({
  problems,
  onLocation,
}: {
  problems: readonly Problem[];
  onLocation: OnLocation;
}) {
  return (
    <>
      {problems.map((p, i) => (
        <ProblemPanel key={i} error={p} hint={problemHint(p.code)} onLocation={onLocation} />
      ))}
    </>
  );
}

/** A job's stages; the problems under the first failed one (else after the list). */
export function StageList({
  rows,
  problems,
  onLocation,
}: {
  rows: readonly StageRow[];
  problems: readonly Problem[];
  onLocation: OnLocation;
}) {
  const failedAt = rows.findIndex((r) => r.status === 'FAILED');
  const list = <ProblemList problems={problems} onLocation={onLocation} />;
  return (
    <>
      <h3>Stages</h3>
      <ol className="stage-list">
        {rows.map((row, i) => (
          <li key={row.stage} aria-label={`Stage ${row.stage}`}>
            <div className="row">
              <span className="mono">{row.stage}</span>
              <StageChip status={row.status} />
              {row.status === 'RUNNING' ? <Spinner label={`${row.stage} running`} /> : null}
              {row.durationMs === null ? null : (
                <small className="muted">{row.durationMs} ms</small>
              )}
            </div>
            {i === failedAt ? list : null}
          </li>
        ))}
      </ol>
      {failedAt < 0 ? list : null}
    </>
  );
}
