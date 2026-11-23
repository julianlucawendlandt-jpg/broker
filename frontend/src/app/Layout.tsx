// The frame of every screen (spec 7.1, 8): header with the service status, the network banner.
import { NavLink, Outlet } from 'react-router';

import { useHealth, useRetryAll } from '../state/hooks';

export function Layout({ baseUrl }: { baseUrl: string }) {
  const health = useHealth();
  const retry = useRetryAll();
  const down = health.isError;
  return (
    <>
      <header className="app-header">
        <NavLink className="brand" to="/datasets">
          Recoverability analysis
        </NavLink>
        <nav>
          <NavLink to="/datasets" end>
            Datasets
          </NavLink>
          <NavLink to="/adapters" end>
            Adapters
          </NavLink>
          <NavLink to="/plan" end>
            Plan an experiment
          </NavLink>
        </nav>
        <span className="health" role="status">
          <span className={down ? 'dot down' : health.data ? 'dot ok' : 'dot'} aria-hidden="true" />
          {down
            ? 'Service not reachable'
            : health.data
              ? `API ${health.data.api_version} · core ${health.data.core_version} · data ${health.data.data_version}`
              : 'Connecting…'}
        </span>
      </header>
      <main>
        {down ? (
          <div className="banner down row spread" role="alert">
            <span>
              {health.error.code === 'NETWORK'
                ? `Service not reachable at ${baseUrl}`
                : `Service unhealthy: ${health.error.title}`}
            </span>
            <button type="button" onClick={retry}>
              Retry
            </button>
          </div>
        ) : null}
        <Outlet />
      </main>
    </>
  );
}
