// The hooks screens use to reach the server (spec 6.3). Components never call the query
// client or the service themselves (SB-02).
import {
  keepPreviousData,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import { useEffect, useMemo, useReducer, useState } from 'react';

import {
  isCode,
  type AnalysisSettings,
  type ApiError,
  type Run,
  type RunEvent,
  type RunStatus,
  type TableInfo,
  type TableName,
  type UploadFile,
} from '../api/service';
import {
  applyEvent,
  beforeEvents,
  isTerminal,
  syncWithRun,
  type RunProgress,
} from '../domain/progress';
import { stableJson } from '../domain/settings';
import { fetchAll } from '../domain/tables';
import { useService } from './context';
import { isDatasetView, isRunList, keys, type RunFilter } from './keys';
import { retryNetworkOnce } from './query-client';

export const PREVIEW_DEBOUNCE_MS = 400;
export const POLL_MS = 2000;
export const HEALTH_POLL_MS = 15_000;
const NOT_READY_RETRIES = 10; // a 409 RUN_NOT_FINISHED is retried, as "not ready yet"

function refreshRunViews(queryClient: QueryClient): Promise<unknown> {
  return Promise.all([
    queryClient.invalidateQueries({ predicate: (q) => isRunList(q.queryKey) }),
    queryClient.invalidateQueries({ predicate: (q) => isDatasetView(q.queryKey) }),
  ]);
}

// --- Service and datasets ---------------------------------------------------------------------

export function useHealth() {
  const service = useService();
  return useQuery({
    queryKey: keys.health,
    queryFn: () => service.health(),
    refetchInterval: HEALTH_POLL_MS,
  });
}

export function useAdapters() {
  const service = useService();
  return useQuery({
    queryKey: keys.adapters,
    queryFn: () => service.listAdapters(),
    staleTime: Infinity,
  });
}

export function useDatasets() {
  const service = useService();
  return useQuery({ queryKey: keys.datasets, queryFn: () => service.listDatasets() });
}

export function useDataset(id: string) {
  const service = useService();
  return useQuery({ queryKey: keys.dataset(id), queryFn: () => service.getDataset(id) });
}

export function useRegisterDataset() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (snapshotId: string) => service.registerDataset(snapshotId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.datasets, exact: true }),
  });
}

/** The committed snapshots: the stored data a dataset can be registered from. */
export function useSnapshots() {
  const service = useService();
  return useQuery({ queryKey: keys.snapshots, queryFn: () => service.listSnapshots() });
}

export function useDeleteSnapshot() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => service.deleteSnapshot(id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.snapshots, exact: true }),
  });
}

export interface UploadRequest {
  files: UploadFile[];
  onProgress?: (sent: number, total: number) => void;
}

export function useUploadDataset() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ files, onProgress }: UploadRequest) => service.uploadDataset(files, onProgress),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.datasets, exact: true }),
        queryClient.invalidateQueries({ queryKey: keys.snapshots, exact: true }),
      ]),
  });
}

export function useDeleteDataset() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => service.deleteDataset(id),
    onSuccess: (_, id) => {
      queryClient.removeQueries({ queryKey: keys.dataset(id) });
      queryClient.removeQueries({ queryKey: keys.runs({ dataset: id }), exact: true });
      return queryClient.invalidateQueries({ queryKey: keys.datasets, exact: true });
    },
    onError: () => refreshRunViews(queryClient),
  });
}

/**
 * The preview of the specs for `settings`, requested once the settings have not changed for
 * PREVIEW_DEBOUNCE_MS. `settling` is true while a change waits; while a new preview loads,
 * the last one stays (isPlaceholderData).
 */
export function useSpecPreview(datasetId: string, settings: AnalysisSettings, enabled: boolean) {
  const service = useService();
  const hash = stableJson(settings);
  const [settled, setSettled] = useState<string | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(hash), PREVIEW_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [hash]);
  const query = useQuery({
    queryKey: keys.preview(datasetId, settled ?? hash),
    queryFn:
      settled === null || !enabled
        ? skipToken
        : // `settled` is stableJson of the settings: parsing it gives them back.
          () => service.previewSpecs(datasetId, JSON.parse(settled) as AnalysisSettings),
    placeholderData: keepPreviousData,
  });
  return { query, settling: settled !== hash };
}

// --- Runs -------------------------------------------------------------------------------------

export function useRuns(filter: RunFilter = {}) {
  const service = useService();
  return useQuery({
    queryKey: keys.runs(filter),
    queryFn: () => service.listRuns(filter.dataset),
  });
}

export function useRun(id: string, poll = false) {
  const service = useService();
  return useQuery({
    queryKey: keys.run(id),
    queryFn: () => service.getRun(id),
    refetchInterval: (query) =>
      poll && !(query.state.data && isTerminal(query.state.data.status)) ? POLL_MS : false,
  });
}

