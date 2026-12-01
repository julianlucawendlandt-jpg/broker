// "Pull from n8n": connect a workflow (an n8n source of the service), pull its executions, and
// open what a pull stored. The API key goes to the service once and is never shown again.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { ApiError, api, followPull, type Source } from '../api/client';
import {
  N8N_DEFAULTS,
  PULL_ACTIVE,
  formProblems,
  pullSummary,
  sourceBody,
  type N8nForm,
  type VersionMode,
} from '../domain/n8nSource';
import { ErrorBox, when } from '../ui/parts';

const SOURCES = ['sources'];

export function N8nSources({ onOpen, opening }: { onOpen: (snapshotId: string) => void; opening: boolean }) {
  const sources = useQuery({ queryKey: SOURCES, queryFn: api.sources });
  const n8n = (sources.data ?? []).filter((s) => s.connector === 'n8n');
  const [adding, setAdding] = useState(false);

  return (
    <div className="panel">
      <h2>Pull from n8n</h2>
      <p className="small muted" style={{ maxWidth: 760 }}>
        The service reads a workflow’s executions through n8n’s API and turns them into run data.
        Each pull adds the executions n8n still holds to those pulled before. n8n deletes old
        executions after a while, so pull more often than that.
      </p>
      {sources.isPending ? <p className="small muted">Loading…</p> : null}
      <ErrorBox error={sources.error} />
      {n8n.map((s) => (
        <SourceRow key={s.id} source={s} onOpen={onOpen} opening={opening} />
      ))}
      {sources.isSuccess && n8n.length === 0 && !adding ? (
        <p className="small muted">No n8n workflow connected yet.</p>
      ) : null}
      {adding ? (
        <ConnectForm onDone={() => setAdding(false)} />
      ) : (
        <button className="btn" onClick={() => setAdding(true)}>
          Connect an n8n workflow
        </button>
      )}
    </div>
  );
}

// --- One connected workflow ---------------------------------------------------------------------

function SourceRow({
  source,
  onOpen,
  opening,
}: {
  source: Source;
  onOpen: (snapshotId: string) => void;
  opening: boolean;
}) {
  const client = useQueryClient();
  const pulls = useQuery({
    queryKey: ['pulls', source.id],
    queryFn: () => api.pulls(source.id),
    refetchInterval: (q) => (q.state.data?.[0] && PULL_ACTIVE.has(q.state.data[0].status) ? 1500 : false),
  });
  const latest = pulls.data?.[0];
  const active = latest !== undefined && PULL_ACTIVE.has(latest.status);
  const [message, setMessage] = useState<string | null>(null);
  const [newKey, setNewKey] = useState<string | null>(null);

  const activeId = active ? latest.id : null;
  useEffect(() => {
    if (activeId === null) return;
    setMessage(null);
    return followPull(activeId, setMessage);
  }, [activeId]);

  useEffect(() => {
    if (latest?.status === 'SUCCEEDED') void client.invalidateQueries({ queryKey: ['snapshots'] });
  }, [latest?.id, latest?.status, client]);

  const refresh = () => client.invalidateQueries({ queryKey: ['pulls', source.id] });
  const pull = useMutation({
    mutationFn: (newLineage: boolean) => api.startPull(source.id, newLineage),
    onSettled: refresh,
  });
  const remove = useMutation({
    mutationFn: () => api.deleteSource(source.id),
    onSuccess: () => client.invalidateQueries({ queryKey: SOURCES }),
  });
  const key = useMutation({
    mutationFn: (secret: string) => api.setSecret(source.id, secret),
    onSuccess: () => {
      setNewKey(null);
      void client.invalidateQueries({ queryKey: SOURCES });
    },
  });
  const lineage = pull.error instanceof ApiError && pull.error.code === 'LINEAGE_CHANGED';
  const config = source.config as { base_url?: string; workflow_id?: string };
  const busy = active || pull.isPending || remove.isPending;

  return (
    <div className="source-row">
      <div className="source-head">
        <div>
          <strong>{source.name}</strong>
          <div className="muted small mono">
            {config.base_url} · workflow {config.workflow_id}
          </div>
        </div>
        <div className="source-actions">
          <button className="btn primary" disabled={busy} onClick={() => pull.mutate(false)}>
            {active ? 'Pulling…' : 'Pull now'}
          </button>
          <button className="btn" disabled={busy} onClick={() => setNewKey(newKey === null ? '' : null)}>
            Change API key
          </button>
          <button
            className="btn"
            aria-label={`Disconnect ${source.name}`}
            disabled={busy}
            onClick={() => {
              if (
                window.confirm(
                  `Disconnect ${source.name}? Its stored API key is deleted; the data it pulled stay stored.`,
                )
              )
                remove.mutate();
            }}
          >
            Disconnect
          </button>
        </div>
      </div>

      {latest ? (
        <Status>
          <span className={latest.status === 'FAILED' ? 'bad-text' : undefined}>
            {active && message ? message : pullSummary(latest)}
          </span>{' '}
          <span className="muted">{when(latest.finished_at ?? latest.created_at)}</span>
          {latest.status === 'SUCCEEDED' && latest.snapshot_id ? (
            <>
              {' '}
              <button
                className="btn link"
                disabled={opening}
                onClick={() => onOpen(latest.snapshot_id as string)}
              >
                Open these runs
              </button>
            </>
          ) : null}
        </Status>
      ) : (
        <Status>
          <span className="muted">Not pulled yet.</span>
        </Status>
      )}
      {!source.has_secret ? (
        <div className="note warn small">No API key stored: set one before pulling.</div>
      ) : null}

      {newKey !== null ? (
        <form
          className="key-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (newKey) key.mutate(newKey);
          }}
        >
          <input
            type="password"
            autoComplete="off"
            placeholder="New n8n API key"
            aria-label={`New API key for ${source.name}`}
            value={newKey}
            onChange={(e) => setNewKey(e.target.value)}
          />
          <button className="btn primary" disabled={!newKey || key.isPending}>
            Save key
          </button>
        </form>
      ) : null}

      {lineage ? (
        <div className="note warn small">
          The settings changed since the last pull, so its runs cannot be continued. Starting over
          pulls only what n8n still holds; executions n8n has deleted since are lost for this
          workflow (earlier stored data stay).{' '}
          <button className="btn link" onClick={() => pull.mutate(true)}>
            Start over
          </button>
        </div>
      ) : (
        <ErrorBox error={pull.error} />
      )}
      <ErrorBox error={remove.error ?? key.error ?? pulls.error} />
    </div>
  );
}

