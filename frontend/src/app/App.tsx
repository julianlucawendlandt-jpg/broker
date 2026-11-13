// The composition root: the port, the query cache, toasts and the router (spec 3, 6.1).
import type { QueryClient } from '@tanstack/react-query';
import { RouterProvider, type createBrowserRouter } from 'react-router';

import type { AnalysisService } from '../api/service';
import { StateProvider } from '../state/context';
import { ToastProvider } from '../ui/Toast';

export interface AppProps {
  service: AnalysisService;
  queryClient: QueryClient;
  router: ReturnType<typeof createBrowserRouter>;
}

export function App({ service, queryClient, router }: AppProps) {
  return (
    <StateProvider service={service} queryClient={queryClient}>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </StateProvider>
  );
}