export interface CreateRunRequest {
  datasetId: string;
  settings?: AnalysisSettings;
}

export function useCreateRun() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ datasetId, settings }: CreateRunRequest) =>
      service.createRun(datasetId, settings),
    onSuccess: (run) => {
      queryClient.setQueryData(keys.run(run.id), run);
      return refreshRunViews(queryClient);
    },
  });
}

export function useCancelRun() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => service.cancelRun(id),
    onSuccess: (run) => {
      queryClient.setQueryData(keys.run(run.id), run);
      return refreshRunViews(queryClient);
    },
    onError: (_, id) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.run(id), exact: true }),
        refreshRunViews(queryClient),
      ]),
  });
}

type Fold = { base: Run; event: RunEvent };

function fold(state: RunProgress | null, { base, event }: Fold): RunProgress {
  return applyEvent(state ?? beforeEvents(base), event);
}

/**
 * The live progress of a run. Once the run is loaded, its event log is replayed from the
 * start and followed until the terminal status, folding every event with applyEvent. Each
 * run.status is written into ['runs', id]; at the end the run and the run lists are refetched.
 * If the stream fails (onClosed ERROR), the run is polled every POLL_MS instead.
 */
export function useRunProgress(runId: string): RunProgress | undefined {
  const service = useService();
  const queryClient = useQueryClient();
  const [polling, setPolling] = useState(false);
  const run = useRun(runId, polling);
  const [folded, dispatch] = useReducer(fold, null);
  const loaded = run.data !== undefined;

  useEffect(() => {
    const base = queryClient.getQueryData<Run>(keys.run(runId));
    if (!loaded || polling || base === undefined) return;
    const subscription = service.subscribeRunEvents(
      runId,
      (event) => {
        dispatch({ base, event });
        if (event.type !== 'run.status') return;
        const status: RunStatus = event.data.status;
        queryClient.setQueryData<Run>(keys.run(runId), (old) => old && { ...old, status });
        if (isTerminal(status)) {
          void queryClient.invalidateQueries({ queryKey: keys.run(runId), exact: true });
          void refreshRunViews(queryClient);
        }
      },
      (reason) => {
        if (reason === 'ERROR') setPolling(true);
      },
    );
    return () => subscription.close();
  }, [runId, loaded, polling, service, queryClient]);

  return useMemo(() => {
    if (run.data === undefined) return undefined;
    const state = folded ?? beforeEvents(run.data);
    return polling ? syncWithRun(state, run.data) : state;
  }, [run.data, folded, polling]);
}

// --- Results (only once the run SUCCEEDED) ----------------------------------------------------

function resultOptions(status: RunStatus | undefined) {
  return {
    enabled: status === 'SUCCEEDED',
    staleTime: Infinity,
    retry: (failureCount: number, error: ApiError) =>
      isCode(error, 'RUN_NOT_FINISHED')
        ? failureCount < NOT_READY_RETRIES
        : retryNetworkOnce(failureCount, error),
  };
}

export function useVerdicts(runId: string, status: RunStatus | undefined) {
  const service = useService();
  return useQuery({
    queryKey: keys.verdicts(runId),
    queryFn: () => service.getVerdicts(runId),
    ...resultOptions(status),
  });
}

export function useTables(runId: string, status: RunStatus | undefined) {
  const service = useService();
  return useQuery({
    queryKey: keys.tables(runId),
    queryFn: () => service.listTables(runId),
    ...resultOptions(status),
  });
}

export function useTablePage(
  runId: string,
  status: RunStatus | undefined,
  name: TableName,
  offset: number,
  limit: number,
) {
  const service = useService();
  return useQuery({
    queryKey: keys.table(runId, name, offset, limit),
    queryFn: () => service.getTablePage(runId, name, offset, limit),
    placeholderData: keepPreviousData,
    ...resultOptions(status),
  });
}

/** Every row of a table as records (for charts); waits for its TableInfo. */
export function useTableAll(
  runId: string,
  status: RunStatus | undefined,
  name: TableName,
  info: TableInfo | undefined,
) {
  const service = useService();
  return useQuery({
    queryKey: keys.tableAll(runId, name),
    ...resultOptions(status),
    queryFn: info === undefined ? skipToken : () => fetchAll(service, runId, name, info),
  });
}

export function useRunRecord(runId: string, status: RunStatus | undefined) {
  const service = useService();
  return useQuery({
    queryKey: keys.record(runId),
    queryFn: () => service.getRunRecord(runId),
    ...resultOptions(status),
  });
}

/** The TSV link of a table (no request). */
export function useTableTsvUrl(runId: string, name: TableName): string {
  return useService().tableTsvUrl(runId, name);
}

/** Refetch every query on screen (the Retry of the "service not reachable" banner). */
export function useRetryAll(): () => void {
  const queryClient = useQueryClient();
  return () => void queryClient.refetchQueries({ type: 'active' });
}
