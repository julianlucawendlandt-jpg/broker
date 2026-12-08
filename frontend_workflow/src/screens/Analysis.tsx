import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { API, api, records, type Run } from '../api/client';
import {
  MODIFIER_TEXT,
  OUTCOME_BLURB,
  OUTCOME_ORDER,
  OUTCOME_TITLE,
  findings,
  fmtNum,
  fmtP,
  likelihoodGain,
  oddsRatio,
  pct,
  plainSummary,
  type Finding,
  type Outcome,
  type RunContext,
} from '../domain/findings';
import { heldBack } from '../domain/discovery';
import { KIND_TITLE, type MarkerKind } from '../domain/markers';
import { useAtLeast } from '../ui/level';
import { ErrorBox, GainBar, MarkerView, OutcomeChip, Term, duration, when } from '../ui/parts';

const TASK: Record<string, string> = {
  T1: 'preparing the data',
  T2: 'splitting cases into held-out groups',
  T3: 'measuring how much cases differ',
  T4: 'measuring prediction on held-out cases',
  T5: 'running the shuffle test',
  T6: 'forecasting',
  T7: 'simulating power',
  T8: 'checking resolution',
  T9: 'checking identifiability',
  T10: 'deciding the outcome',
  T11: 'planning designs',
};

const TERMINAL = new Set(['SUCCEEDED', 'FAILED', 'CANCELLED']);

/** The run's effective spec: run.settings holds only what was set explicitly, the record's
 *  specs every field (adapter defaults included). One spec per run here. */
function contextOf(run: Run, record: Record<string, unknown> | undefined): RunContext {
  const specs = (record?.specs ?? {}) as Record<string, Record<string, unknown>>;
  const s = Object.values(specs)[0] ?? run.settings;
  return {
    alpha: Number(s.alpha ?? 0.05),
    holm: s.multiplicity === 'HOLM',
    deltaStar: Number(s.delta_star ?? 0.5),
    powerTarget: Number(s.power_target ?? 0.8),
  };
}

export function Analysis() {
  const { runId = '' } = useParams();
  const client = useQueryClient();
  const run = useQuery({
    queryKey: ['run', runId],
    queryFn: () => api.run(runId),
    refetchInterval: (q) => (q.state.data && TERMINAL.has(q.state.data.status) ? false : 3000),
  });
  const done = run.data?.status === 'SUCCEEDED';
  const verdicts = useQuery({
    queryKey: ['verdicts', runId],
    queryFn: () => api.verdicts(runId),
    enabled: done,
  });
  const nulls = useQuery({
    queryKey: ['table', runId, 'nulls'],
    queryFn: () => api.table(runId, 'nulls'),
    enabled: done,
  });
  const record = useQuery({
    queryKey: ['record', runId],
    queryFn: () => api.record(runId),
    enabled: done,
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelRun(runId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['run', runId] }),
  });

  if (run.error) return <ErrorBox error={run.error} />;
  if (!run.data) return <p className="muted">Loading…</p>;
  const r = run.data;

  return (
    <>
      <p className="small">
        <Link to="/">Workflows</Link> / <Link to={`/workflows/${r.dataset}`}>workflow</Link> /
      </p>
      <h1>Analysis of {when(r.created_at)}</h1>
      <StepPatternsUsed run={r} />
      {!TERMINAL.has(r.status) ? (
        <Progress run={r} onCancel={() => cancel.mutate()} cancelling={cancel.isPending} />
      ) : null}
      {r.status === 'FAILED' ? (
        <div className="error">
          <strong>The analysis failed.</strong> {r.error?.detail}
        </div>
      ) : null}
      {r.status === 'CANCELLED' ? <div className="note warn">The analysis was cancelled.</div> : null}
      <ErrorBox error={verdicts.error ?? nulls.error ?? record.error} />
      {done && verdicts.data && record.data ? (
        <Results
          run={r}
          ctx={contextOf(r, record.data)}
          all={findings(
            verdicts.data,
            contextOf(r, record.data),
            new Map(
              (nulls.data ? records(nulls.data) : []).map((row) => [
                row.hypothesis ?? '',
                Number(row.n_perm),
              ]),
            ),
          )}
        />
      ) : null}
    </>
  );
}

