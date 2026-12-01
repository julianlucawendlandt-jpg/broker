// /datasets (spec 7.2): every registered dataset; a row opens it.
import { useState } from 'react';
import { Link, useNavigate } from 'react-router';

import type { ApiError, Dataset } from '../api/service';
import { useDatasets, useDeleteDataset } from '../state/hooks';
import { StatusChip } from '../ui/chips';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { Skeleton, Spinner } from '../ui/feedback';
import { ProblemPanel } from '../ui/ProblemPanel';
import { useToast } from '../ui/Toast';
import { fmtTime } from './common';

export const STILL_ACTIVE = 'A run of this dataset is still active.';

export function DatasetList() {
  const datasets = useDatasets();
  const remove = useDeleteDataset();
  const toast = useToast();
  const navigate = useNavigate();
  const [deleting, setDeleting] = useState<Dataset | null>(null);
  const [failure, setFailure] = useState<ApiError | null>(null);

  function confirmDelete(ds: Dataset) {
    setDeleting(null);
    setFailure(null);
    remove.mutate(ds.id, {
      onError: (error) => (error.code === 'CONFLICT' ? toast(STILL_ACTIVE) : setFailure(error)),
    });
  }

  return (
    <>
      <div className="row spread">
        <h1>Datasets {datasets.isFetching && datasets.data ? <Spinner /> : null}</h1>
        <Link className="button primary" to="/datasets/new">
          Add dataset
        </Link>
      </div>
      {failure ? <ProblemPanel error={failure} /> : null}
      {datasets.isPending ? (
        <Skeleton height="2rem" lines={3} />
      ) : datasets.isError ? (
        <ProblemPanel error={datasets.error} />
      ) : datasets.data.length === 0 ? (
        <section className="section">
          <p>No datasets yet</p>
          <Link className="button primary" to="/datasets/new">
            Add dataset
          </Link>
        </section>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Dataset</th>
                <th>Adapter</th>
                <th className="num">Units kept / annotated</th>
                <th className="num">Replicates</th>
                <th>Created</th>
                <th className="num">Runs</th>
                <th>Latest run</th>
                <th>
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {datasets.data.map((ds) => (
                <tr
                  key={ds.id}
                  className="clickable"
                  onClick={() => void navigate(`/datasets/${encodeURIComponent(ds.id)}`)}
                >
                  <td>
                    <Link
                      to={`/datasets/${encodeURIComponent(ds.id)}`}
                      onClick={(e) => e.stopPropagation()}
                    >
                      {ds.dataset_id}
                    </Link>
                  </td>
                  <td>
                    {ds.adapter.name} {ds.adapter.version}
                  </td>
                  <td className="num">
                    {ds.qc.units_kept} / {ds.qc.units_annotated}
                  </td>
                  <td className="num">{ds.replicates.length}</td>
                  <td>{fmtTime(ds.created_at)}</td>
                  <td className="num">{ds.n_runs}</td>
                  <td>{ds.latest_run ? <StatusChip status={ds.latest_run.status} /> : '—'}</td>
                  <td>
                    <button
                      type="button"
                      className="danger"
                      aria-label={`Delete ${ds.dataset_id}`}
                      disabled={remove.isPending && remove.variables === ds.id}
                      onClick={(e) => {
                        e.stopPropagation();
                        setDeleting(ds);
                      }}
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
          title="Delete dataset"
          body={
            <p>
              Delete <strong>{deleting.dataset_id}</strong> ({deleting.id}) and all its runs? Its
              stored data stays: delete it under Add dataset, Stored data.
            </p>
          }
          confirmLabel="Delete"
          danger
          onConfirm={() => confirmDelete(deleting)}
          onCancel={() => setDeleting(null)}
        />
      ) : null}
    </>
  );
}
