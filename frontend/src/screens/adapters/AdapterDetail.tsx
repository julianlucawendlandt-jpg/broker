// /adapters/:name (builder spec 7.4): one version of an adapter (`?version=`, default the
// latest); a stored one can be exported, copied into a new version, or deleted.
import { useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router';

import type { AdapterInfo, HypothesisInfo } from '../../api/service';
import { compareVersions } from '../../domain/semver';
import { formatValue } from '../../domain/settings';
import {
  useAdapterExportUrl,
  useAdapterVersions,
  useDeleteAdapter,
} from '../../state/builder-hooks';
import { useFeatureSpec } from '../../state/discovery-hooks';
import { KindChip } from '../../ui/chips';
import { ConfirmDialog } from '../../ui/ConfirmDialog';
import { Skeleton } from '../../ui/feedback';
import { HashText } from '../../ui/HashText';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { useToast } from '../../ui/Toast';
import { conflictText, fmtTime, LoadFailure, NotFound } from '../common';

export function AdapterDetail() {
  const name = useParams().name ?? '';
  const [params, setParams] = useSearchParams();
  const versions = useAdapterVersions(name);
  if (versions.isPending) return <Skeleton height="6rem" lines={3} />;
  if (versions.isError) return <LoadFailure error={versions.error} />;
  const newestFirst = [...versions.data].sort((a, b) => compareVersions(b.version, a.version));
  const requested = params.get('version');
  const adapter =
    requested === null ? newestFirst[0] : newestFirst.find((v) => v.version === requested);
  if (adapter === undefined) return <NotFound />;
  return (
    <>
      <div className="row spread">
        <h1>
          {adapter.name} <KindChip kind={adapter.kind} />
        </h1>
        {adapter.kind === 'stored' ? <StoredActions adapter={adapter} /> : null}
      </div>
      <section className="section">
        <dl className="facts">
          <dt>Name</dt>
          <dd>{adapter.name}</dd>
          <dt>Kind</dt>
          <dd>{adapter.kind}</dd>
          <dt>
            <label htmlFor="adapter-version">Version</label>
          </dt>
          <dd>
            <select
              id="adapter-version"
              value={adapter.version}
              onChange={(e) => setParams({ version: e.target.value })}
            >
              {newestFirst.map((v) => (
                <option key={v.version} value={v.version}>
                  {v.version}
                </option>
              ))}
            </select>
          </dd>
          <dt>Description</dt>
          <dd>{adapter.description ?? '—'}</dd>
          <dt>Unit</dt>
          <dd>{adapter.unit ?? '—'}</dd>
          <dt>Positions</dt>
          <dd>{adapter.positions ?? '—'}</dd>
          <dt>Published</dt>
          <dd>{fmtTime(adapter.published_at)}</dd>
          <dt>Definition hash</dt>
          <dd>{adapter.definition_hash ? <HashText value={adapter.definition_hash} /> : '—'}</dd>
        </dl>
      </section>
      <Typed title="Parameters" items={adapter.params} />
      <Typed title="Analysis settings" items={adapter.settings} />
      <Catalog adapter={adapter} />
    </>
  );
}

/** Parameters and settings: name, type and default. */
function Typed({
  title,
  items,
}: {
  title: string;
  items: readonly { name: string; type: string; default: unknown }[];
}) {
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>{title}</h2>
      {items.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Type</th>
                <th>Default</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.name}>
                  <td>{item.name}</td>
                  <td>
                    <code>{item.type}</code>
                  </td>
                  <td>{formatValue(item.default) || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/**
 * The catalog of the adapter's default features (DS-24: a feature spec holds the features and
 * catalog; the adapter only names its default).
 */
function Catalog({ adapter }: { adapter: AdapterInfo }) {
  const ref = adapter.default_features ?? null;
  const spec = useFeatureSpec(ref?.name ?? null, ref?.version ?? null);
  let body;
  if (ref === null) body = <p className="muted">{NO_DEFAULT_FEATURES}</p>;
  else if (spec.isPending) body = <Skeleton height="1.5rem" lines={2} />;
  else if (spec.isError) body = <ProblemPanel error={spec.error} />;
  else body = <CatalogTable catalog={spec.data.catalog} />;
  return (
    <section className="section">
      <h2 style={{ marginTop: 0 }}>Catalog</h2>
      {ref === null ? null : (
        <p className="muted">
          From the default features{' '}
          <code>
            {ref.name} {spec.data?.version ?? ref.version ?? ''}
          </code>
          .
        </p>
      )}
      {body}
    </section>
  );
}

export const NO_DEFAULT_FEATURES =
  'This adapter names no default features: a dataset of it names its feature spec.';

function CatalogTable({ catalog }: { catalog: readonly HypothesisInfo[] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Components</th>
            <th>Description</th>
          </tr>
        </thead>
        <tbody>
          {catalog.map((h) => (
            <tr key={h.name}>
              <td>{h.name}</td>
              <td>{h.components.join(', ')}</td>
              <td style={{ whiteSpace: 'normal' }}>{h.description}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StoredActions({ adapter }: { adapter: AdapterInfo }) {
  const { name, version } = adapter;
  const exportUrl = useAdapterExportUrl(name, version);
  const remove = useDeleteAdapter();
  const toast = useToast();
  const navigate = useNavigate();
  const [confirming, setConfirming] = useState(false);

  function confirmDelete() {
    setConfirming(false);
    remove.mutate(
      { name, version },
      {
        onSuccess: () => {
          toast(`Deleted ${name} ${version}`);
          void navigate('/adapters');
        },
        onError: (error) => (error.code === 'CONFLICT' ? toast(conflictText(error)) : undefined),
      },
    );
  }

  return (
    <div className="stack">
      <div className="row">
        <a className="button" href={exportUrl} download>
          Export zip
        </a>
        <Link className="button" to={`/adapters/new?base=${encodeURIComponent(name)}`}>
          New version
        </Link>
        <button
          type="button"
          className="danger"
          disabled={remove.isPending}
          onClick={() => setConfirming(true)}
        >
          Delete this version
        </button>
      </div>
      {remove.isError && remove.error.code !== 'CONFLICT' ? (
        <ProblemPanel error={remove.error} />
      ) : null}
      {confirming ? (
        <ConfirmDialog
          title="Delete adapter version"
          body={
            <p>
              Delete{' '}
              <strong>
                {name} {version}
              </strong>
              ? The service refuses while a registered dataset uses it.
            </p>
          }
          confirmLabel="Delete"
          danger
          onConfirm={confirmDelete}
          onCancel={() => setConfirming(false)}
        />
      ) : null}
    </div>
  );
}
