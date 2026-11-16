// The adapter builder's hooks (builder spec 6.2). Every write returns the draft's new
// DraftInfo, which is written into the cache instead of being refetched.
import {
  skipToken,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';

import {
  isCode,
  toApiError,
  type AnalysisService,
  type ApiError,
  type ApplyDiscovery,
  type CreateDraft,
  type DiscoveryRequest,
  type DraftInfo,
  type FileContent,
  type JobEvent,
  type JobRef,
  type OnProgress,
  type RenameDraft,
  type UploadFile,
} from '../api/service';
import {
  bufferReducer,
  bufferStatus,
  EMPTY_BUFFER,
  needsSave,
  type Buffer,
  type BufferEvent,
  type BufferStatus,
} from '../domain/editorBuffer';
import {
  applyJobEvent,
  beforeDiscoveryEvents,
  beforeJobEvents,
  isJobTerminal,
  type JobProgress,
} from '../domain/jobProgress';
import { useService } from './context';
import { POLL_MS } from './hooks';
import { keys } from './keys';
import { retryNetworkOnce } from './query-client';

export const AUTOSAVE_MS = 800;
export const PREVIEW_UNITS = { min: 1, max: 200, initial: 20 } as const;

function storeDraft(queryClient: QueryClient, draft: DraftInfo): void {
  queryClient.setQueryData(keys.draft(draft.id), draft);
}

function refreshDrafts(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: keys.drafts, exact: true });
}

// --- Published adapters -----------------------------------------------------------------------

/** Every published version, each a full AdapterInfo (the adapter page needs nothing else). */
export function useAdapterVersions(name: string) {
  const service = useService();
  return useQuery({
    queryKey: keys.adapterVersions(name),
    queryFn: () => service.listAdapterVersions(name),
    staleTime: Infinity,
  });
}

export function useDeleteAdapter() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ name, version }: { name: string; version: string }) =>
      service.deleteAdapter(name, version),
    onSuccess: (_, { name }) => {
      queryClient.removeQueries({ queryKey: keys.adapter(name) });
      return queryClient.invalidateQueries({ queryKey: keys.adapters, exact: true });
    },
  });
}

/** The adapter link of the export zip (no request). */
export function useAdapterExportUrl(name: string, version: string): string {
  return useService().adapterExportUrl(name, version);
}

export function useImportAdapter() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ zip, onProgress }: { zip: Blob; onProgress?: OnProgress }) =>
      service.importAdapter(zip, onProgress),
    onSuccess: (draft) => {
      storeDraft(queryClient, draft);
      return refreshDrafts(queryClient);
    },
  });
}

// --- Drafts -----------------------------------------------------------------------------------

export function useDrafts() {
  const service = useService();
  return useQuery({ queryKey: keys.drafts, queryFn: () => service.listDrafts() });
}

export function useDraft(id: string) {
  const service = useService();
  return useQuery({ queryKey: keys.draft(id), queryFn: () => service.getDraft(id) });
}

/**
 * The draft as cached now, read when called: after a flush, the content hash of what was saved
 * (a handler's closure still holds the draft of its render).
 */
export function useLatestDraft(id: string): () => DraftInfo | undefined {
  const queryClient = useQueryClient();
  return useCallback(() => queryClient.getQueryData<DraftInfo>(keys.draft(id)), [queryClient, id]);
}

export function useCreateDraft() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: CreateDraft) => service.createDraft(request),
    onSuccess: (draft) => {
      storeDraft(queryClient, draft);
      return refreshDrafts(queryClient);
    },
  });
}

/** Rename the draft; the server rewrites adapter.yaml, so the cached texts are read again. */
export function useRenameDraft(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: RenameDraft) => service.renameDraft(id, request),
    onSuccess: (draft) => filesRewritten(queryClient, draft),
  });
}

export function useDeleteDraft() {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => service.deleteDraft(id),
    onSuccess: (_, id) => {
      queryClient.removeQueries({ queryKey: keys.draft(id) });
      return refreshDrafts(queryClient);
    },
    // A 409 means a validation runs: the draft names it (active_job).
    onError: (_, id) => queryClient.invalidateQueries({ queryKey: keys.draft(id), exact: true }),
  });
}

