// /datasets/new (spec 7.3): register a manifest by server path, or upload a folder.
import { useState, type DragEvent, type FormEvent } from 'react';
import { useNavigate } from 'react-router';

import type { Dataset, UploadFile } from '../api/service';
import { hasRootManifest, MANIFEST, relativeToFolder } from '../domain/upload';
import { useRegisterDataset, useUploadDataset } from '../state/hooks';
import { ProgressBar } from '../ui/feedback';
import { ProblemPanel } from '../ui/ProblemPanel';
import { Tabs } from '../ui/Tabs';

type Mode = 'path' | 'upload';

/** Remembered for the browser session once the server answered 403 LOCAL_PATHS_DISABLED. */
export const UPLOADS_ONLY_KEY = 'uploadsOnly';
export const NO_MANIFEST = `The folder has no ${MANIFEST} at its root.`;

function readUploadsOnly(): boolean {
  try {
    return sessionStorage.getItem(UPLOADS_ONLY_KEY) === '1';
  } catch {
    return false;
  }
}

function rememberUploadsOnly(): void {
  try {
    sessionStorage.setItem(UPLOADS_ONLY_KEY, '1');
  } catch {
    // the choice then lasts as long as the page
  }
}

export function AddDataset() {
  const navigate = useNavigate();
  const [uploadsOnly, setUploadsOnly] = useState(readUploadsOnly);
  const [mode, setMode] = useState<Mode>(uploadsOnly ? 'upload' : 'path');
  const opened = (ds: Dataset) => void navigate(`/datasets/${encodeURIComponent(ds.id)}`);

  function onPathsDisabled() {
    rememberUploadsOnly();
    setUploadsOnly(true);
    setMode('upload');
  }

  return (
    <>
      <h1>Add dataset</h1>
      {uploadsOnly ? (
        <p className="note">This server accepts uploads only.</p>
      ) : (
        <Tabs
          label="How to add the dataset"
          tabs={[
            { id: 'path', title: 'Server path' },
            { id: 'upload', title: 'Upload folder' },
          ]}
          selected={mode}
          onSelect={setMode}
        />
      )}
      {mode === 'path' && !uploadsOnly ? (
        <PathForm onAdded={opened} onPathsDisabled={onPathsDisabled} />
      ) : (
        <UploadForm onAdded={opened} />
      )}
    </>
  );
}

function PathForm({
  onAdded,
  onPathsDisabled,
}: {
  onAdded: (ds: Dataset) => void;
  onPathsDisabled: () => void;
}) {
  const register = useRegisterDataset();
  const [path, setPath] = useState('');

  function submit(e: FormEvent) {
    e.preventDefault();
    register.mutate(path.trim(), {
      onSuccess: onAdded,
      onError: (error) => {
        if (error.code === 'LOCAL_PATHS_DISABLED') onPathsDisabled();
      },
    });
  }

  return (
    <form className="section" onSubmit={submit}>
      <div className="field">
        <label htmlFor="manifest-path">Absolute path of {MANIFEST} on the server</label>
        <input
          id="manifest-path"
          type="text"
          value={path}
          placeholder={`/data/my_dataset/${MANIFEST}`}
          onChange={(e) => setPath(e.target.value)}
        />
      </div>
      <button type="submit" className="primary" disabled={path.trim() === '' || register.isPending}>
        {register.isPending ? 'Registering…' : 'Register'}
      </button>
      {register.isError ? <ProblemPanel error={register.error} /> : null}
    </form>
  );
}

/** Every file below the dropped entries, with its path from the drop (folder name first). */
async function droppedFiles(e: DragEvent): Promise<{ path: string; file: File }[]> {
  const out: { path: string; file: File }[] = [];
  async function walk(entry: FileSystemEntry): Promise<void> {
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) =>
        (entry as FileSystemFileEntry).file(resolve, reject),
      );
      out.push({ path: entry.fullPath, file });
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) =>
        reader.readEntries(resolve, reject),
      );
      if (batch.length === 0) return;
      for (const child of batch) await walk(child);
    }
  }
  const entries = [...e.dataTransfer.items]
    .map((item) => item.webkitGetAsEntry())
    .filter((entry): entry is FileSystemEntry => entry !== null);
  for (const entry of entries) await walk(entry);
  return out;
}

function UploadForm({ onAdded }: { onAdded: (ds: Dataset) => void }) {
  const upload = useUploadDataset();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const [sent, setSent] = useState<[number, number] | null>(null);

  function choose(chosen: { path: string; file: Blob }[]) {
    const paths = relativeToFolder(chosen.map((c) => c.path));
    setSent(null);
    upload.reset();
    if (!hasRootManifest(paths)) {
      setFiles([]);
      setRefusal(NO_MANIFEST);
      return;
    }
    setRefusal(null);
    setFiles(chosen.map((c, i) => ({ path: paths[i] ?? c.path, file: c.file })));
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    void droppedFiles(e).then(choose);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    upload.mutate(
      { files, onProgress: (done, total) => setSent([done, total]) },
      { onSuccess: onAdded },
    );
  }

  const bytes = files.reduce((n, f) => n + f.file.size, 0);
  return (
    <form className="section" onSubmit={submit}>
      <div
        className={over ? 'dropzone over' : 'dropzone'}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <p>Drop the dataset folder here, or choose it:</p>
        <input
          type="file"
          multiple
          aria-label="Dataset folder"
          ref={(el) => el?.setAttribute('webkitdirectory', '')}
          onChange={(e) =>
            choose(
              [...(e.target.files ?? [])].map((file) => ({
                path: file.webkitRelativePath || file.name,
                file,
              })),
            )
          }
        />
      </div>
      {refusal ? (
        <p className="field-error" role="alert">
          {refusal}
        </p>
      ) : null}
      {files.length > 0 ? (
        <p className="note">
          {files.length} files, {bytes} bytes, with {MANIFEST} at the root.
        </p>
      ) : null}
      {sent ? <ProgressBar value={sent[1] === 0 ? 1 : sent[0] / sent[1]} label="Upload" /> : null}
      <div className="row" style={{ marginTop: '0.75rem' }}>
        <button type="submit" className="primary" disabled={files.length === 0 || upload.isPending}>
          {upload.isPending ? 'Uploading…' : 'Upload'}
        </button>
        {sent ? (
          <small className="muted">
            {sent[0]} / {sent[1]} bytes sent
          </small>
        ) : null}
      </div>
      {upload.isError ? <ProblemPanel error={upload.error} /> : null}
    </form>
  );
}
