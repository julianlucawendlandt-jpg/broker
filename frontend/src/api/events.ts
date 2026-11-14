// Server-sent event streams with resume and de-duplication (spec 4.5): a run's events and an
// adapter-builder job's events (builder spec 4.3) are the same kind of stream.
import type {
  JobEvent,
  JobEventType,
  OnClosed,
  RunEvent,
  RunEventType,
  RunStatus,
  Subscription,
} from './service';

export const EVENT_TYPES: readonly RunEventType[] = [
  'run.status',
  'task.finished',
  'spec.finished',
  'run.error',
];
export const JOB_EVENT_TYPES: readonly JobEventType[] = [
  'job.status',
  'stage.finished',
  'check.finished',
  'job.error',
];
/** The statuses after which the API ends a run's or a job's stream (API spec 5.4); a job's
 * statuses are a run's. */
const ENDS_STREAM: ReadonlySet<RunStatus> = new Set<RunStatus>([
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
]);
export const MAX_ERRORS = 5; // failed (re)connects tolerated ...
export const ERROR_WINDOW_MS = 30_000; // ... within this window

/** The part of the browser's EventSource used here (tests pass a mock). */
export interface EventSourceLike {
  readonly readyState: number;
  addEventListener(type: string, listener: (e: MessageEvent<string>) => void): void;
  onerror: ((e: Event) => void) | null;
  close(): void;
}
export type EventSourceFactory = (url: string) => EventSourceLike;

const CLOSED = 2; // EventSource.CLOSED: the browser will not reconnect

/** An event of a stream: its id, its name and the data whose schema the name fixes. */
interface StreamEvent {
  id: number;
  type: string;
  data: unknown;
}

/**
 * Subscribe to the events named `types` of the stream at `url`. `onEvent` sees strictly
 * increasing ids, each at most once; events up to `afterId` are skipped (and not sent:
 * `?after=` resumes the stream). After an event for which `isEnd` holds, the source closes and
 * `onClosed('ENDED')` is called; after more than MAX_ERRORS errors within ERROR_WINDOW_MS, a
 * connection the browser gave up, or an unreadable event, `onClosed('ERROR')`. `close()` ends
 * it without calling `onClosed`.
 */
export function openEventStream<E extends StreamEvent>(
  url: string,
  types: readonly E['type'][],
  isEnd: (e: E) => boolean,
  onEvent: (e: E) => void,
  onClosed: OnClosed,
  afterId = 0,
  open: EventSourceFactory = (u) => new EventSource(u),
): Subscription {
  let lastId = afterId;
  let closed = false;
  const errors: number[] = [];
  const source = open(afterId > 0 ? `${url}?after=${afterId}` : url);

  const close = (reason?: 'ENDED' | 'ERROR'): void => {
    if (closed) return;
    closed = true;
    source.close();
    if (reason) onClosed(reason);
  };

  for (const type of types) {
    source.addEventListener(type, (message) => {
      const id = Number(message.lastEventId);
      if (closed || !(id > lastId)) return;
      let data: unknown;
      try {
        data = JSON.parse(message.data);
      } catch {
        close('ERROR');
        return;
      }
      lastId = id;
      // The schema of `data` is fixed by the event name (the Event* schemas of the contract).
      const event = { id, type, data } as E;
      onEvent(event);
      if (isEnd(event)) close('ENDED');
    });
  }

  source.onerror = () => {
    if (closed) return;
    const now = Date.now();
    const cutoff = now - ERROR_WINDOW_MS;
    errors.push(now);
    while (errors[0] !== undefined && errors[0] <= cutoff) errors.shift();
    if (errors.length > MAX_ERRORS || source.readyState === CLOSED) close('ERROR');
  };

  return { close: () => close() };
}

/** A run's events (`/runs/{id}/events`), ending after the terminal `run.status`. */
export function openRunEvents(
  url: string,
  onEvent: (e: RunEvent) => void,
  onClosed: OnClosed,
  afterId = 0,
  open?: EventSourceFactory,
): Subscription {
  const isEnd = (e: RunEvent) => e.type === 'run.status' && ENDS_STREAM.has(e.data.status);
  return openEventStream(url, EVENT_TYPES, isEnd, onEvent, onClosed, afterId, open);
}

/** A builder job's events (`/jobs/{id}/events`), ending after the terminal `job.status`. */
export function openJobEvents(
  url: string,
  onEvent: (e: JobEvent) => void,
  onClosed: OnClosed,
  afterId = 0,
  open?: EventSourceFactory,
): Subscription {
  const isEnd = (e: JobEvent) => e.type === 'job.status' && ENDS_STREAM.has(e.data.status);
  return openEventStream(url, JOB_EVENT_TYPES, isEnd, onEvent, onClosed, afterId, open);
}