export function useUploadFixture(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ files, onProgress }: { files: UploadFile[]; onProgress?: OnProgress }) =>
      service.uploadFixture(id, files, onProgress),
    onSuccess: (draft) => storeDraft(queryClient, draft),
  });
}

/** Write a file (a new logic file is created with its first write). */
export function usePutDraftFile(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ path, text }: { path: string; text: string }) =>
      service.putDraftFile(id, path, text),
    onSuccess: (draft, { path, text }) => {
      queryClient.setQueryData(keys.draftFile(id, path), { path, text });
      storeDraft(queryClient, draft);
    },
  });
}

export function useDeleteDraftFile(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (path: string) => service.deleteDraftFile(id, path),
    onSuccess: (draft, path) => {
      queryClient.removeQueries({ queryKey: keys.draftFile(id, path), exact: true });
      storeDraft(queryClient, draft);
    },
  });
}

function fileQuery(service: AnalysisService, id: string, path: string) {
  return {
    queryKey: keys.draftFile(id, path),
    queryFn: () => service.getDraftFile(id, path),
    staleTime: Infinity, // an open file's buffer owns the text once it is read
  };
}

/** The files read so far, in the order asked for. */
function contents(results: readonly { data?: FileContent }[]): FileContent[] {
  return results.flatMap((r) => (r.data === undefined ? [] : [r.data]));
}

/** The saved texts of these files, each read once and kept current by the editor's saves. */
export function useDraftTexts(id: string, paths: readonly string[]): FileContent[] {
  const service = useService();
  return useQueries({
    queries: paths.map((path) => fileQuery(service, id, path)),
    combine: contents,
  });
}

// --- Autosave (builder spec 6.3) --------------------------------------------------------------

/** The buffer of the open file. Actions name their file; answers for another file are dropped. */
interface Slot {
  key: string;
  buffer: Buffer;
}

interface SlotAction {
  key: string;
  loaded: string | undefined; // the file's text as read, once it is
  event: BufferEvent;
}

function slotReducer(slot: Slot, { key, loaded, event }: SlotAction): Slot {
  const answer = event.type === 'SAVE_OK' || event.type === 'SAVE_FAILED';
  if (key !== slot.key && answer) return slot;
  return { key, buffer: bufferReducer(loadedBuffer(slot, key, loaded), event) };
}

/**
 * Whether the buffer takes the file's text as read: once it is first read, and again when the
 * server's text changed (discovery's apply or clear) while the buffer holds nothing unsaved.
 */
function takesLoaded(
  b: { saved: string | null; text: string },
  inflight: boolean,
  loaded: string | undefined,
): loaded is string {
  if (loaded === undefined) return false;
  return b.saved === null || (loaded !== b.saved && b.text === b.saved && !inflight);
}

/** The slot's buffer for `key`, with the file's text once it was read. */
function loadedBuffer(slot: Slot, key: string, loaded: string | undefined): Buffer {
  const own = slot.key === key ? slot.buffer : EMPTY_BUFFER;
  return takesLoaded(own, own.inflight !== null, loaded)
    ? bufferReducer(own, { type: 'LOADED', text: loaded })
    : own;
}

/** What the save logic must know at once, outside of rendering. */
interface Live {
  key: string;
  text: string;
  saved: string | null;
  inflight: Promise<void> | null;
  failed: string | null; // the text whose save failed: not retried until it changes
}

export interface EditorBuffer {
  text: string;
  status: BufferStatus;
  error: ApiError | null;
  /** Why the file could not be read. */
  loadError: ApiError | null;
  edit: (text: string) => void;
  /** Save now; resolves once the server has the text, rejects with the save's error. */
  flush: () => Promise<void>;
}

/**
 * The text of one draft file, saved AUTOSAVE_MS after the last edit. Saves never overlap: an
 * edit made during a save is saved after it. A save's DraftInfo goes into ['drafts', id]; a
 * failed save keeps the text and is tried again on the next edit or flush.
 */
