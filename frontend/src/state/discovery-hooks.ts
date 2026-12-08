// Feature discovery on a registered dataset (docs/DISCOVERY_SPEC_CHANGES.md; DS-24 in
// docs/DATA_SPEC_CHANGES.md): the modules, a dataset's runs, a run's review, a discovery job's
// progress and the learned set made from a run's selection.
import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useReducer, useState } from 'react';

import type { CreateLearnedSet, DiscoveryRequest, Job, JobEvent } from '../api/service';
import {
  applyJobEvent,
  beforeDiscoveryEvents,
  isJobTerminal,
  type JobProgress,
} from '../domain/jobProgress';
import { useService } from './context';
import { POLL_MS } from './hooks';
import { keys } from './keys';

/** The discovery modules the service offers; they change only with the service. */
export function useDiscoveryModules() {
  const service = useService();
  return useQuery({
    queryKey: keys.discoveryModules,
    queryFn: () => service.listDiscoveryModules(),
    staleTime: Infinity,
  });
}

/** The runs on the dataset's data, newest first. */
export function useDiscoveryRuns(datasetId: string) {
  const service = useService();
  return useQuery({
    queryKey: keys.discoveryRuns(datasetId),
    queryFn: () => service.listDiscoveryRuns(datasetId),
  });
}

/** A run's review (null: none chosen). */
export function useDiscoveryRun(runId: string | null) {
  const service = useService();
  return useQuery({
    queryKey: keys.discoveryRun(runId ?? ''),
    queryFn: runId === null ? skipToken : () => service.getDiscoveryRun(runId),
    staleTime: Infinity,
  });
}

/** A feature spec (null: none), as an adapter's default features name it. */
export function useFeatureSpec(name: string | null, version: string | null) {
  const service = useService();
  return useQuery({
    queryKey: keys.featureSpec(name ?? '', version),
    queryFn: name === null ? skipToken : () => service.getFeatureSpec(name, version),
  });
}

export function useStartDiscovery() {
  const service = useService();
  return useMutation({
    mutationFn: (request: DiscoveryRequest) => service.startDiscovery(request),
  });
}

export function useCreateLearnedSet(runId: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateLearnedSet) => service.createLearnedSet(runId, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.learnedSets }),
  });
}

interface Folded {
  jobId: string | null;
  progress: JobProgress;
}

function foldJob(state: Folded, { jobId, event }: { jobId: string; event: JobEvent }): Folded {
  const progress = state.jobId === jobId ? state.progress : beforeDiscoveryEvents();
  return { jobId, progress: applyJobEvent(progress, event) };
}

/**
 * The live progress of a discovery job on a dataset: its events are replayed from the start and
 * followed to the terminal status, which refreshes the dataset's runs. If the stream fails, the
 * job is polled every POLL_MS until it ended; its status and problem then come from the job.
 */
export function useDiscoveryJob(datasetId: string, jobId: string | null): JobProgress | null {
  const service = useService();
  const queryClient = useQueryClient();
  const [polled, setPolled] = useState<string | null>(null); // the job whose stream failed
  const polling = jobId !== null && polled === jobId;
  const [folded, dispatch] = useReducer(foldJob, {
    jobId: null,
    progress: beforeDiscoveryEvents(),
  });
  const job = useQuery({
    queryKey: keys.job(jobId ?? ''),
    queryFn: polling ? () => service.getJob(jobId) : skipToken,
    refetchInterval: (query) =>
      query.state.data !== undefined && isJobTerminal(query.state.data.status) ? false : POLL_MS,
  });
  const ended: Job | null =
    polling && job.data !== undefined && isJobTerminal(job.data.status) ? job.data : null;

  useEffect(() => {
    if (jobId === null || polling) return;
    const subscription = service.subscribeJobEvents(
      jobId,
      (event) => {
        dispatch({ jobId, event });
        if (event.type === 'job.status' && isJobTerminal(event.data.status)) {
          void queryClient.invalidateQueries({ queryKey: keys.discoveryRuns(datasetId) });
        }
      },
      (reason) => {
        if (reason === 'ERROR') setPolled(jobId);
      },
    );
    return () => subscription.close();
  }, [datasetId, jobId, polling, service, queryClient]);

  useEffect(() => {
    if (ended !== null) {
      void queryClient.invalidateQueries({ queryKey: keys.discoveryRuns(datasetId) });
    }
  }, [ended, datasetId, queryClient]);

  if (jobId === null) return null;
  const progress = folded.jobId === jobId ? folded.progress : beforeDiscoveryEvents();
  if (!polling) return progress;
  if (ended === null) return { ...progress, status: 'RUNNING' };
  return { ...progress, status: ended.status, error: ended.problem ?? progress.error };
}
