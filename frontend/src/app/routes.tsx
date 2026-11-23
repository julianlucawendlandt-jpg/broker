// The routes of spec 7.1 and builder spec 7.1. Every screen has its own error boundary, so the
// header stays usable. The adapter builder's screens load lazily: the dataset and run screens
// never download the editor (builder spec 3, SB-05). The Plan page (/plan) loads lazily too.
import { Navigate, type RouteObject } from 'react-router';

import { AddDataset } from '../screens/AddDataset';
import { NotFound } from '../screens/common';
import { DatasetDetail } from '../screens/DatasetDetail';
import { DatasetList } from '../screens/DatasetList';
import { RouteError } from '../screens/RouteError';
import { RunView } from '../screens/run/RunView';
import { RunSetup } from '../screens/RunSetup';
import { Layout } from './Layout';

export function routes(baseUrl: string): RouteObject[] {
  return [
    {
      element: <Layout baseUrl={baseUrl} />,
      children: [
        {
          errorElement: <RouteError />,
          children: [
            { index: true, element: <Navigate to="/datasets" replace /> },
            { path: 'datasets', element: <DatasetList /> },
            { path: 'datasets/new', element: <AddDataset /> },
            { path: 'datasets/:id', element: <DatasetDetail /> },
            { path: 'datasets/:id/run', element: <RunSetup /> },
            { path: 'runs/:id', element: <RunView /> },
            {
              path: 'adapters',
              lazy: async () => ({
                Component: (await import('../screens/adapters/AdapterList')).AdapterList,
              }),
            },
            {
              path: 'adapters/new',
              lazy: async () => ({
                Component: (await import('../screens/adapters/NewDraft')).NewDraft,
              }),
            },
            {
              path: 'adapters/:name',
              lazy: async () => ({
                Component: (await import('../screens/adapters/AdapterDetail')).AdapterDetail,
              }),
            },
            {
              path: 'drafts/:id',
              lazy: async () => ({
                Component: (await import('../screens/builder/DraftEditor')).DraftEditor,
              }),
            },
            {
              path: 'plan',
              lazy: async () => ({
                Component: (await import('../screens/plan/PlanPage')).PlanPage,
              }),
            },
            { path: '*', element: <NotFound /> },
          ],
        },
      ],
    },
  ];
}
