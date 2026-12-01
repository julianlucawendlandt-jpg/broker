import { useMutation, useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { api, type AnalysisSettings } from '../api/client';
import { oddsRatio, permutationsNeeded } from '../domain/findings';
import { KIND_BLURB, KIND_ORDER, KIND_TITLE, parseMarker, type Marker } from '../domain/markers';
import { useAtLeast } from '../ui/level';
import { ErrorBox, MarkerView, Term, duration, when } from '../ui/parts';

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

  const markers = useMemo(
    () => (ds.data?.hypotheses ?? []).map((h) => parseMarker(h.name)),
    [ds.data],
  );
  const [chosen, setChosen] = useState<Set<string> | null>(null);
  const selected = chosen ?? new Set(markers.map((m) => m.name));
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
    queryKey: ['preview', id, settings],
    queryFn: () => api.preview(id, settings),
    enabled: ds.isSuccess && selected.size > 0,
  });
  const spec = preview.data?.specs[0]?.spec as Record<string, unknown> | undefined;
  const start = useMutation({
    mutationFn: () => api.createRun(id, settings),
    onSuccess: (r) => navigate(`/analyses/${r.id}`),
  });

  if (ds.error) return <ErrorBox error={ds.error} />;
  if (!ds.data) return <p className="muted">Loading…</p>;
  const d = ds.data;
  const discovery = d.qc.drops.filter((x) => x.reason === 'USED_FOR_DISCOVERY').length;
  const otherDrops = d.qc.drops.length - discovery;

  const groups = KIND_ORDER.map((k) => ({ kind: k, items: markers.filter((m) => m.kind === k) }))
    .filter((g) => g.items.length);
  const toggle = (names: string[], on: boolean) => {
    const next = new Set(selected);
    for (const n of names) {
      if (on) next.add(n);
      else next.delete(n);
    }
    setChosen(next);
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
            <div className="value">{d.n_units.toLocaleString()}</div>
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
            ? `${discovery.toLocaleString()} of ${d.qc.units_annotated.toLocaleString()} runs were used to find the step patterns and are left out, so no pattern is tested on the runs it was found on.`
            : 'No runs were set aside for finding step patterns.'}{' '}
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

      <div className="panel">
        <h2>Analyse</h2>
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
          disabled={selected.size === 0 || start.isPending || preview.isError}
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
              return (
                <li key={r.id}>
                  <div style={{ flex: 1 }}>
                    <Link to={`/analyses/${r.id}`} style={{ fontWeight: 600 }}>
                      {when(r.created_at)}
                    </Link>
                    <div className="muted small">
                      {n !== null ? `${n} markers · ` : ''}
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
