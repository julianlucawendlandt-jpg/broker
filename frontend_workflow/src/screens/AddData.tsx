import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type ChangeEvent } from 'react';
import { useNavigate } from 'react-router';
import { api, uploadFolder, type Dataset, type UploadPart } from '../api/client';
import { ADAPTER } from './Home';
import { ErrorBox } from '../ui/parts';

const MANIFEST = 'manifest.toml';

/** Paths relative to the chosen folder: a folder picker names the folder first. */
function relative(paths: string[]): string[] {
  const split = paths.map((p) => p.replaceAll('\\', '/').split('/').filter(Boolean));
  const first = split[0]?.[0];
  const common = first !== undefined && split.every((s) => s.length > 1 && s[0] === first);
  return split.map((s) => (common ? s.slice(1) : s).join('/'));
}

const COMMAND = `cd src
uv run python -m data.n8n runs \\
    --mapping ../examples/n8n/<workflow>.json \\
    --snapshot ../tmp/n8n/<workflow>.snapshot.json \\
    --out ../tmp/n8n/<workflow>_runs`;

export function AddData() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [parts, setParts] = useState<UploadPart[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState<[number, number] | null>(null);
  const [path, setPath] = useState('');

  const opened = (d: Dataset) => {
    void client.invalidateQueries({ queryKey: ['datasets'] });
    navigate(`/workflows/${d.id}`);
  };
  const upload = useMutation({
    mutationFn: (p: UploadPart[]) => uploadFolder(p, (a, b) => setSent([a, b])),
    onSuccess: opened,
  });
  const register = useMutation({ mutationFn: api.registerPath, onSuccess: opened });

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
        <div className="panel">
          <h2>Or use a folder on the server</h2>
          <p className="small muted">
            Faster for large folders when the service runs on this machine: enter the full path of
            the folder’s <code>manifest.toml</code>.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (path.trim()) register.mutate(path.trim());
            }}
          >
            <input
              type="text"
              placeholder="C:\…\my_workflow_runs\manifest.toml"
              value={path}
              onChange={(e) => setPath(e.target.value)}
            />
            <div style={{ marginTop: 10 }}>
              <button className="btn primary" disabled={!path.trim() || register.isPending}>
                {register.isPending ? 'Reading…' : 'Open'}
              </button>
            </div>
          </form>
          <ErrorBox error={register.error} />
        </div>
      </div>
      <div className="panel">
        <h2>Where does the folder come from?</h2>
        <p className="small">
          For n8n it is made from a saved snapshot of the workflow’s executions and a mapping that
          says which field holds the case, the result and the failure reason. The command also
          finds the step patterns, on a share of the cases that are then held back from testing.
        </p>
        <pre className="cmd">{COMMAND}</pre>
        <p className="small muted">
          Options: <code>--share 0.5</code> (share of cases used to find patterns),{' '}
          <code>--seed 0</code>, <code>--versions A,B</code>, <code>--max-patterns 30</code>,{' '}
          <code>--no-discovery</code>. Importing directly from n8n in this app is planned.
        </p>
      </div>
    </>
  );
}
