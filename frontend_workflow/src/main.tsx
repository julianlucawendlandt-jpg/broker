import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, RouterProvider } from 'react-router';
import { Layout } from './screens/Layout';
import { Home } from './screens/Home';
import { AddData } from './screens/AddData';
import { Workflow } from './screens/Workflow';
import { Analysis } from './screens/Analysis';
import { Guide } from './screens/Guide';
import { LevelProvider } from './ui/level';
import './styles.css';

const queries = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});

const router = createBrowserRouter([
  {
    element: <Layout />,
    children: [
      { path: '/', element: <Home /> },
      { path: '/add', element: <AddData /> },
      { path: '/workflows/:id', element: <Workflow /> },
      { path: '/analyses/:runId', element: <Analysis /> },
      { path: '/guide', element: <Guide /> },
    ],
  },
]);

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queries}>
      <LevelProvider>
        <RouterProvider router={router} />
      </LevelProvider>
    </QueryClientProvider>
  </StrictMode>,
);