export function useEditorBuffer(id: string, path: string): EditorBuffer {
  const service = useService();
  const queryClient = useQueryClient();
  const key = `${id}\n${path}`;
  const file = useQuery(fileQuery(service, id, path));
  const loaded = file.data?.text;
  const [slot, dispatch] = useReducer(slotReducer, { key, buffer: EMPTY_BUFFER });
  const buffer = loadedBuffer(slot, key, loaded);
  const live = useRef<Live>({ key, text: '', saved: null, inflight: null, failed: null });

  useEffect(() => {
    if (live.current.key !== key) {
      live.current = { key, text: '', saved: null, inflight: null, failed: null };
    }
    const s = live.current;
    if (takesLoaded(s, s.inflight !== null, loaded)) {
      s.saved = loaded;
      s.text = loaded;
    }
  }, [key, loaded]);

  const save = useCallback((): Promise<void> => {
    const s = live.current;
    if (s.inflight !== null) return s.inflight;
    if (s.saved === null || s.text === s.saved) return Promise.resolve();
    const sent = s.text;
    const send = (event: BufferEvent) => dispatch({ key: s.key, loaded: undefined, event });
    send({ type: 'SAVE_STARTED' });
    const write = () => service.putDraftFile(id, path, sent);
    s.inflight = write()
      .catch((e: unknown) => {
        if (retryNetworkOnce(0, toApiError(e))) return write();
        throw e;
      })
      .then(
        (draft) => {
          storeDraft(queryClient, draft);
          queryClient.setQueryData(keys.draftFile(id, path), { path, text: sent });
          [s.saved, s.failed] = [sent, null];
          send({ type: 'SAVE_OK', sent });
        },
        (e: unknown) => {
          const error = toApiError(e);
          s.failed = sent;
          send({ type: 'SAVE_FAILED', error });
          throw error;
        },
      )
      .finally(() => {
        s.inflight = null;
      });
    return s.inflight;
  }, [id, path, service, queryClient]);

  const flush = useCallback(async (): Promise<void> => {
    for (;;) {
      const s = live.current;
      if (s.inflight !== null) await s.inflight.catch(() => undefined);
      else if (s.saved === null || s.text === s.saved) return;
      else await save();
    }
  }, [save]);

  const edit = useCallback(
    (text: string) => {
      live.current.text = text;
      dispatch({ key, loaded, event: { type: 'EDIT', text } });
    },
    [key, loaded],
  );

  const pending = needsSave(buffer);
  const { text } = buffer;
  useEffect(() => {
    if (!pending || live.current.failed === text) return;
    // A flush may fail this very text before the timer fires; a failed text waits for an edit.
    const timer = setTimeout(() => {
      if (live.current.failed !== live.current.text) void save().catch(() => undefined);
    }, AUTOSAVE_MS);
    return () => clearTimeout(timer);
  }, [pending, text, save]);

  return {
    text: buffer.text,
    status: bufferStatus(buffer),
    error: buffer.error,
    loadError: file.error,
    edit,
    flush,
  };
}

// --- Validation -------------------------------------------------------------------------------

export function useValidateDraft(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => service.validateDraft(id),
    onSuccess: (job) =>
      queryClient.setQueryData<DraftInfo>(keys.draft(id), (old) =>
        old === undefined ? old : { ...old, active_job: job },
      ),
    // A 409: a job runs already, and the refetched draft names it (active_job).
    onError: (error) =>
      isCode(error, 'CONFLICT')
        ? queryClient.invalidateQueries({ queryKey: keys.draft(id), exact: true })
        : undefined,
  });
}

type JobKind = JobRef['kind'];

/**
 * Once a job ended: the draft and the draft list, and a validation's report or a discovery's
 * state, runs and files (an auto-applied run rewrote adapter.yaml and learned/).
 */
