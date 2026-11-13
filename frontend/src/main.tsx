// The browser entry: the real service over HTTP, the browser router.
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter } from 'react-router';

import { HttpAnalysisService } from './api/http-service';
import { App } from './app/App';
import { apiBaseUrl } from './app/config';
import { routes } from './app/routes';
import './app/styles.css';
import { createQueryClient } from './state/query-client';

const baseUrl = apiBaseUrl();
const root = document.getElementById('root');
if (root === null) throw new Error('index.html has no #root element');

createRoot(root).render(
  <StrictMode>
    <App
      service={new HttpAnalysisService(baseUrl)}
      queryClient={createQueryClient()}
      router={createBrowserRouter(routes(baseUrl))}
    />
  </StrictMode>,
);