function Progress({
  run,
  onCancel,
  cancelling,
}: {
  run: Run;
  onCancel: () => void;
  cancelling: boolean;
}) {
  const p = run.progress;
  const share = p.tasks_total ? (p.tasks_done ?? 0) / p.tasks_total : 0;
  const cur = p.current;
  return (
    <div className="panel">
      <h2>{run.status === 'QUEUED' ? 'Waiting to start…' : 'Analysing…'}</h2>
      <div className="progress" aria-label="Progress">
        <span style={{ width: `${(share * 100).toFixed(1)}%` }} />
      </div>
      <p className="small" style={{ marginTop: 8 }}>
        {p.tasks_done} of {p.tasks_total} steps · running for{' '}
        {duration(run.started_at ?? run.created_at)}
        {cur ? (
          <>
            {' '}
            · now {TASK[cur.task] ?? cur.task}
            {cur.hypothesis ? (
              <>
                {' '}
                for <code>{cur.hypothesis}</code>
              </>
            ) : null}
          </>
        ) : null}
      </p>
      <p className="small muted">
        The shuffle test and the power simulation take most of the time. You can leave this page;
        the analysis keeps running.
      </p>
      <button className="btn" onClick={onCancel} disabled={cancelling}>
        Cancel analysis
      </button>
    </div>
  );
}

type Filter = Outcome | 'all';

function Results({ run, ctx, all }: { run: Run; ctx: RunContext; all: Finding[] }) {
  const detailed = useAtLeast('detailed');
  const expert = useAtLeast('expert');
  const [filter, setFilter] = useState<Filter>('all');
  const [kind, setKind] = useState<MarkerKind | 'all'>('all');
  const [text, setText] = useState('');

  const counts = useMemo(() => {
    const c = new Map<Outcome, number>();
    for (const f of all) c.set(f.outcome, (c.get(f.outcome) ?? 0) + 1);
    return c;
  }, [all]);
  const confirmed = (counts.get('confirmed') ?? 0) + (counts.get('confirmed-uncertain') ?? 0);
  const maxGain = Math.max(
    0.005,
    ...all.map((f) => Math.max(f.evidence.gain ?? 0, f.evidence.ciHigh ?? 0)),
  );
  const shown = all
    .filter((f) => filter === 'all' || f.outcome === filter)
    .filter((f) => kind === 'all' || f.marker.kind === kind)
    .filter((f) => !text || f.marker.name.toLowerCase().includes(text.toLowerCase()));
  const kinds = [...new Set(all.map((f) => f.marker.kind))];
  const perms = [...new Set(all.map((f) => f.permutations).filter((n) => n !== null))];
  const atThreshold = all.filter((f) => f.atThreshold).length;

  return (
    <>
      <div className="panel">
        <h2>
          {confirmed} of {all.length} markers are reliably linked to the outcome
        </h2>
        <div className="summarybar" aria-hidden="true">
          {OUTCOME_ORDER.filter((o) => counts.get(o)).map((o) => (
            <span
              key={o}
              className={`o-${o}`}
              style={{ flex: counts.get(o), background: 'currentColor' }}
            />
          ))}
        </div>
        <div className="legend">
          {OUTCOME_ORDER.filter((o) => counts.get(o)).map((o) => (
            <button
              key={o}
              className={`chip o-${o}`}
              style={{ border: filter === o ? '1.5px solid currentColor' : '1.5px solid transparent', cursor: 'pointer' }}
              onClick={() => setFilter(filter === o ? 'all' : o)}
              aria-pressed={filter === o}
            >
              {OUTCOME_TITLE[o]}: {counts.get(o)}
            </button>
          ))}
        </div>
        <p className="small muted" style={{ marginTop: 12 }}>
          Tested on <Term id="heldOut">held-out cases</Term> with{' '}
          <Term id="correction">correction for {all.length} markers</Term> at a false-alarm level
          of {(ctx.alpha * 100).toFixed(0)} %. Finished {when(run.finished_at)} after{' '}
          {duration(run.started_at, run.finished_at)}.
        </p>
        <div className="note warn small">
          <strong>Linked is not the same as causing.</strong> A marker can be linked to failure
          because it causes it (a tool returns a truncated amount), or because it follows from
          it (a check flags the wrong answer and a retry runs). Look at where in the run a marker
          occurs. This analysis also does not yet show <em>whether</em> runs with a marker fail
          more or less often, nor their failure rates.
        </div>
        {atThreshold > 0 && detailed ? (
          <div className="note small">
            {atThreshold} confirmed marker{atThreshold === 1 ? '' : 's'} sit exactly at the
            threshold: none of the {perms.join(' / ')} shuffles matched them, which is as strong
            as this test can show (<Term id="resolution">resolution</Term>). More shuffles in the
            advanced settings would show how far below the threshold they are.
          </div>
        ) : null}
      </div>

      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', margin: '18px 0 10px' }}>
        <select value={kind} onChange={(e) => setKind(e.target.value as MarkerKind | 'all')}>
          <option value="all">All kinds of markers</option>
          {kinds.map((k) => (
            <option key={k} value={k}>
              {KIND_TITLE[k]}
            </option>
          ))}
        </select>
        <input
          type="text"
          placeholder="Search markers"
          value={text}
          onChange={(e) => setText(e.target.value)}
          style={{ maxWidth: 260 }}
        />
        <span className="spacer" style={{ flex: 1 }} />
        <a className="btn" href={`${API}/runs/${run.id}/tables/verdicts.tsv`}>
          Download table
        </a>
      </div>

      {OUTCOME_ORDER.map((o) => {
        const items = shown
          .filter((f) => f.outcome === o)
          .sort((a, b) => (b.evidence.gain ?? -Infinity) - (a.evidence.gain ?? -Infinity));
        if (!items.length) return null;
        return (
          <section key={o} style={{ marginBottom: 22 }}>
            <h2 style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
              <OutcomeChip outcome={o} /> <span className="muted small">{items.length}</span>
            </h2>
            <p className="muted small" style={{ maxWidth: 760 }}>
              {OUTCOME_BLURB[o]}
            </p>
            {items.map((f) => (
              <FindingCard
                key={f.verdict.spec_id + f.marker.name}
                f={f}
                ctx={ctx}
                maxGain={maxGain}
                detailed={detailed}
                expert={expert}
              />
            ))}
          </section>
        );
      })}
    </>
  );
}

