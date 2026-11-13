// Build-time configuration (spec 2): the API base URL, nothing else.
export const DEFAULT_API_BASE_URL = '/api/v1';

/** The absolute API base: VITE_API_BASE_URL, resolved against the page's origin. */
export function apiBaseUrl(
  configured: string | undefined = import.meta.env.VITE_API_BASE_URL as string | undefined,
  origin: string = window.location.origin,
): string {
  const base = configured?.trim() || DEFAULT_API_BASE_URL;
  return new URL(base, origin).toString().replace(/\/+$/, '');
}
