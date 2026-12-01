// /datasets/new (spec 7.3): upload a folder, or register stored data (a committed snapshot)
// again, which is how datasets come back after a service restart. Stored data is deleted here.
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';

import type { ApiError, Dataset, Snapshot, UploadFile } from '../api/service';
import {
  useDeleteSnapshot,
  useRegisterDataset,
  useSnapshots,
  useUploadDataset,
} from '../state/hooks';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { Skeleton, UploadProgress } from '../ui/feedback';
import { FolderPicker } from '../ui/FolderPicker';
import { ProblemPanel } from '../ui/ProblemPanel';
import { Tabs } from '../ui/Tabs';
import { fmtTime } from './common';

type Mode = 'upload' | 'stored';

export { NO_MANIFEST } from '../domain/upload';

export function AddDataset() {
  const navigate = useNavigate();
  const [mode, setMode] = useState<Mode>('upload');
  const opened = (ds: Dataset) => void navigate(`/datasets/${encodeURIComponent(ds.id)}`);

  return (
    <>
      <h1>Add dataset</h1>
      <Tabs
        label="How to add the dataset"
        tabs={[
          { id: 'upload', title: 'Upload folder' },
          { id: 'stored', title: 'Stored data' },
        ]}
        selected={mode}
        onSelect={setMode}
      />
      {mode === 'upload' ? <UploadForm onAdded={opened} /> : <StoredData onAdded={opened} />}
    </>
  );
}

/** What a snapshot is called: its label, else the [dataset] id of its manifest, else its id. */
function snapshotName(s: Snapshot): string {
  return s.label ?? s.manifest_dataset ?? s.id;
}

function StoredData({ onAdded }: { onAdded: (ds: Dataset) => void }) {
  const snapshots = useSnapshots();
  const register = useRegisterDataset();
  const remove = useDeleteSnapshot();
  const [deleting, setDeleting] = useState<Snapshot | null>(null);
  const [failure, setFailure] = useState<ApiError | null>(null);

  function registerOne(s: Snapshot) {
    setFailure(null);
    register.mutate(s.id, { onSuccess: onAdded, onError: setFailure });
  }

  function confirmDelete(s: Snapshot) {
    setDeleting(null);
    setFailure(null);
    remove.mutate(s.id, { onError: setFailure });
  }

  const busy = register.isPending || remove.isPending;
  return (
    <section className="section">
      {failure ? <ProblemPanel error={failure} /> : null}
      {snapshots.isPending ? (
        <Skeleton height="1.5rem" lines={2} />
      ) : snapshots.isError ? (
        <ProblemPanel error={snapshots.error} />
      ) : snapshots.data.length === 0 ? (
        <p className="muted">No stored data yet: upload a folder first.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Data</th>
                <th>Adapter</th>
                <th>Origin</th>
                <th className="num">Files</th>
                <th>Stored</th>
                <th>
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {snapshots.data.map((s) => (
                <tr key={s.id}>
                  <td>
                    {snapshotName(s)} <code className="muted">{s.id}</code>
                  </td>
                  <td>{s.manifest_adapter ?? '—'}</td>
                  <td>{s.origin}</td>
                  <td className="num">{s.n_files}</td>
                  <td>{fmtTime(s.committed_at)}</td>
                  <td>
                    <div className="row">
                      <button
                        type="button"
                        className="primary"
                        aria-label={`Register ${snapshotName(s)}`}
                        disabled={busy}
                        onClick={() => registerOne(s)}
                      >
                        Register
                      </button>
                      <button
                        type="button"
                        className="danger"
                        aria-label={`Delete ${snapshotName(s)}`}
                        disabled={busy}
                        onClick={() => setDeleting(s)}
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {deleting ? (
        <ConfirmDialog
          title="Delete stored data"
          body={
            <p>
              Delete the files of <strong>{snapshotName(deleting)}</strong> ({deleting.id})? This
              cannot be undone. Data a registered dataset is built from cannot be deleted: delete
              the dataset first.
            </p>
          }
          confirmLabel="Delete"
          danger
          onConfirm={() => confirmDelete(deleting)}
          onCancel={() => setDeleting(null)}
        />
      ) : null}
    </section>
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
