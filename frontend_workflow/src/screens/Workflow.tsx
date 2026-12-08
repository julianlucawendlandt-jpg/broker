import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { api, type AnalysisSettings } from '../api/client';
import {
  heldBack,
  jobOutcome,
  lastUsed,
  selection,
  setsFor,
  type OfferedSet,
} from '../domain/discovery';
import { oddsRatio, permutationsNeeded } from '../domain/findings';
import { KIND_BLURB, KIND_ORDER, KIND_TITLE, parseMarker, type Marker } from '../domain/markers';
import { useAtLeast } from '../ui/level';
import { ErrorBox, MarkerView, Term, duration, when } from '../ui/parts';
import { ADAPTER } from './Home';

const RUN_STATUS: Record<string, string> = {
  QUEUED: 'Waiting',
  RUNNING: 'Running',
  SUCCEEDED: 'Done',
  FAILED: 'Failed',
  CANCELLED: 'Cancelled',
};

interface Overrides {
  alpha?: number;
  odds?: number; // target odds ratio; sent as delta_star = ln(odds)
  power_target?: number;
  n_perm?: number;
  seed?: number;
}

export function Workflow() {
  const { id = '' } = useParams();
  const navigate = useNavigate();
  const expert = useAtLeast('expert');
  const ds = useQuery({ queryKey: ['dataset', id], queryFn: () => api.dataset(id) });
  const runs = useQuery({
    queryKey: ['runs', id],
    queryFn: () => api.runs(id),
    refetchInterval: (q) =>
      q.state.data?.some((r) => r.status === 'RUNNING' || r.status === 'QUEUED') ? 4000 : false,
  });

  const client = useQueryClient();
  const learned = useQuery({
    queryKey: ['learned-sets'],
    queryFn: () => api.learnedSets(ADAPTER),
  });
  const offered = useMemo(
    () => (ds.data && learned.data ? setsFor(learned.data, ds.data) : []),
    [ds.data, learned.data],
  );
  // The step-pattern sets the analysis uses: as chosen, else those of the latest analysis.
  const [pickedSets, setPickedSets] = useState<string[] | null>(null);
  const sets = pickedSets ?? lastUsed(runs.data ?? [], offered);
  const features = selection(sets);
  // The markers of that selection: the case inputs, the version and the sets' step patterns.
  const built = useQuery({
    queryKey: ['features', id, sets],
    queryFn: () => api.featuresPreview(id, features),
    enabled: ds.isSuccess,
  });
  const markers = useMemo(
    () => (built.data?.catalog ?? []).map((h) => parseMarker(h.name)),
    [built.data],
  );
  // Markers switched off; any other (a new set's patterns too) is tested.
  const [off, setOff] = useState<ReadonlySet<string>>(new Set());
  const selected = new Set(markers.map((m) => m.name).filter((n) => !off.has(n)));
  const [over, setOver] = useState<Overrides>({});

  const settings: AnalysisSettings = {
    hypotheses: markers.map((m) => m.name).filter((n) => selected.has(n)),
    ...(over.alpha !== undefined ? { alpha: over.alpha } : {}),
    ...(over.odds !== undefined ? { delta_star: Math.log(over.odds) } : {}),
    ...(over.power_target !== undefined ? { power_target: over.power_target } : {}),
    ...(over.n_perm !== undefined ? { n_perm: over.n_perm } : {}),
    ...(over.seed !== undefined ? { seed: over.seed } : {}),
  };
  const preview = useQuery({
    queryKey: ['preview', id, settings, sets],
    queryFn: () => api.preview(id, settings, features),
    enabled: ds.isSuccess && built.isSuccess && selected.size > 0,
  });
  const spec = preview.data?.specs[0]?.spec as Record<string, unknown> | undefined;
  const start = useMutation({
    mutationFn: () => api.createRun(id, settings, features),
    onSuccess: (r) => navigate(`/analyses/${r.id}`),
  });

  const toggleSet = (setId: string, on: boolean) =>
    setPickedSets([...sets.filter((s) => s !== setId), ...(on ? [setId] : [])]);
  const found = (setId: string) => {
    void client.invalidateQueries({ queryKey: ['learned-sets'] });
    setPickedSets([...sets.filter((s) => s !== setId), setId]);
  };

  if (ds.error) return <ErrorBox error={ds.error} />;
  if (!ds.data) return <p className="muted">Loading…</p>;
  const d = ds.data;
  const discovery = heldBack(built.data?.features_used);
  const otherDrops = d.qc.drops.length;

  const groups = KIND_ORDER.map((k) => ({ kind: k, items: markers.filter((m) => m.kind === k) }))
    .filter((g) => g.items.length);
  const toggle = (names: string[], on: boolean) => {
    const next = new Set(selected);
    for (const n of names) {
      if (on) next.add(n);
      else next.delete(n);
    }
    setOff(new Set(markers.map((m) => m.name).filter((n) => !next.has(n))));
  };

  const alpha = Number(spec?.alpha ?? 0.05);
  const holm = spec?.multiplicity === 'HOLM';
  const nPerm = Number(spec?.n_perm ?? 99);
  const shuffles = holm ? permutationsNeeded(selected.size, alpha, nPerm) : nPerm;
  const delta = Number(spec?.delta_star ?? 0.5);

  return (
    <>
      <p className="small">
        <Link to="/">Workflows</Link> /
      </p>
      <h1>{d.dataset_id}</h1>

      <div className="panel">
        <h2>The data</h2>
        <div className="stats">
          <div className="stat">
            <div className="value">{(d.n_units - discovery).toLocaleString()}</div>
            <div className="label">runs to test on</div>
          </div>
          <div className="stat">
            <div className="value">{d.n_groups.toLocaleString()}</div>
            <div className="label">cases among them</div>
          </div>
          <div className="stat">
            <div className="value">{discovery.toLocaleString()}</div>
            <div className="label">
              runs used to <Term id="discovery">find step patterns</Term>
            </div>
          </div>
          <div className="stat">
            <div className="value">{markers.length}</div>
            <div className="label">
              <Term id="marker">markers</Term> available
            </div>
          </div>
        </div>
        <p className="small muted" style={{ marginTop: 10 }}>
          {discovery > 0
            ? `${discovery.toLocaleString()} of ${d.n_units.toLocaleString()} runs were used to find the chosen step patterns and are left out, so no pattern is tested on the runs it was found on.`
            : 'No step patterns are chosen, so no runs are set aside.'}{' '}
          {otherDrops > 0 ? `${otherDrops} further runs are left out (other versions).` : ''}
        </p>
        {expert ? (
          <dl className="facts small">
            <dt>Dataset</dt>
            <dd className="mono">{d.id}</dd>
            <dt>Adapter</dt>
            <dd className="mono">
              {d.adapter.name} {d.adapter.version}
            </dd>
            <dt>Dataset hash</dt>
            <dd className="mono">{d.dataset_hash}</dd>
            <dt>Data</dt>
            <dd className="mono">
              {d.snapshot.id} ({d.snapshot.origin})
            </dd>
          </dl>
        ) : null}
      </div>

      <StepPatterns
        datasetId={d.id}
        offered={offered}
        chosen={sets}
        loading={learned.isPending}
        error={learned.error}
        onToggle={toggleSet}
        onFound={found}
      />

      <div className="panel">
        <h2>Analyse</h2>
        <ErrorBox error={built.error} />
        {built.isPending ? <p className="muted small">Loading the markers…</p> : null}
        <p className="small muted">
          Choose what to test. Each marker you add makes the test for the others a little stricter
          (the <Term id="correction">correction for many markers</Term>) and the analysis longer.
        </p>
        {groups.map((g) => {
          const names = g.items.map((m) => m.name);
          const on = names.filter((n) => selected.has(n)).length;
          return (
            <div className="picker-group" key={g.kind}>
              <header>
                <input
                  type="checkbox"
                  aria-label={`All ${KIND_TITLE[g.kind]}`}
                  checked={on === names.length}
                  ref={(el) => {
                    if (el) el.indeterminate = on > 0 && on < names.length;
                  }}
                  onChange={(e) => toggle(names, e.target.checked)}
                />
                <div style={{ flex: 1 }}>
                  <strong>{KIND_TITLE[g.kind]}</strong>{' '}
                  <span className="muted small">
                    {on} of {names.length}
                  </span>
                  <div className="muted small">{KIND_BLURB[g.kind]}</div>
                </div>
              </header>
              <ul>
                {g.items.map((m: Marker) => (
                  <li key={m.name}>
                    <label>
                      <input
                        type="checkbox"
                        checked={selected.has(m.name)}
                        onChange={(e) => toggle([m.name], e.target.checked)}
                      />
                      <span>
                        <MarkerView marker={m} />
                        <div className="muted small">{m.sentence}</div>
                        {expert ? <div className="mono muted small">{m.name}</div> : null}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}

        <div className="note">
          {selected.size === 0 ? (
            'Choose at least one marker.'
          ) : (
            <>
              <strong>{selected.size}</strong> marker{selected.size === 1 ? '' : 's'} will be
              tested on held-out cases. A link counts as confirmed at a false-alarm level of{' '}
              <strong>{(alpha * 100).toFixed(0)} %</strong>
              {holm ? ' across all of them together' : ''}. Each is checked against{' '}
              <strong>{shuffles.toLocaleString()}</strong> <Term id="shuffle">shuffles</Term>
              {holm && shuffles > nPerm
                ? ` (raised from ${nPerm} so that the correction can be met at all)`
                : ''}
              , and the analysis looks for links that change the odds of failure by at least{' '}
              <strong>{oddsRatio(delta).toFixed(2)}×</strong> (
              <Term id="target">target effect</Term>).
              <div className="muted small" style={{ marginTop: 4 }}>
                Time grows with markers × shuffles: here{' '}
                {(selected.size * shuffles).toLocaleString()} model scorings, plus the power
                simulations.
              </div>
            </>
          )}
        </div>

        <details className="advanced">
          <summary>Advanced settings</summary>
          <div className="grid-2" style={{ marginTop: 8 }}>
            <label className="field">
              False-alarm level (alpha)
              <input
                type="number"
                step="0.01"
                min="0.001"
                max="0.5"
                placeholder={String(alpha)}
                value={over.alpha ?? ''}
                onChange={(e) =>
                  setOver({ ...over, alpha: e.target.value ? Number(e.target.value) : undefined })
                }
              />
              <span className="hint muted small">Share of false alarms you accept. Default 0.05.</span>
            </label>
            <label className="field">
              Target effect (odds ratio of failure)
              <input
                type="number"
                step="0.05"
                min="1.01"
                placeholder={oddsRatio(delta).toFixed(2)}
                value={over.odds ?? ''}
                onChange={(e) =>
                  setOver({ ...over, odds: e.target.value ? Number(e.target.value) : undefined })
                }
              />
              <span className="hint muted small">
                Smallest effect worth finding; decides what “ruled out” means.
              </span>
            </label>
            <label className="field">
              Power needed to rule out
              <input
                type="number"
                step="0.05"
                min="0.5"
                max="0.99"
                placeholder={String(spec?.power_target ?? 0.8)}
                value={over.power_target ?? ''}
                onChange={(e) =>
                  setOver({
                    ...over,
                    power_target: e.target.value ? Number(e.target.value) : undefined,
                  })
                }
              />
            </label>
            <label className="field">
              Minimum shuffles per marker
              <input
                type="number"
                step="100"
                min="19"
                placeholder={String(nPerm)}
                value={over.n_perm ?? ''}
                onChange={(e) =>
                  setOver({ ...over, n_perm: e.target.value ? Number(e.target.value) : undefined })
                }
              />
              <span className="hint muted small">
                More shuffles give a margin above the threshold, at the cost of time.
              </span>
            </label>
            <label className="field">
              Random seed
              <input
                type="number"
                step="1"
                min="0"
                placeholder={String(spec?.seed ?? 0)}
                value={over.seed ?? ''}
                onChange={(e) =>
                  setOver({ ...over, seed: e.target.value ? Number(e.target.value) : undefined })
                }
              />
              <span className="hint muted small">Same seed and data give the same result.</span>
            </label>
          </div>
          {expert && spec ? (
            <pre className="cmd" style={{ marginTop: 12 }}>
              {JSON.stringify(spec, null, 1)}
            </pre>
          ) : null}
        </details>
        <ErrorBox error={preview.error} />
        <ErrorBox error={start.error} />
        <button
          className="btn primary"
          style={{ marginTop: 10 }}
          disabled={selected.size === 0 || start.isPending || preview.isError || !built.isSuccess}
          onClick={() => start.mutate()}
        >
          {start.isPending ? 'Starting…' : 'Start analysis'}
        </button>
      </div>

      <div className="panel">
        <h2>Analyses</h2>
        {runs.data?.length ? (
          <ul className="list">
            {[...runs.data].reverse().map((r) => {
              const n = Array.isArray(r.settings.hypotheses) ? r.settings.hypotheses.length : null;
              const nSets = r.features?.learned_sets.length ?? 0;
              return (
                <li key={r.id}>
                  <div style={{ flex: 1 }}>
                    <Link to={`/analyses/${r.id}`} style={{ fontWeight: 600 }}>
                      {when(r.created_at)}
                    </Link>
                    <div className="muted small">
                      {n !== null ? `${n} markers · ` : ''}
                      {nSets > 0 ? `step patterns of ${nSets} search${nSets === 1 ? '' : 'es'} · ` : ''}
                      {r.status === 'RUNNING'
                        ? `${r.progress.tasks_done} of ${r.progress.tasks_total} steps`
                        : `took ${duration(r.started_at, r.finished_at)}`}
                    </div>
                  </div>
                  <span className="chip neutral">{RUN_STATUS[r.status] ?? r.status}</span>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="muted">None yet.</p>
        )}
      </div>
    </>
  );
}

const DEFAULTS = { share: 0.5, seed: 0, minSupport: 10, maxPatterns: 30 };

/**
 * The step patterns: the searches already made on this workflow (each a learned set) to test,
 * and a new search. A search runs on the service as a job; the set it writes is chosen at once.
 */
function StepPatterns({
  datasetId,
  offered,
  chosen,
  loading,
  error,
  onToggle,
  onFound,
}: {
  datasetId: string;
  offered: OfferedSet[];
  chosen: string[];
  loading: boolean;
  error: unknown;
  onToggle: (setId: string, on: boolean) => void;
  onFound: (setId: string) => void;
}) {
  const expert = useAtLeast('expert');
  const [form, setForm] = useState(DEFAULTS);
  const [jobId, setJobId] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: () =>
      api.stepDiscovery(datasetId, {
        share: form.share,
        seed: form.seed,
        min_support: form.minSupport,
        max_patterns: form.maxPatterns,
      }),
    onSuccess: (ref) => setJobId(ref.job_id),
  });
  const job = useQuery({
    queryKey: ['job', jobId],
    queryFn: () => api.job(jobId ?? ''),
    enabled: jobId !== null,
    refetchInterval: (q) =>
      q.state.data && jobOutcome(q.state.data).state !== 'running' ? false : 1500,
  });
  const outcome = job.data && job.data.id === jobId ? jobOutcome(job.data) : null;
  const running = start.isPending || (jobId !== null && (outcome === null || outcome.state === 'running'));

  // A finished search's set is chosen once.
  const handled = useRef<string | null>(null);
  useEffect(() => {
    if (outcome?.state === 'found' && handled.current !== jobId) {
      handled.current = jobId;
      onFound(outcome.setId);
    }
  }, [outcome, jobId, onFound]);

  const field = (key: keyof typeof DEFAULTS, label: string, hint: string, step: string, min: string, max?: string) => (
    <label className="field">
      {label}
      <input
        type="number"
        step={step}
        min={min}
        max={max}
        value={form[key]}
        onChange={(e) => setForm({ ...form, [key]: e.target.value === '' ? DEFAULTS[key] : Number(e.target.value) })}
      />
      <span className="hint muted small">{hint}</span>
    </label>
  );

  return (
    <div className="panel">
      <h2>Step patterns</h2>
      <p className="small muted">
        Sequences of nodes and recorded values are <Term id="discovery">found automatically</Term>{' '}
        on a share of the cases; the runs of those cases are then left out of the analysis. Choose
        which searches to test.
      </p>
      <ErrorBox error={error} />
      {loading ? <p className="muted small">Loading…</p> : null}
      {!loading && offered.length === 0 ? (
        <p className="muted small">No search yet: only case inputs and the version can be tested.</p>
      ) : null}
      <ul className="list">
        {offered.map((o) => (
          <li key={o.set.id}>
            <label style={{ display: 'flex', gap: 8, flex: 1, alignItems: 'flex-start' }}>
              <input
                type="checkbox"
                checked={chosen.includes(o.set.id)}
                onChange={(e) => onToggle(o.set.id, e.target.checked)}
              />
              <span style={{ flex: 1 }}>
                <strong>
                  {o.nPatterns} step pattern{o.nPatterns === 1 ? '' : 's'}
                </strong>{' '}
                <span className="muted small">
                  found on {o.cases?.toLocaleString() ?? '?'} cases ({o.runs?.toLocaleString() ?? '?'}{' '}
                  runs){o.share !== null ? `, ${Math.round(o.share * 100)} % of the cases` : ''}
                </span>
                {o.sameData ? null : (
                  <span className="chip neutral" style={{ marginLeft: 6 }}>
                    earlier data
                  </span>
                )}
                <details>
                  <summary className="small">The patterns</summary>
                  <ul className="small">
                    {o.set.features.map((f) => (
                      <li key={f.name}>
                        <MarkerView marker={parseMarker(f.name)} />
                        {expert && f.support !== null && f.support !== undefined ? (
                          <span className="muted"> · support {f.support}</span>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                </details>
                {expert ? (
                  <div className="mono muted small">
                    {o.set.id} · seed {o.seed ?? '?'} · min support {o.minSupport ?? '?'}
                  </div>
                ) : null}
              </span>
            </label>
          </li>
        ))}
      </ul>
      {chosen.length > 1 ? (
        <p className="note small">
          The runs used by any of the chosen searches are left out of the analysis.
        </p>
      ) : null}

      <h3>Find step patterns</h3>
      <div className="grid-2">
        {field('share', 'Share of cases to search', 'These cases are used up: their runs are not tested. Default 0.5.', '0.05', '0.05', '0.95')}
        {field('seed', 'Random seed', 'Which cases are drawn; same seed and data, same patterns.', '1', '0')}
      </div>
      <details className="advanced">
        <summary>Advanced settings</summary>
        <div className="grid-2" style={{ marginTop: 8 }}>
          {field('minSupport', 'Minimum support', 'Runs a pattern must occur in to be kept (at least 2 % of the runs searched).', '1', '1')}
          {field('maxPatterns', 'Most patterns kept', 'Each pattern kept is one more marker to test.', '1', '1')}
        </div>
      </details>
      <ErrorBox error={start.error} />
      {outcome?.state === 'failed' ? <div className="error">{outcome.message}</div> : null}
      {job.error ? <ErrorBox error={job.error} /> : null}
      <button className="btn" style={{ marginTop: 10 }} disabled={running} onClick={() => start.mutate()}>
        {running ? 'Searching…' : 'Find step patterns'}
      </button>
      {outcome?.state === 'found' ? (
        <span className="muted small" style={{ marginLeft: 10 }}>
          Found; the new patterns are chosen below.
        </span>
      ) : null}
    </div>
  );
}
