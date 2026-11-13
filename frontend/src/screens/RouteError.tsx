// The error boundary of every route (spec 8): the header stays usable.
import { isRouteErrorResponse, useRouteError } from 'react-router';

import { NotFound } from './common';

export function RouteError() {
  const error = useRouteError();
  if (isRouteErrorResponse(error) && error.status === 404) return <NotFound />;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <section className="section" role="alert">
      <h1>Something went wrong on this screen</h1>
      <p className="mono">{message}</p>
      <button type="button" onClick={() => window.location.reload()}>
        Reload
      </button>
    </section>
  );
}
