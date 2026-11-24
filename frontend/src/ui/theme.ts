// The colour scheme in effect: data-theme on <html> when set, else the OS setting.
import { useSyncExternalStore } from 'react';

import type { Theme } from './chart-theme';

const QUERY = '(prefers-color-scheme: dark)';

function current(): Theme {
  const forced = document.documentElement.dataset.theme;
  if (forced === 'light' || forced === 'dark') return forced;
  return window.matchMedia?.(QUERY).matches ? 'dark' : 'light';
}

function subscribe(onChange: () => void): () => void {
  const media = window.matchMedia?.(QUERY);
  media?.addEventListener('change', onChange);
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  return () => {
    media?.removeEventListener('change', onChange);
    observer.disconnect();
  };
}

/** Forces a scheme on <html> and remembers it (index.html reads it back before the first paint). */
export function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem('theme', theme);
  } catch {
    // Storage blocked: the choice holds for this visit only.
  }
}

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, current, () => 'light');
}
