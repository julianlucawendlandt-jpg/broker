// The service instance and the query cache, provided once at the root (spec 6.1).
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { createContext, useContext, type ReactNode } from 'react';

import type { AnalysisService } from '../api/service';

const ServiceContext = createContext<AnalysisService | null>(null);

export function ServiceProvider({
  service,
  children,
}: {
  service: AnalysisService;
  children: ReactNode;
}) {
  return <ServiceContext.Provider value={service}>{children}</ServiceContext.Provider>;
}

/** The port given to ServiceProvider; throws outside of one. */
export function useService(): AnalysisService {
  const service = useContext(ServiceContext);
  if (service === null) throw new Error('useService needs a ServiceProvider above it');
  return service;
}

/** Everything the hooks need: the query cache and the port. */
export function StateProvider({
  service,
  queryClient,
  children,
}: {
  service: AnalysisService;
  queryClient: QueryClient;
  children: ReactNode;
}) {
  return (
    <QueryClientProvider client={queryClient}>
      <ServiceProvider service={service}>{children}</ServiceProvider>
    </QueryClientProvider>
  );
}
