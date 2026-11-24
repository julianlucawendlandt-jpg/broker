// The verdicts tab (spec 7.7): a summary strip, then one card per hypothesis.
import { useCallback, useMemo, useState } from 'react';
import { Link } from 'react-router';

import type { Run, RunStatus, Verdict } from '../../api/service';
import { ofHypothesis } from '../../domain/charts/common';
import { nullComparison } from '../../domain/charts/nullComparison';
import { transferForest } from '../../domain/charts/transferForest';
import type { TableRecord } from '../../domain/tables';
import {
  countByLabel,
  evidenceRows,
  LABEL_ORDER,
  modifierText,
  reasonText,
  sortVerdicts,
  verdictText,
  verdictTone,
} from '../../domain/verdicts';
import { useVerdicts } from '../../state/hooks';
import { InfoChip, LabelChip } from '../../ui/chips';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { tablesLink } from './data';
import { TableChart } from './TableChart';

export function VerdictsTab({ run, status }: { run: Run; status: RunStatus }) {
  const verdicts = useVerdicts(run.id, status);
  const sorted = useMemo(() => sortVerdicts(verdicts.data ?? []), [verdicts.data]);
  if (verdicts.isError) return <ProblemPanel error={verdicts.error} />;
  if (verdicts.data === undefined) return <Skeleton height="6rem" lines={2} />;
  const counts = countByLabel(verdicts.data);
  const severalSpecs = run.spec_ids.length > 1;
  return (
    <>
      <div className="summary-strip" aria-label="Verdicts by label">
        {LABEL_ORDER.map((label) => (
          <span key={label} className="row" style={{ gap: '0.35rem' }}>
            <LabelChip label={label} /> {counts[label]}
          </span>
        ))}
      </div>
      <div className="cards">
        {sorted.map((v) => (
          <VerdictCard
            key={`${v.spec_id}/${v.hypothesis}`}
            verdict={v}
            runId={run.id}
            status={status}
            showSpec={severalSpecs}
          />
        ))}
      </div>
    </>
  );
}

function VerdictCard({
  verdict: v,
  runId,
  status,
  showSpec,
}: {
  verdict: Verdict;
  runId: string;
  status: RunStatus;
  showSpec: boolean;
}) {
  const [open, setOpen] = useState(false);
  const rows = evidenceRows(v);
  const select = useCallback(
    (all: readonly TableRecord[]) => ofHypothesis(all, v.hypothesis),
    [v.hypothesis],
  );
  const forest = useCallback(
    (r: readonly TableRecord[]) => transferForest(r, v.hypothesis),
    [v.hypothesis],
  );
  const nulls = useCallback(
    (r: readonly TableRecord[]) => nullComparison(r, v.hypothesis),
    [v.hypothesis],
  );
  return (
    <article className={`card tone-${verdictTone(v)}`} aria-label={`Verdict for ${v.hypothesis}`}>
      <div className="row spread">
        <h3 style={{ margin: 0 }}>{v.hypothesis}</h3>
        <LabelChip label={v.label} tone={verdictTone(v)} />
      </div>
      {showSpec ? (
        <small className="muted">
          spec <code>{v.spec_id}</code>
        </small>
      ) : null}
      <p>{verdictText(v)}</p>
      {v.reason ? <p className="note">Reason: {reasonText(v.reason)}</p> : null}
      {v.modifiers.length > 0 ? (
        <div className="row" style={{ gap: '0.4rem', marginBottom: '0.5rem' }}>
          {v.modifiers.map((m) => (
            <InfoChip key={m} text={m} title={modifierText(m)} />
          ))}
        </div>
      ) : null}
      {rows.length > 0 ? (
        <dl className="facts">
          {rows.map((r) => (
            <div key={r.label} style={{ display: 'contents' }}>
              <dt>{r.label}</dt>
              <dd>{r.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <div className="row" style={{ marginTop: '0.5rem' }}>
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? 'Hide charts' : 'Show charts'}
        </button>
        <Link to={tablesLink('transfer', v.hypothesis)}>Transfer rows</Link>
        <Link to={tablesLink('nulls', v.hypothesis)}>Null rows</Link>
      </div>
      {open ? (
        <div style={{ marginTop: '0.75rem' }}>
          <TableChart
            runId={runId}
            status={status}
            source="transfer"
            select={select}
            build={forest}
          />
          <TableChart runId={runId} status={status} source="nulls" select={select} build={nulls} />
        </div>
      ) : null}
    </article>
  );
}
