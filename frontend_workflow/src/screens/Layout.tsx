import { NavLink, Outlet } from 'react-router';
import { LevelSwitch } from '../ui/level';

export function Layout() {
  return (
    <>
      <header className="topbar">
        <NavLink to="/" className="brand">
          <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
            <rect width="32" height="32" rx="7" fill="var(--brand)" />
            <circle cx="9" cy="16" r="3.5" fill="var(--brand-ink)" />
            <circle cx="23" cy="9" r="3.5" fill="var(--brand-ink)" />
            <circle cx="23" cy="23" r="3.5" fill="var(--accent)" />
            <path d="M12 15 L20 10 M12 17 L20 22" stroke="var(--brand-ink)" strokeWidth="2" />
          </svg>
          Workflow reliability
        </NavLink>
        <nav className="nav">
          <NavLink to="/" end>
            Workflows
          </NavLink>
          <NavLink to="/add">Add data</NavLink>
          <NavLink to="/guide">How to read results</NavLink>
        </nav>
        <span className="spacer" />
        <span className="muted small">Detail</span>
        <LevelSwitch />
      </header>
      <main>
        <Outlet />
      </main>
    </>
  );
}
