// The files of a draft (builder spec 7.5): adapter.yaml and the logic files open in the editor;
// a logic file can be added or deleted; the fixture is replaced by uploading a folder.
import { useId, useState, type FormEvent } from 'react';

import type { DraftInfo, UploadFile } from '../../api/service';
import { fileGroups, logicPath, SPEC_FILE } from '../../domain/drafts';
import { useDeleteDraftFile, usePutDraftFile, useUploadFixture } from '../../state/builder-hooks';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { UploadProgress } from '../../ui/feedback';
import { FolderPicker } from '../../ui/FolderPicker';
import { ProblemPanel } from '../../ui/ProblemPanel';

const LOGIC_PREFIX = 'logic/';

export interface FilePanelProps {
  draft: DraftInfo;
  openPath: string;
  /** Whether the open file has text the server does not have. */
  unsaved: boolean;
  onOpen: (path: string) => void;
  /** Before the open file is deleted: save what can be saved, then open adapter.yaml. */
  onDeleteOpen: () => Promise<void>;
}

export function FilePanel({ draft, openPath, unsaved, onOpen, onDeleteOpen }: FilePanelProps) {
  const remove = useDeleteDraftFile(draft.id);
  const [deleting, setDeleting] = useState<string | null>(null);
  const groups = fileGroups(draft.files);

  async function confirmDelete(path: string) {
    setDeleting(null);
    if (path === openPath) await onDeleteOpen();
    remove.mutate(path);
  }

  const file = (path: string, label: string) => (
    <button
      type="button"
      className="file"
      aria-current={path === openPath ? 'true' : undefined}
      onClick={() => onOpen(path)}
    >
      {label}
      {path === openPath && unsaved ? (
        <span className="unsaved" title="Unsaved changes">
          {' '}
          •<span className="visually-hidden"> (unsaved)</span>
        </span>
      ) : null}
    </button>
  );

  return (
    <nav aria-label="Files" className="file-panel">
      <h3>Files</h3>
      <ul className="plain">
        <li>{file(SPEC_FILE, SPEC_FILE)}</li>
      </ul>
      <h4 className="mono">{LOGIC_PREFIX}</h4>
      <ul className="plain">
        {groups.logic.map(({ path }) => (
          <li key={path} className="row spread">
            {file(path, path.slice(LOGIC_PREFIX.length))}
            <button
              type="button"
              className="link"
              aria-label={`Delete ${path}`}
              disabled={remove.isPending}
              onClick={() => setDeleting(path)}
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
      <NewFile draft={draft} onCreated={onOpen} />
      {remove.isError ? <ProblemPanel error={remove.error} /> : null}
      <h3>Fixture</h3>
      <p className="note">
        {groups.fixture.count} files, {groups.fixture.bytes} bytes
      </p>
      <FixtureUpload draftId={draft.id} />
      {groups.other.length > 0 ? (
        <>
          <h3>Other files</h3>
          <ul className="plain mono">
            {groups.other.map(({ path }) => (
              <li key={path}>{path}</li>
            ))}
          </ul>
        </>
      ) : null}
      {deleting ? (
        <ConfirmDialog
          title="Delete file"
          body={
            <p>
              Delete <code>{deleting}</code>? Its text is lost.
            </p>
          }
          confirmLabel="Delete"
          danger
          onConfirm={() => void confirmDelete(deleting)}
          onCancel={() => setDeleting(null)}
        />
      ) : null}
    </nav>
  );
}

/** New file: a logic file named as you type, refused before any request when the name is. */
function NewFile({ draft, onCreated }: { draft: DraftInfo; onCreated: (path: string) => void }) {
  const put = usePutDraftFile(draft.id);
  const ids = useId();
  const [asking, setAsking] = useState(false);
  const [name, setName] = useState('');
  const [refusal, setRefusal] = useState<string | null>(null);

  function close() {
    setAsking(false);
    setName('');
    setRefusal(null);
    put.reset();
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const path = logicPath(name.trim());
    if (typeof path !== 'string') return setRefusal(path.error);
    if (draft.files.some((f) => f.path === path)) return setRefusal(`${path} exists already`);
    setRefusal(null);
    put.mutate(
      { path, text: '' },
      {
        onSuccess: () => {
          close();
          onCreated(path);
        },
      },
    );
  }

  if (!asking) {
    return (
      <button type="button" onClick={() => setAsking(true)}>
        New file
      </button>
    );
  }
  const error = refusal ?? (put.error ? (put.error.detail ?? put.error.title) : null);
  return (
    <form className="field" onSubmit={submit}>
      <label htmlFor={`${ids}-name`}>New logic file</label>
      <span className="row">
        <input
          id={`${ids}-name`}
          type="text"
          value={name}
          placeholder="helpers"
          aria-invalid={error !== null}
          aria-describedby={error ? `${ids}-error` : undefined}
          onChange={(e) => {
            setName(e.target.value);
            setRefusal(null);
            put.reset();
          }}
        />
        <span className="mono">.star</span>
      </span>
      {error ? (
        <p id={`${ids}-error`} className="field-error" role="alert">
          {error}
        </p>
      ) : null}
      <span className="row">
        <button type="submit" className="primary" disabled={put.isPending}>
          Create
        </button>
        <button type="button" onClick={close}>
          Cancel
        </button>
      </span>
    </form>
  );
}

/** The fixture: a folder with manifest.toml at its root replaces it (same rules as AddDataset). */
function FixtureUpload({ draftId }: { draftId: string }) {
  const upload = useUploadFixture(draftId);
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
      { onSuccess: () => setFiles([]) },
    );
  }

  return (
    <form onSubmit={submit}>
      <FolderPicker
        label="Fixture folder"
        prompt="Drop the fixture folder here, or choose it:"
        files={files}
        onChoose={choose}
      />
      {sent ? <UploadProgress sent={sent[0]} total={sent[1]} /> : null}
      <button type="submit" disabled={files.length === 0 || upload.isPending}>
        {upload.isPending ? 'Uploading…' : 'Upload folder'}
      </button>
      {upload.isError ? <ProblemPanel error={upload.error} /> : null}
    </form>
  );
}
