// /adapters (builder spec 7.2): the published adapters and the drafts.
import { useState } from 'react';
import { Link } from 'react-router';

import type { ApiError, DraftInfo } from '../../api/service';
import { publishState } from '../../domain/drafts';
import { useDeleteDraft, useDrafts } from '../../state/builder-hooks';
import { useAdapters } from '../../state/hooks';
import { KindChip, PublishChip } from '../../ui/chips';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { Skeleton, Spinner } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { useToast } from '../../ui/Toast';
import { adapterPath, conflictText, draftPath, fmtTime } from '../common';
import { ImportZip } from './ImportZip';

export function AdapterList() {
  return (
    <>
      <div className="row spread">
        <h1>Adapters</h1>
        <div className="row">
          <Link className="button primary" to="/adapters/new">
            New adapter
          </Link>
          <ImportZip />
        </div>
      </div>
      <Published />
      <Drafts />
    </>
  );
}

function Published() {
  const adapters = useAdapters();
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>
        Published adapters {adapters.isFetching && adapters.data ? <Spinner /> : null}
      </h2>
      {adapters.isPending ? (
        <Skeleton height="1.5rem" lines={3} />
      ) : adapters.isError ? (
        <ProblemPanel error={adapters.error} />
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Kind</th>
                <th>Latest version</th>
                <th>Unit</th>
                <th>Published</th>
                <th>Default features</th>
              </tr>
            </thead>
            <tbody>
              {adapters.data.map((a) => (
                <tr key={a.name}>
                  <td>
                    <Link to={adapterPath(a.name)}>{a.name}</Link>
                  </td>
                  <td>
                    <KindChip kind={a.kind} />
                  </td>
                  <td>{a.version}</td>
                  <td>{a.unit ?? '—'}</td>
                  <td>{fmtTime(a.published_at)}</td>
                  <td>
                    {a.default_features == null
                      ? '—'
                      : `${a.default_features.name} ${a.default_features.version ?? ''}`.trim()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Drafts() {
  const drafts = useDrafts();
  const remove = useDeleteDraft();
  const toast = useToast();
  const [deleting, setDeleting] = useState<DraftInfo | null>(null);
  const [failure, setFailure] = useState<ApiError | null>(null);

  function confirmDelete(draft: DraftInfo) {
    setDeleting(null);
    setFailure(null);
    remove.mutate(draft.id, {
      onError: (error) =>
        error.code === 'CONFLICT' ? toast(conflictText(error)) : setFailure(error),
    });
  }

  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>
        Drafts {drafts.isFetching && drafts.data ? <Spinner /> : null}
      </h2>
      {failure ? <ProblemPanel error={failure} /> : null}
      {drafts.isPending ? (
        <Skeleton height="1.5rem" lines={2} />
      ) : drafts.isError ? (
        <ProblemPanel error={drafts.error} />
      ) : drafts.data.length === 0 ? (
        <>
          <p>No drafts</p>
          <Link className="button primary" to="/adapters/new">
            New adapter
          </Link>
        </>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Version</th>
                <th>Based on</th>
                <th>Updated</th>
                <th>Status</th>
                <th>
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {drafts.data.map((d) => (
                <tr key={d.id}>
                  <td>
                    <Link to={draftPath(d.id)}>{d.name}</Link>
                  </td>
                  <td>{d.version}</td>
                  <td>{d.base ? `${d.base.name} ${d.base.version}` : '—'}</td>
                  <td>{fmtTime(d.updated_at)}</td>
                  <td>
                    <PublishChip state={publishState(d)} />
                  </td>
                  <td>
                    <button
                      type="button"
                      className="danger"
                      aria-label={`Delete draft ${d.name} ${d.version}`}
                      disabled={remove.isPending && remove.variables === d.id}
                      onClick={() => setDeleting(d)}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {deleting ? (
        <ConfirmDialog
          title="Delete draft"
          body={<DeleteDraftText draft={deleting} />}
          confirmLabel="Delete"
          danger
          onConfirm={() => confirmDelete(deleting)}
          onCancel={() => setDeleting(null)}
        />
      ) : null}
    </section>
  );
}

/** What deleting a draft removes (the list and the editor ask the same). */
export function DeleteDraftText({ draft }: { draft: DraftInfo }) {
  return (
    <p>
      Delete the draft{' '}
      <strong>
        {draft.name} {draft.version}
      </strong>{' '}
      with its files and validations? Published versions are not affected.
    </p>
  );
}