function FindingCard({
  f,
  ctx,
  maxGain,
  detailed,
  expert,
}: {
  f: Finding;
  ctx: RunContext;
  maxGain: number;
  detailed: boolean;
  expert: boolean;
}) {
  const e = f.evidence;
  const p = e.pAdjusted ?? e.p;
  return (
    <details className="finding">
      <summary>
        <div>
          <div className="kind">{KIND_TITLE[f.marker.kind]}</div>
          <div className="title">
            <MarkerView marker={f.marker} />
          </div>
          <div className="sentence">{plainSummary(f, ctx)}</div>
        </div>
        <div style={{ textAlign: 'right' }}>
          <GainBar gain={e.gain} low={e.ciLow} high={e.ciHigh} max={maxGain} />
        </div>
      </summary>
      <div className="body">
        <p className="small">
          <strong>What the marker means:</strong> {f.marker.sentence}
        </p>
        {f.atThreshold ? (
          <div className="flag">
            Confirmed exactly at the threshold: none of the {f.permutations} shuffles did as well,
            but a single one would have changed the outcome. Treat it as confirmed with little
            margin.
          </div>
        ) : null}
        {f.verdict.modifiers
          .filter((m) => MODIFIER_TEXT[m] && (detailed || m !== 'MULTINOMIAL_COMPATIBLE'))
          .map((m) => (
            <div className="flag" key={m}>
              {MODIFIER_TEXT[m]}
            </div>
          ))}
        {detailed ? (
          <table className="numbers" style={{ marginTop: 10 }}>
            <tbody>
              <tr>
                <th>
                  <Term id="gain">Prediction improvement</Term>
                </th>
                <td className="num">
                  {e.gain === null ? '–' : pct(likelihoodGain(e.gain))}
                  {e.ciLow !== null && e.ciHigh !== null
                    ? `  (95 % range ${pct(likelihoodGain(e.ciLow))} to ${pct(likelihoodGain(e.ciHigh))})`
                    : ''}
                </td>
              </tr>
              <tr>
                <th>
                  <Term id="shuffle">Shuffle test</Term> (chance of a result this strong without a
                  link)
                </th>
                <td className="num">
                  {fmtP(e.p)}
                  {f.permutations !== null ? `  over ${f.permutations} shuffles` : ''}
                </td>
              </tr>
              {e.pAdjusted !== null ? (
                <tr>
                  <th>
                    After <Term id="correction">correction</Term> (compared with{' '}
                    {ctx.alpha})
                  </th>
                  <td className="num">
                    {fmtP(e.pAdjusted)} {p !== null ? (p <= ctx.alpha ? '≤' : '>') : ''}{' '}
                    {ctx.alpha}
                  </td>
                </tr>
              ) : null}
              <tr>
                <th>
                  <Term id="power">Power</Term> for a {oddsRatio(ctx.deltaStar).toFixed(2)}× change
                  in the odds of failure
                </th>
                <td className="num">
                  {e.power === null ? 'unknown' : pct(e.power, 0)}
                  {e.powerSource === 'FORECAST' ? ' (forecast)' : ''} · needed{' '}
                  {pct(ctx.powerTarget, 0)}
                </td>
              </tr>
            </tbody>
          </table>
        ) : (
          <p className="small muted">Switch to “Detailed” at the top to see the numbers.</p>
        )}
        {expert ? (
          <table className="numbers" style={{ marginTop: 14 }}>
            <tbody>
              <tr>
                <th>hypothesis</th>
                <td className="num">{f.marker.name}</td>
              </tr>
              <tr>
                <th>label · modifiers</th>
                <td className="num">
                  {f.verdict.label}
                  {f.verdict.modifiers.length ? ` · ${f.verdict.modifiers.join(', ')}` : ''}
                  {f.verdict.reason ? ` · reason ${f.verdict.reason}` : ''}
                </td>
              </tr>
              <tr>
                <th>g_rw [95 % CI] (nats per run)</th>
                <td className="num">
                  {fmtNum(e.gain, 5)} [{fmtNum(e.ciLow, 5)}, {fmtNum(e.ciHigh, 5)}]
                </td>
              </tr>
              <tr>
                <th>p · p_adjusted (Holm, recomputed)</th>
                <td className="num">
                  {e.p ?? '–'} · {e.pAdjusted ?? '–'}
                </td>
              </tr>
              <tr>
                <th>power · source</th>
                <td className="num">
                  {e.power ?? '–'} · {e.powerSource}
                </td>
              </tr>
              <tr>
                <th>beta (case concentration)</th>
                <td className="num">{String(f.verdict.evidence.beta ?? '–')}</td>
              </tr>
              <tr>
                <th>spec</th>
                <td className="num">{f.verdict.spec_id}</td>
              </tr>
            </tbody>
          </table>
        ) : null}
      </div>
    </details>
  );
}

/** Which step-pattern searches the analysis tested, and the runs it left out for them. */
function StepPatternsUsed({ run }: { run: Run }) {
  const expert = useAtLeast('expert');
  const sets = run.features?.learned_sets ?? [];
  if (sets.length === 0) {
    return <p className="small muted">No step patterns were tested: case inputs and the version only.</p>;
  }
  const left = heldBack(run.features);
  return (
    <p className="small muted">
      Step patterns of {sets.length} search{sets.length === 1 ? '' : 'es'} were tested;{' '}
      {left.toLocaleString()} runs whose cases were <Term id="discovery">searched</Term> were left
      out.
      {expert ? <span className="mono"> {sets.join(', ')}</span> : null}
    </p>
  );
}
