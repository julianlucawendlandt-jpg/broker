// The frame of every screen (spec 7.1, 8): header with the service status, the network banner.
import { NavLink, Outlet } from 'react-router';

import { useHealth, useRetryAll } from '../state/hooks';
import { ThemeToggle } from '../ui/ThemeToggle';

/** Four gel bands, one of them lit: a recovered signal. */
function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">
      <rect width="32" height="32" rx="6" className="brand-mark-plate" />
      <rect x="6" y="7" width="20" height="3" rx="1" className="brand-mark-band" />
      <rect x="6" y="13" width="13" height="3" rx="1" className="brand-mark-band dim" />
      <rect x="6" y="19" width="17" height="3" rx="1" className="brand-mark-lit" />
      <rect x="6" y="25" width="8" height="3" rx="1" className="brand-mark-band faint" />
    </svg>
  );
}

export function Layout({ baseUrl }: { baseUrl: string }) {
  const health = useHealth();
  const retry = useRetryAll();
  const down = health.isError;
  return (
    <>
      <header className="app-header">
        <NavLink className="brand" to="/datasets">
          <BrandMark />
          <span className="brand-name">
            Recoverability <em>analysis</em>
          </span>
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
        <ThemeToggle />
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
