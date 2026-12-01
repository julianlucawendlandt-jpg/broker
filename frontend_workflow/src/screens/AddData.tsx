import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type ChangeEvent } from 'react';
import { useNavigate } from 'react-router';
import { api, uploadFolder, type Dataset, type Snapshot, type UploadPart } from '../api/client';
import { ADAPTER } from './Home';
import { ErrorBox, when } from '../ui/parts';
import { N8nSources } from './N8nSources';

const MANIFEST = 'manifest.toml';

/** Paths relative to the chosen folder: a folder picker names the folder first. */
function relative(paths: string[]): string[] {
  const split = paths.map((p) => p.replaceAll('\\', '/').split('/').filter(Boolean));
  const first = split[0]?.[0];
  const common = first !== undefined && split.every((s) => s.length > 1 && s[0] === first);
  return split.map((s) => (common ? s.slice(1) : s).join('/'));
}

// The step patterns of pulled runs: found on runs.jsonl, then uploaded with the runs.
const PATTERNS = `cd src
uv run python -m data.stepdiscovery ../tmp/<workflow>/runs.jsonl \\
    --out ../tmp/<workflow>/patterns.json`;

export function AddData() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [parts, setParts] = useState<UploadPart[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState<[number, number] | null>(null);

  const opened = (d: Dataset) => {
    void client.invalidateQueries({ queryKey: ['datasets'] });
    navigate(`/workflows/${d.id}`);
  };
  const upload = useMutation({
    mutationFn: (p: UploadPart[]) => uploadFolder(p, (a, b) => setSent([a, b])),
    onSuccess: opened,
  });
  const register = useMutation({ mutationFn: api.register, onSuccess: opened });

  function chose(e: ChangeEvent<HTMLInputElement>) {
    const files = [...(e.target.files ?? [])];
    const rel = relative(files.map((f) => f.webkitRelativePath || f.name));
    setProblem(null);
    setParts(null);
    if (!rel.includes(MANIFEST)) {
      setProblem(`The folder has no ${MANIFEST} at its top level.`);
      return;
    }
    if (!rel.includes('runs.jsonl')) {
      setProblem('The folder has no runs.jsonl: it does not look like workflow run data.');
      return;
    }
    setParts(files.map((f, i) => ({ path: rel[i] ?? f.name, file: f })));
  }

  const size = parts?.reduce((s, p) => s + p.file.size, 0) ?? 0;
  const hasPatterns = parts?.some((p) => p.path === 'patterns.json') ?? false;
  const wrongKind =
    (upload.data && upload.data.adapter.name !== ADAPTER) ||
    (register.data && register.data.adapter.name !== ADAPTER);

  return (
    <>
      <h1>Add workflow data</h1>
      <p className="muted" style={{ maxWidth: 700 }}>
        A workflow’s data is a folder with three files: <code>runs.jsonl</code> (one line per
        run: its case, version, success or failure, and the steps it took),{' '}
        <code>patterns.json</code> (the step patterns found automatically) and{' '}
        <code>manifest.toml</code> (which ties them together).
      </p>
      {wrongKind ? (
        <div className="note warn">
          This folder was registered, but it is not workflow run data, so this app will not list
          it.
        </div>
      ) : null}
      <div className="grid-2">
        <div className="panel">
          <h2>Upload a folder</h2>
          <label className="drop" style={{ display: 'block', cursor: 'pointer' }}>
            <strong>Choose the folder</strong>
            <div className="muted small">It is sent to the analysis service on this machine.</div>
            <input
              type="file"
              // @ts-expect-error: non-standard folder selection, supported by every major browser
              webkitdirectory=""
              multiple
              onChange={chose}
              style={{ display: 'block', margin: '12px auto 0' }}
            />
          </label>
          {problem ? <div className="error">{problem}</div> : null}
          {parts ? (
            <div style={{ marginTop: 12 }}>
              <p className="small">
                {parts.length} files, {(size / 2 ** 20).toFixed(1)} MB.{' '}
                {hasPatterns
                  ? 'Step patterns included.'
                  : 'No patterns.json: only case inputs and the version will be tested.'}
              </p>
              <button
                className="btn primary"
                disabled={upload.isPending}
                onClick={() => upload.mutate(parts)}
              >
                {upload.isPending
                  ? `Uploading… ${sent ? Math.round((100 * sent[0]) / sent[1]) : 0} %`
                  : 'Upload and open'}
              </button>
            </div>
          ) : null}
          <ErrorBox error={upload.error} />
        </div>
        <StoredData
          onOpen={(id) => register.mutate(id)}
          opening={register.isPending}
          error={register.error}
        />
      </div>
      <N8nSources onOpen={(id) => register.mutate(id)} opening={register.isPending} />
      <div className="panel">
        <h2>Step patterns</h2>
        <p className="small">
          Pulled runs come without step patterns, so only case inputs and the version are tested.
          To test step patterns too, find them on the pulled <code>runs.jsonl</code> (on a share
          of the cases, which are then held back from testing), then upload <code>runs.jsonl</code>,{' '}
          <code>patterns.json</code> and the pulled <code>manifest.toml</code> with{' '}
          <code>[annotation] patterns = "patterns.json"</code> added:
        </p>
        <pre className="cmd">{PATTERNS}</pre>
        <p className="small muted">
          Options: <code>--share 0.5</code> (share of cases used to find patterns),{' '}
          <code>--seed 0</code>, <code>--versions A,B</code>, <code>--max-patterns 30</code>.
        </p>
      </div>
    </>
  );
}

/** Stored workflow data (committed snapshots of workflow runs): open one, or delete it. */
function StoredData({
  onOpen,
  opening,
  error,
}: {
  onOpen: (snapshotId: string) => void;
  opening: boolean;
  error: unknown;
}) {
  const client = useQueryClient();
  const stored = useQuery({ queryKey: ['snapshots'], queryFn: api.snapshots });
  const remove = useMutation({
    mutationFn: api.deleteSnapshot,
    onSettled: () => client.invalidateQueries({ queryKey: ['snapshots'] }),
  });
  const runs = (stored.data ?? []).filter((s) => s.manifest_adapter === ADAPTER);
  const name = (s: Snapshot) => s.label ?? s.manifest_dataset ?? s.id;

  return (
    <div className="panel">
      <h2>Or open stored workflow data</h2>
      <p className="small muted">
        Folders uploaded before and data pulled from n8n stay stored when the service restarts.
      </p>
      {stored.isPending ? <p className="small muted">Loading…</p> : null}
      {stored.isSuccess && runs.length === 0 ? (
        <p className="small muted">No stored workflow data yet.</p>
      ) : null}
      {runs.length > 0 ? (
        <table className="small">
          <tbody>
            {runs.map((s) => (
              <tr key={s.id}>
                <td>
                  <strong>{name(s)}</strong>
                  <div className="muted">
                    {s.origin === 'PULL' ? 'pulled' : 'uploaded'} {when(s.committed_at)}
                  </div>
                </td>
                <td style={{ whiteSpace: 'nowrap', textAlign: 'right' }}>
                  <button
                    className="btn primary"
                    disabled={opening || remove.isPending}
                    onClick={() => onOpen(s.id)}
                  >
                    Open
                  </button>{' '}
                  <button
                    className="btn"
                    aria-label={`Delete ${name(s)}`}
                    disabled={opening || remove.isPending}
                    onClick={() => {
                      if (window.confirm(`Delete the stored data ${name(s)}? This cannot be undone.`))
                        remove.mutate(s.id);
                    }}
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      <ErrorBox error={stored.error ?? error ?? remove.error} />
    </div>
  );
}
