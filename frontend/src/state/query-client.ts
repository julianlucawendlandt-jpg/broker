// The query cache's defaults (spec 6.1). Every query and mutation error is an ApiError.
import { QueryClient } from '@tanstack/react-query';

import type { ApiError } from '../api/service';

declare module '@tanstack/react-query' {
  interface Register {
    defaultError: ApiError;
  }
}

/** Retry once after a network failure (status 0); never after an answer the user must act on. */
export function retryNetworkOnce(failureCount: number, error: ApiError): boolean {
  return error.status === 0 && failureCount < 1;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { staleTime: 0, retry: retryNetworkOnce, refetchOnWindowFocus: true },
      mutations: { retry: false },
    },
  });
}
