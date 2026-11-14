// The Validation panel (builder spec 7.7): the live stages and checks of a running job, then
// the draft's latest report. A problem shows under the stage it stopped in.
import type { DraftInfo, Problem, ValidationReport, Warning } from '../../api/service';
import { isStale } from '../../domain/drafts';
import {
  isJobTerminal,
  stagesOfReport,
  type JobProgress,
  type StageRow,
} from '../../domain/jobProgress';
import { checkRecords, featureRecords, summaryFacts, warningText } from '../../domain/validation';
import { useValidation } from '../../state/builder-hooks';
import { CheckChip, StageChip, StaleChip } from '../../ui/chips';
import { DataTable } from '../../ui/DataTable';
import { Facts } from '../../ui/Facts';
import { Skeleton, Spinner } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { fmtTime } from '../common';
import { QcBlock } from '../QcBlock';
import { ProblemList, type OnLocation } from './problems';

export const NOT_VALIDATED = 'Not validated yet.';
export const STALE_TEXT = 'The draft changed since this validation.';

const CHECK_COLUMNS = ['check', 'passed', 'detail'] as const;
const FEATURE_COLUMNS = ['name', 'role', 'kind', 'n_columns'] as const;

export interface ValidationPanelProps {
  draft: DraftInfo;
  /** The job followed on this screen, if any. */
  progress: JobProgress | null;
  onLocation: OnLocation;
}

export function ValidationPanel({ draft, progress, onLocation }: ValidationPanelProps) {
  const validation = useValidation(draft.id);
  // Until the report of a job that just ended arrives, its progress stays.
  if (progress !== null && (!isJobTerminal(progress.status) || validation.isFetching)) {
    return <Live progress={progress} onLocation={onLocation} />;
  }
  if (validation.isPending) return <Skeleton height="1.5rem" lines={4} />;
  if (validation.isError) return <ProblemPanel error={validation.error} />;
  const report = validation.data;
  if (report === null) return <p className="muted">{NOT_VALIDATED}</p>;
  // A crashed job's report lists no stages: its progress tells where it stopped.
  const stages = progress?.error ? progress.stages : stagesOfReport(report);
  return <Report draft={draft} report={report} stages={stages} onLocation={onLocation} />;
}

function Live({ progress, onLocation }: { progress: JobProgress; onLocation: OnLocation }) {
  return (
    <>
      <StageList
        rows={progress.stages}
        problems={progress.error ? [progress.error] : []}
        onLocation={onLocation}
      />
      <h3>Checks</h3>
      {progress.checks.length === 0 ? (
        <p className="muted">No check has finished yet.</p>
      ) : (
        <ul className="plain">
          {progress.checks.map((c) => (
            <li key={c.check} className="row">
              <code>{c.check}</code> <CheckChip passed={c.passed} />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function Report({
  draft,
  report,
  stages,
  onLocation,
}: {
  draft: DraftInfo;
  report: ValidationReport;
  stages: StageRow[];
  onLocation: OnLocation;
}) {
  const finished = draft.last_validation?.finished_at;
  return (
    <>
      <p className="row">
        <strong>{report.ok ? 'Passed' : 'Failed'}</strong>
        {finished ? <span className="muted">{fmtTime(finished)}</span> : null}
        {isStale(report, draft) ? (
          <>
            <StaleChip title={STALE_TEXT} />
            <span>{STALE_TEXT}</span>
          </>
        ) : null}
      </p>
      <StageList rows={stages} problems={report.problems} onLocation={onLocation} />
      <Warnings warnings={report.warnings} />
      {report.conformance.length > 0 ? (
        <DataTable
          columns={CHECK_COLUMNS}
          rows={checkRecords(report)}
          caption="Conformance checks"
        />
      ) : null}
      {report.dataset ? (
        <>
          <h3>Fixture dataset</h3>
          <Facts facts={summaryFacts(report.dataset)} />
          <DataTable
            columns={FEATURE_COLUMNS}
            rows={featureRecords(report.dataset)}
            caption="Features"
          />
          <h3>Catalog</h3>
          <ul className="plain">
            {report.dataset.catalog.map((h) => (
              <li key={h.name}>
                <strong>{h.name}</strong>: {h.components.join(', ')}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {report.qc ? <QcBlock qc={report.qc} /> : null}
    </>
  );
}

/** The four stages; the problems under the first failed one (else after the list). */
function StageList({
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

/** Warnings of a report or a preview: the code, what it means, the feature. */
export function Warnings({ warnings }: { warnings: readonly Warning[] }) {
  if (warnings.length === 0) return null;
  return (
    <>
      <h3>Warnings</h3>
      <ul className="plain">
        {warnings.map((w, i) => (
          <li key={i} title={w.message}>
            <code>{w.code}</code> {warningText(w.code)}
            {w.feature ? <span className="muted"> ({w.feature})</span> : null}
          </li>
        ))}
      </ul>
    </>
  );
}