function jobEnded(queryClient: QueryClient, draftId: string, kind: JobKind): Promise<unknown> {
  const own =
    kind === 'validate'
      ? [keys.validation(draftId)]
      : [keys.discovery(draftId), keys.draftFiles(draftId)];
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: keys.draft(draftId), exact: true }),
    ...own.map((queryKey) => queryClient.invalidateQueries({ queryKey })),
    refreshDrafts(queryClient),
  ]);
}

const before = (kind: JobKind) =>
  kind === 'discover' ? beforeDiscoveryEvents() : beforeJobEvents();

/** Whether the polled draft shows the job ended: its last validation, or no longer active. */
function endedIn(draft: DraftInfo | undefined, jobId: string, kind: JobKind): boolean {
  if (draft === undefined) return false;
  return kind === 'validate'
    ? draft.last_validation?.job_id === jobId
    : draft.active_job?.job_id !== jobId;
}

interface Folded {
  jobId: string | null;
  progress: JobProgress;
}

interface Folding {
  jobId: string;
  kind: JobKind;
  event: JobEvent;
}

function foldJob(state: Folded, { jobId, kind, event }: Folding): Folded {
  const progress = state.jobId === jobId ? state.progress : before(kind);
  return { jobId, progress: applyJobEvent(progress, event) };
}

/**
 * The live progress of a validation (or discovery) job, like useRunProgress: its events are
 * replayed from the start and followed to the terminal status, which refreshes what the job
 * changed. If the stream fails, the draft is polled every POLL_MS until it shows the job ended
 * (a validation: its last validation is this job's; a discovery: the job is no longer active);
 * the progress then reports the job SUCCEEDED (the report or the runs tell how it came out).
 */
export function useJobProgress(
  draftId: string,
  jobId: string | null,
  kind: JobKind = 'validate',
): JobProgress | null {
  const service = useService();
  const queryClient = useQueryClient();
  const [polled, setPolled] = useState<string | null>(null); // the job whose stream failed
  const polling = jobId !== null && polled === jobId;
  const [folded, dispatch] = useReducer(foldJob, { jobId: null, progress: before(kind) });
  const draft = useQuery({
    queryKey: keys.draft(draftId),
    queryFn: () => service.getDraft(draftId),
    refetchInterval: (query) =>
      polling && !endedIn(query.state.data, jobId, kind) ? POLL_MS : false,
  });
  const ended = polling && endedIn(draft.data, jobId, kind);

  useEffect(() => {
    if (jobId === null || polling) return;
    const subscription = service.subscribeJobEvents(
      jobId,
      (event) => {
        dispatch({ jobId, kind, event });
        if (event.type === 'job.status' && isJobTerminal(event.data.status)) {
          void jobEnded(queryClient, draftId, kind);
        }
      },
      (reason) => {
        if (reason === 'ERROR') setPolled(jobId);
      },
    );
    return () => subscription.close();
  }, [draftId, jobId, kind, polling, service, queryClient]);

  useEffect(() => {
    if (ended) void jobEnded(queryClient, draftId, kind);
  }, [ended, draftId, kind, queryClient]);

  if (jobId === null) return null;
  const progress = folded.jobId === jobId ? folded.progress : before(kind);
  if (!polling) return progress;
  return { ...progress, status: ended ? 'SUCCEEDED' : 'RUNNING' };
}

/** The draft's latest finished validation; null while it has none (the server's 409). */
export function useValidation(id: string) {
  const service = useService();
  return useQuery({
    queryKey: keys.validation(id),
    queryFn: async () => {
      try {
        return await service.getValidation(id);
      } catch (e) {
        if (isCode(e, 'CONFLICT')) return null;
        throw e;
      }
    },
    staleTime: Infinity,
  });
}

/** A feature's preview for the content `contentHash`, fetched only once `enabled`. */
export function useFeaturePreview(
  id: string,
  feature: string,
  nUnits: number,
  contentHash: string,
  enabled: boolean,
) {
  const service = useService();
  return useQuery({
    queryKey: keys.featurePreview(id, feature, nUnits, contentHash),
    queryFn: enabled ? () => service.previewFeature(id, feature, nUnits) : skipToken,
    staleTime: Infinity,
  });
}

