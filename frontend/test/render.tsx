// Mounting for hook and screen tests: the real providers and routes over a FakeAnalysisService.
import type { QueryClient } from '@tanstack/react-query';
import { render, renderHook } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { createMemoryRouter } from 'react-router';

import { App } from '../src/app/App';
import { routes } from '../src/app/routes';
import { StateProvider } from '../src/state/context';
import { createQueryClient } from '../src/state/query-client';
import type { FakeAnalysisService } from './fake-service';

export const BASE_URL = 'http://service.test/api/v1';

/** The app at `path`, as the browser would show it. */
export function renderApp(fake: FakeAnalysisService, path: string) {
  const queryClient = createQueryClient();
  const router = createMemoryRouter(routes(BASE_URL), { initialEntries: [path] });
  const user = userEvent.setup();
  const view = render(<App service={fake} queryClient={queryClient} router={router} />);
  return { ...view, router, queryClient, user };
}

/** A hook inside the state providers. */
export function renderWithState<P, R>(
  fake: FakeAnalysisService,
  hook: (props: P) => R,
  options: { initialProps?: P; queryClient?: QueryClient } = {},
) {
  const queryClient = options.queryClient ?? createQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <StateProvider service={fake} queryClient={queryClient}>
      {children}
    </StateProvider>
  );
  const view = renderHook(hook, { wrapper, initialProps: options.initialProps });
  return { ...view, queryClient };
}