function Status({ children }: { children: ReactNode }) {
  return <p className="small" style={{ margin: '6px 0 0' }}>{children}</p>;
}

// --- Connecting a workflow ----------------------------------------------------------------------

function ConnectForm({ onDone }: { onDone: () => void }) {
  const client = useQueryClient();
  const [form, setForm] = useState<N8nForm>(N8N_DEFAULTS);
  const [tried, setTried] = useState(false);
  const problems = formProblems(form);
  const create = useMutation({
    mutationFn: () => api.createSource(sourceBody(form)),
    onSuccess: async (source) => {
      setForm(N8N_DEFAULTS); // the key leaves the page's state
      await client.invalidateQueries({ queryKey: SOURCES });
      // The first pull; if it is refused, the row's "Pull now" shows why.
      await api.startPull(source.id).catch(() => undefined);
      await client.invalidateQueries({ queryKey: ['pulls', source.id] });
      onDone();
    },
  });
  const set = <K extends keyof N8nForm>(k: K, v: N8nForm[K]) => setForm((f) => ({ ...f, [k]: v }));
  const text = (k: keyof N8nForm, label: string, hint?: string, placeholder?: string) => (
    <label className="field">
      {label}
      <input
        type="text"
        value={form[k] as string}
        placeholder={placeholder}
        onChange={(e) => set(k, e.target.value)}
      />
      {hint ? <span className="hint muted small">{hint}</span> : null}
    </label>
  );

  function submit(e: FormEvent) {
    e.preventDefault();
    setTried(true);
    if (problems.length === 0) create.mutate();
  }

  return (
    <form className="connect-form" onSubmit={submit}>
      <h3>Connect an n8n workflow</h3>
      <div className="form-grid">
        {text('name', 'Name', 'How this app lists it.', 'invoice agent')}
        {text('baseUrl', 'Address of n8n', 'As in the browser, without /api/v1.', 'https://n8n.example.com')}
        <label className="field">
          API key
          <input
            type="password"
            autoComplete="off"
            value={form.apiKey}
            onChange={(e) => set('apiKey', e.target.value)}
          />
          <span className="hint muted small">
            n8n: Settings, n8n API. Stored encrypted by the service, never shown again.
          </span>
        </label>
        {text('workflowId', 'Workflow id', 'The id in the workflow’s address: …/workflow/<id>.')}
      </div>

      <details className="advanced">
        <summary>Which nodes and fields hold the runs</summary>
        <p className="small muted">
          Filled in for the testbed workflows; change them to match yours. Lists are comma-separated.
        </p>
        <div className="form-grid">
          {text('resultNode', 'Result node', 'Its output items are the runs.')}
          {text('inputNode', 'Input node', 'Its first item is the case; also gives the case of a run that stopped early.')}
          {text('caseField', 'Case field')}
          {text('runFields', 'Run fields', 'Together they tell the runs of one case apart.')}
          {text('successField', 'Success field', 'true or false.')}
          {text('stageFields', 'Failure stage fields', 'The first that is not empty names where a run failed.')}
          <label className="field">
            Version
            <select value={form.version} onChange={(e) => set('version', e.target.value as VersionMode)}>
              <option value="fingerprint">From the workflow itself (cosmetic edits ignored)</option>
              <option value="workflow_version">n8n’s version id (changes on every save)</option>
              <option value="field">A field of the result</option>
            </select>
          </label>
          {form.version === 'field' ? text('versionField', 'Version field') : null}
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={form.trajectory}
            onChange={(e) => set('trajectory', e.target.checked)}
          />
          Keep the steps of each run (needed to find step patterns)
        </label>
        {form.trajectory ? (
          <div className="form-grid">
            {text('outcomeNodes', 'Outcome nodes', 'Their output is the verdict, so it is left out of the steps.')}
            {text(
              'excludeFields',
              'Fields never kept',
              'Anything that gives the outcome away (grades, correct answers). Case and run fields are left out anyway.',
            )}
          </div>
        ) : null}
      </details>

      {tried && problems.length > 0 ? (
        <div className="error" role="alert">
          <ul>
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <ErrorBox error={create.error} />
      <div className="source-actions">
        <button className="btn primary" disabled={create.isPending}>
          {create.isPending ? 'Connecting…' : 'Connect and pull'}
        </button>
        <button type="button" className="btn" onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}
