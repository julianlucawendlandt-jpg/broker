// Parts every screen uses: the NotFound screen, a query's failure, times.
import { Link } from 'react-router';

import type { ApiError } from '../api/service';
import { ProblemPanel } from '../ui/ProblemPanel';

export function NotFound() {
  return (
    <section className="section">
      <h1>Not found</h1>
      <p>There is nothing at this address, or it was deleted.</p>
      <Link to="/datasets">Back to datasets</Link>
    </section>
  );
}

/** A failed load of a screen's main object: NotFound for a 404, else its problem. */
export function LoadFailure({ error }: { error: ApiError }) {
  return error.code === 'NOT_FOUND' ? <NotFound /> : <ProblemPanel error={error} />;
}

/** A 409 CONFLICT's toast: the server says what is in the way (builder spec 8). */
export function conflictText(error: ApiError): string {
  return error.detail ?? error.title;
}

/** The page of an adapter, at one version when given. */
export function adapterPath(name: string, version?: string): string {
  const page = `/adapters/${encodeURIComponent(name)}`;
  return version === undefined ? page : `${page}?version=${encodeURIComponent(version)}`;
}

/** The editor of a draft. */
export function draftPath(id: string): string {
  return `/drafts/${encodeURIComponent(id)}`;
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}
