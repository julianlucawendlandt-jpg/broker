// The plots tab (spec 7.7): the charts of one hypothesis, and the run's resolution curve.
import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router';

import type { Run, RunStatus } from '../../api/service';
import { ofHypothesis } from '../../domain/charts/common';
import { nullComparison } from '../../domain/charts/nullComparison';
import { powerCurve } from '../../domain/charts/powerCurve';
import { resolutionCurve } from '../../domain/charts/resolutionCurve';
import { transferForest } from '../../domain/charts/transferForest';
import type { TableRecord } from '../../domain/tables';
import { useVerdicts } from '../../state/hooks';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { TableChart } from './TableChart';

/** The run's power target, when its settings carry a number for it. */
function powerTarget(run: Run): number | undefined {
  const value = run.settings.power_target;
  return typeof value === 'number' ? value : undefined;
}

export function PlotsTab({ run, status }: { run: Run; status: RunStatus }) {
  const [params, setParams] = useSearchParams();
  const verdicts = useVerdicts(run.id, status);
  const hypotheses = useMemo(
    () => [...new Set((verdicts.data ?? []).map((v) => v.hypothesis))].sort(),
    [verdicts.data],
  );
  if (verdicts.isError) return <ProblemPanel error={verdicts.error} />;
  if (verdicts.data === undefined) return <Skeleton height="12rem" />;
  const requested = params.get('h');
  const h = requested !== null && hypotheses.includes(requested) ? requested : hypotheses[0];
  return (
    <>
      {h === undefined ? (
        <p className="muted">This run has no hypotheses to plot.</p>
      ) : (
        <>
          <label className="row" style={{ gap: '0.4rem', marginBottom: '0.75rem' }}>
            Hypothesis
            <select
              value={h}
              onChange={(e) =>
                setParams((p) => {
                  p.set('h', e.target.value);
                  return p;
                })
              }
            >
              {hypotheses.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <HypothesisPlots
            runId={run.id}
            status={status}
            hypothesis={h}
            target={powerTarget(run)}
          />
        </>
      )}
      <TableChart runId={run.id} status={status} source="resolution" build={resolutionCurve} />
    </>
  );
}

function HypothesisPlots({
  runId,
  status,
  hypothesis,
  target,
}: {
  runId: string;
  status: RunStatus;
  hypothesis: string;
  target: number | undefined;
}) {
  const select = useCallback(
    (rows: readonly TableRecord[]) => ofHypothesis(rows, hypothesis),
    [hypothesis],
  );
  const forest = useCallback(
    (rows: readonly TableRecord[]) => transferForest(rows, hypothesis),
    [hypothesis],
  );
  const nulls = useCallback(
    (rows: readonly TableRecord[]) => nullComparison(rows, hypothesis),
    [hypothesis],
  );
  const power = useCallback(
    (rows: readonly TableRecord[]) => powerCurve(rows, hypothesis, target),
    [hypothesis, target],
  );
  return (
    <>
      <TableChart runId={runId} status={status} source="transfer" select={select} build={forest} />
      <TableChart runId={runId} status={status} source="nulls" select={select} build={nulls} />
      <TableChart runId={runId} status={status} source="power" select={select} build={power} />
    </>
  );
}
