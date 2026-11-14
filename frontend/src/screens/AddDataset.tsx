// /datasets/new (spec 7.3): register a manifest by server path, or upload a folder.
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';

import type { Dataset, UploadFile } from '../api/service';
import { MANIFEST } from '../domain/upload';
import { useRegisterDataset, useUploadDataset } from '../state/hooks';
import { UploadProgress } from '../ui/feedback';
import { FolderPicker } from '../ui/FolderPicker';
import { ProblemPanel } from '../ui/ProblemPanel';
import { Tabs } from '../ui/Tabs';

type Mode = 'path' | 'upload';

/** Remembered for the browser session once the server answered 403 LOCAL_PATHS_DISABLED. */
export const UPLOADS_ONLY_KEY = 'uploadsOnly';
export { NO_MANIFEST } from '../domain/upload';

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

function UploadForm({ onAdded }: { onAdded: (ds: Dataset) => void }) {
  const upload = useUploadDataset();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [sent, setSent] = useState<[number, number] | null>(null);

  function choose(chosen: UploadFile[]) {
    setSent(null);
    upload.reset();
    setFiles(chosen);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    upload.mutate(
      { files, onProgress: (done, total) => setSent([done, total]) },
      { onSuccess: onAdded },
    );
  }

  return (
    <form className="section" onSubmit={submit}>
      <FolderPicker
        label="Dataset folder"
        prompt="Drop the dataset folder here, or choose it:"
        files={files}
        onChoose={choose}
      />
      {sent ? <UploadProgress sent={sent[0]} total={sent[1]} /> : null}
      <div className="row" style={{ marginTop: '0.75rem' }}>
        <button type="submit" className="primary" disabled={files.length === 0 || upload.isPending}>
          {upload.isPending ? 'Uploading…' : 'Upload'}
        </button>
      </div>
      {upload.isError ? <ProblemPanel error={upload.error} /> : null}
    </form>
  );
}
