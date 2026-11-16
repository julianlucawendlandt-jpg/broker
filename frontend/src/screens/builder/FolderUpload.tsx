// A folder upload of the builder (builder spec 7.5, discovery spec 10.3): the folder picker
// (manifest.toml at the root), the upload's progress, the submit button and the refusal. The
// fixture and the discovery data use it; the caller sends the files.
import { useState, type FormEvent } from 'react';

import type { ApiError, OnProgress, UploadFile } from '../../api/service';
import { problemHint } from '../../domain/validation';
import { UploadProgress } from '../../ui/feedback';
import { FolderPicker } from '../../ui/FolderPicker';
import { ProblemPanel } from '../../ui/ProblemPanel';

export interface FolderUploadProps {
  /** The picker's accessible name. */
  label: string;
  prompt: string;
  pending: boolean;
  /** Whether uploading is refused for now (a job runs). */
  disabled?: boolean;
  error: ApiError | null;
  /** A new folder was chosen: the last upload's outcome no longer applies. */
  onChoose: () => void;
  /** Send the files; `done` once the server stored them. */
  onUpload: (files: UploadFile[], onProgress: OnProgress, done: () => void) => void;
}

export function FolderUpload({
  label,
  prompt,
  pending,
  disabled = false,
  error,
  onChoose,
  onUpload,
}: FolderUploadProps) {
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [sent, setSent] = useState<[number, number] | null>(null);

  function choose(chosen: UploadFile[]) {
    setSent(null);
    onChoose();
    setFiles(chosen);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    onUpload(
      files,
      (done, total) => setSent([done, total]),
      () => setFiles([]),
    );
  }

  return (
    <form onSubmit={submit}>
      <FolderPicker label={label} prompt={prompt} files={files} onChoose={choose} />
      {sent ? <UploadProgress sent={sent[0]} total={sent[1]} /> : null}
      <button type="submit" disabled={files.length === 0 || pending || disabled}>
        {pending ? 'Uploading…' : 'Upload folder'}
      </button>
      {error ? <ProblemPanel error={error} hint={problemHint(error.code)} /> : null}
    </form>
  );
}