export function usePublishDraft(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => service.publishDraft(id),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.adapters }), // the list, adapter, versions
        refreshDrafts(queryClient),
      ]),
    onError: (error) =>
      isCode(error, 'DRAFT_NOT_VALIDATED')
        ? queryClient.invalidateQueries({ queryKey: keys.draft(id), exact: true })
        : undefined,
  });
}

// --- Feature discovery (docs/DISCOVERY_SPEC_CHANGES.md) -----------------------------------------

/** The discovery modules the service offers; they change only with the service. */
export function useDiscoveryModules() {
  const service = useService();
  return useQuery({
    queryKey: keys.discoveryModules,
    queryFn: () => service.listDiscoveryModules(),
    staleTime: Infinity,
  });
}

/** The draft's discovery data, applied run and runs, for its content `contentHash`. */
export function useDiscovery(id: string, contentHash: string) {
  const service = useService();
  return useQuery({
    queryKey: keys.discoveryState(id, contentHash),
    queryFn: () => service.getDiscovery(id),
  });
}

/** A run's review (null: none chosen), for the draft's content `contentHash`. */
export function useDiscoveryRun(id: string, runId: string | null, contentHash: string) {
  const service = useService();
  return useQuery({
    queryKey: keys.discoveryRun(id, runId ?? '', contentHash),
    queryFn: runId === null ? skipToken : () => service.getDiscoveryRun(id, runId),
  });
}

/** After a discovery write: the draft, its discovery state and runs, and (apply, clear) its
 * files, which the open editor reloads when it holds nothing unsaved. */
/** The server rewrote the draft's files: their cached texts are read again (an open buffer
 * without unsaved text takes the new one). */
function filesRewritten(queryClient: QueryClient, draft: DraftInfo) {
  storeDraft(queryClient, draft);
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: keys.draftFiles(draft.id) }),
    refreshDrafts(queryClient),
  ]);
}

function discoveryChanged(queryClient: QueryClient, draft: DraftInfo, files: boolean) {
  storeDraft(queryClient, draft);
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: keys.discovery(draft.id) }),
    files ? filesRewritten(queryClient, draft) : refreshDrafts(queryClient),
  ]);
}

/** A 409 JOB_ACTIVE: a job runs, and the refetched draft names it (active_job). */
function onJobActive(queryClient: QueryClient, id: string) {
  return (error: ApiError) =>
    isCode(error, 'JOB_ACTIVE')
      ? queryClient.invalidateQueries({ queryKey: keys.draft(id), exact: true })
      : undefined;
}

export function useUploadDiscoveryData(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ files, onProgress }: { files: UploadFile[]; onProgress?: OnProgress }) =>
      service.putDiscoveryData(id, files, onProgress),
    onSuccess: (draft) => discoveryChanged(queryClient, draft, false),
    onError: onJobActive(queryClient, id),
  });
}

export function useDeleteDiscoveryData(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => service.deleteDiscoveryData(id),
    onSuccess: (draft) => discoveryChanged(queryClient, draft, false),
    onError: onJobActive(queryClient, id),
  });
}

export function useStartDiscovery(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: DiscoveryRequest) => service.startDiscovery(id, request),
    onSuccess: (job) =>
      queryClient.setQueryData<DraftInfo>(keys.draft(id), (old) =>
        old === undefined ? old : { ...old, active_job: job },
      ),
    onError: onJobActive(queryClient, id),
  });
}

export function useApplyDiscovery(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, body }: { runId: string; body: ApplyDiscovery }) =>
      service.applyDiscoveryRun(id, runId, body),
    onSuccess: (draft) => discoveryChanged(queryClient, draft, true),
    onError: onJobActive(queryClient, id),
  });
}

export function useClearDiscovery(id: string) {
  const service = useService();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => service.clearDiscovery(id),
    onSuccess: (draft) => discoveryChanged(queryClient, draft, true),
    onError: onJobActive(queryClient, id),
  });
}
