// RunEventSource: a run's server-sent events with resume and de-duplication (spec 4.5).
import type { RunEvent, RunEventType, RunStatus, Subscription } from './service';

export const EVENT_TYPES: readonly RunEventType[] = [
  'run.status',
  'task.finished',
  'spec.finished',
  'run.error',
];
/** The statuses after which the API ends the stream (API spec 5.4). */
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

/**
 * Subscribe to the events of the stream at `url`. `onEvent` sees strictly increasing ids, each
 * at most once; events up to `afterId` are skipped (and not sent: `?after=` resumes the
 * stream). After a terminal `run.status` the source closes and `onClosed('ENDED')` is called;
 * after more than MAX_ERRORS errors within ERROR_WINDOW_MS, a connection the browser gave up,
 * or an unreadable event, `onClosed('ERROR')`. `close()` ends it without calling `onClosed`.
 */
export function openRunEvents(
  url: string,
  onEvent: (e: RunEvent) => void,
  onClosed: (reason: 'ENDED' | 'ERROR') => void,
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

  for (const type of EVENT_TYPES) {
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
      const event = { id, type, data } as RunEvent;
      onEvent(event);
      if (event.type === 'run.status' && ENDS_STREAM.has(event.data.status)) close('ENDED');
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
