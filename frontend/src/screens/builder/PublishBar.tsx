// The draft editor's header (builder spec 7.5, 7.9): the name (editable), version and base; the save status
// and the job in one live region; Validate, Publish and Delete draft.
import { useId, useState } from 'react';

import type { DraftInfo } from '../../api/service';
import { PUBLISH_TEXT, publishState } from '../../domain/drafts';
import type { BufferStatus } from '../../domain/editorBuffer';
import { isJobTerminal, type JobProgress } from '../../domain/jobProgress';
import { problemHint } from '../../domain/validation';
import {
  useDeleteDraft,
  useLatestDraft,
  usePublishDraft,
  useRenameDraft,
} from '../../state/builder-hooks';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { useToast } from '../../ui/Toast';
import { DeleteDraftText } from '../adapters/AdapterList';
import { adapterPath, conflictText } from '../common';

export const SAVE_TEXT: Record<BufferStatus, string> = {
  LOADING: 'Loading…',
  SAVING: 'Saving…',
  SAVED: 'Saved',
  UNSAVED: 'Unsaved',
  ERROR: 'Save failed',
};

/** The job's line in the live region: the stage running, then that it finished. */
export function jobText(progress: JobProgress | null): string | null {
  if (progress === null) return null;
  if (isJobTerminal(progress.status)) return 'Validation finished';
  const stage = progress.stages.find((s) => s.status === 'RUNNING');
  return stage === undefined ? 'Validation queued' : `Validating: ${stage.stage}`;
}

/** The draft's name, edited in place: leaving the field (or Enter) saves the editor's text,
 * then renames the draft; Escape restores the name. */
function NameField({
  draft,
  flush,
  rename,
}: {
  draft: DraftInfo;
  flush: () => Promise<void>;
  rename: ReturnType<typeof useRenameDraft>;
}) {
  const [name, setName] = useState(draft.name);

  async function commit() {
    const next = name.trim();
    if (next === draft.name || rename.isPending) return;
    try {
      await flush();
    } catch {
      return; // the save error shows under the editor
    }
    rename.mutate({ name: next, version: draft.version });
  }

  return (
    <input
      className="name-input"
      aria-label="Adapter name"
      value={name}
      size={Math.max(name.length, 8)}
      spellCheck={false}
      onChange={(e) => setName(e.target.value)}
      onBlur={() => void commit()}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.currentTarget.blur();
        if (e.key === 'Escape') setName(draft.name);
      }}
    />
  );
}

export interface PublishBarProps {
  draft: DraftInfo;
  status: BufferStatus;
  progress: JobProgress | null;
  /** A job runs on the draft (a validation or a discovery), or a validation is being started. */
  running: boolean;
  flush: () => Promise<void>;
  onValidate: () => void;
  /** Navigate away without asking about unsaved text (the draft was published or deleted). */
  onLeave: (to: string) => void;
}

export function PublishBar({
  draft,
  status,
  progress,
  running,
  flush,
  onValidate,
  onLeave,
}: PublishBarProps) {
  const publish = usePublishDraft(draft.id);
  const remove = useDeleteDraft();
  const rename = useRenameDraft(draft.id);
  const latest = useLatestDraft(draft.id);
  const toast = useToast();
  const reasonId = useId();
  const [confirming, setConfirming] = useState<'publish' | 'delete' | null>(null);
  const state = publishState(draft);
  const job = jobText(progress);

  /** Publishing needs the saved text validated: save first, then ask if it still is. */
  async function askPublish() {
    try {
      await flush();
    } catch {
      return; // the save error shows under the editor
    }
    const current = latest();
    if (current !== undefined && publishState(current) === 'READY') setConfirming('publish');
  }

  function confirmPublish() {
    setConfirming(null);
    publish.mutate(undefined, {
      onSuccess: (adapter) => {
        toast(`Published ${adapter.name} ${adapter.version}`);
        onLeave(adapterPath(adapter.name, adapter.version));
      },
    });
  }

  function confirmDelete() {
    setConfirming(null);
    remove.mutate(draft.id, {
      onSuccess: () => onLeave('/adapters'),
      onError: (error) => (error.code === 'CONFLICT' ? toast(conflictText(error)) : undefined),
    });
  }

  return (
    <div className="section builder-bar">
      <div className="row spread">
        <div>
          <h1 style={{ margin: 0 }}>
            {/* A new name (from the server) starts the field afresh. */}
            <NameField key={draft.name} draft={draft} flush={flush} rename={rename} />{' '}
            {draft.version}
          </h1>
          <span className="note">
            {draft.base ? `Based on ${draft.base.name} ${draft.base.version}` : 'A new adapter'}
          </span>
        </div>
        <span className="save-status" role="status">
          {SAVE_TEXT[status]}
          {job ? ` · ${job}` : ''}
        </span>
        <div className="row">
          <button type="button" disabled={running} onClick={onValidate}>
            {running && draft.active_job?.kind !== 'discover' ? 'Validating…' : 'Validate'}
          </button>
          <button
            type="button"
            className="primary"
            disabled={state !== 'READY' || running || publish.isPending}
            aria-describedby={reasonId}
            onClick={() => void askPublish()}
          >
            Publish
          </button>
          <button
            type="button"
            className="danger"
            disabled={remove.isPending}
            onClick={() => setConfirming('delete')}
          >
            Delete draft
          </button>
        </div>
      </div>
      <p id={reasonId} className="note" style={{ marginBottom: 0 }}>
        {PUBLISH_TEXT[state]}
      </p>
      {publish.isError && publish.error.code !== 'DRAFT_NOT_VALIDATED' ? (
        <ProblemPanel error={publish.error} hint={problemHint(publish.error.code)} />
      ) : null}
      {rename.isError ? (
        <ProblemPanel error={rename.error} hint={problemHint(rename.error.code)} />
      ) : null}
      {remove.isError && remove.error.code !== 'CONFLICT' ? (
        <ProblemPanel error={remove.error} />
      ) : null}
      {confirming === 'publish' ? (
        <ConfirmDialog
          title="Publish adapter"
          body={
            <p>
              Publish{' '}
              <strong>
                {draft.name} {draft.version}
              </strong>
              ? Published versions cannot be changed.
            </p>
          }
          confirmLabel="Publish"
          onConfirm={confirmPublish}
          onCancel={() => setConfirming(null)}
        />
      ) : null}
      {confirming === 'delete' ? (
        <ConfirmDialog
          title="Delete draft"
          body={<DeleteDraftText draft={draft} />}
          confirmLabel="Delete"
          danger
          onConfirm={confirmDelete}
          onCancel={() => setConfirming(null)}
        />
      ) : null}
    </div>
  );
}
