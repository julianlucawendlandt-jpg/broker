import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ERROR_WINDOW_MS,
  openJobEvents,
  openRunEvents,
  type EventSourceLike,
} from '../../src/api/events';
import { HttpAnalysisService } from '../../src/api/http-service';
import type { JobEvent, RunEvent } from '../../src/api/service';
import { builder, crashedLog } from '../tiny-builder';
import { tiny } from '../tiny-ribo';

/** A stand-in for the browser's EventSource that a test drives by hand. */
class MockEventSource implements EventSourceLike {
  static opened: MockEventSource[] = [];
  readyState = 1;
  onerror: ((e: Event) => void) | null = null;
  closed = false;
  private readonly listeners = new Map<string, ((e: MessageEvent<string>) => void)[]>();

  constructor(readonly url: string) {
    MockEventSource.opened.push(this);
  }

  addEventListener(type: string, listener: (e: MessageEvent<string>) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  close(): void {
    this.closed = true;
    this.readyState = 2;
  }

  send(e: { id: number; type: string; data: unknown }): void {
    const message = new MessageEvent<string>(e.type, {
      data: typeof e.data === 'string' ? e.data : JSON.stringify(e.data),
      lastEventId: String(e.id),
    });
    for (const listener of this.listeners.get(e.type) ?? []) listener(message);
  }

  fail(readyState = 0): void {
    this.readyState = readyState;
    this.onerror?.(new Event('error'));
  }
}

const open = (url: string) => new MockEventSource(url);

function subscribe(afterId?: number) {
  const events: RunEvent[] = [];
  const closed: string[] = [];
  const sub = openRunEvents(
    'http://s/api/v1/runs/r/events',
    (e) => events.push(e),
    (reason) => closed.push(reason),
    afterId,
    open,
  );
  const source = MockEventSource.opened.at(-1);
  if (source === undefined) throw new Error('no source opened');
  return { events, closed, sub, source };
}

afterEach(() => {
  MockEventSource.opened = [];
  vi.useRealTimers();
});

describe('CL-06 RunEventSource', () => {
  it('delivers the fixture log once, ids increasing, and ends after the terminal status', () => {
    const { events, closed, source } = subscribe();
    for (const e of tiny.events) {
      source.send(e);
      if (e.id === 7) source.send(e); // a replayed duplicate
    }
    expect(events.map((e) => e.id)).toEqual(tiny.events.map((e) => e.id));
    expect(events).toEqual(tiny.events);
    expect(closed).toEqual(['ENDED']);
    expect(source.closed).toBe(true);
    expect(source.url).toBe('http://s/api/v1/runs/r/events');
  });

  it('resumes with ?after= and drops what came before', () => {
    const { events, source } = subscribe(5);
    expect(source.url).toBe('http://s/api/v1/runs/r/events?after=5');
    for (const e of tiny.events.slice(0, 8)) source.send(e);
    expect(events.map((e) => e.id)).toEqual([6, 7, 8]);
  });

  it('six errors within 30 s end it with ERROR', () => {
    vi.useFakeTimers();
    const { closed, source } = subscribe();
    for (let i = 0; i < 5; i += 1) source.fail();
    expect(closed).toEqual([]);
    source.fail();
    expect(closed).toEqual(['ERROR']);
    expect(source.closed).toBe(true);
    source.fail();
    expect(closed).toEqual(['ERROR']);
  });

  it('errors spread over more than 30 s are tolerated', () => {
    vi.useFakeTimers();
    const { closed, source } = subscribe();
    for (let i = 0; i < 12; i += 1) {
      source.fail();
      vi.advanceTimersByTime(ERROR_WINDOW_MS / 4);
    }
    expect(closed).toEqual([]);
  });

  it('a connection the browser gave up on, or an unreadable event, ends it with ERROR', () => {
    const first = subscribe();
    first.source.fail(2);
    expect(first.closed).toEqual(['ERROR']);
    const second = subscribe();
    second.source.send({ id: 1, type: 'run.status', data: '{not json' });
    expect(second.closed).toEqual(['ERROR']);
    expect(second.events).toEqual([]);
  });

  it('close() stops delivery without calling onClosed', () => {
    const { events, closed, sub, source } = subscribe();
    sub.close();
    source.send(tiny.events[0] ?? { id: 1, type: 'run.status', data: {} });
    expect([events, closed, source.closed]).toEqual([[], [], true]);
  });

  it('HttpAnalysisService subscribes at the run events URL', () => {
    const http = new HttpAnalysisService('http://s/api/v1', undefined, open);
    const sub = http.subscribeRunEvents(
      'run 1',
      () => undefined,
      () => undefined,
      3,
    );
    expect(MockEventSource.opened[0]?.url).toBe('http://s/api/v1/runs/run%201/events?after=3');
    sub.close();
  });
});

function subscribeJob(afterId?: number) {
  const events: JobEvent[] = [];
  const closed: string[] = [];
  openJobEvents(
    'http://s/api/v1/jobs/j/events',
    (e) => events.push(e),
    (reason) => closed.push(reason),
    afterId,
    open,
  );
  const source = MockEventSource.opened.at(-1);
  if (source === undefined) throw new Error('no source opened');
  return { events, closed, source };
}

describe('JobEventSource', () => {
  it('JE-01 delivers the events of a passing job once, in order, and ends after its status', () => {
    const { events, closed, source } = subscribeJob();
    for (const e of builder.jobPassed) {
      source.send(e);
      source.send(e); // a replayed duplicate
    }
    expect(events).toEqual(builder.jobPassed);
    expect(new Set(events.map((e) => e.type))).toEqual(
      new Set(['job.status', 'stage.finished', 'check.finished']),
    );
    expect(closed).toEqual(['ENDED']);
    expect(source.closed).toBe(true);
  });

  it('JE-01 in a crashed job, job.error comes before job.status FAILED, which ends it', () => {
    const { events, closed, source } = subscribeJob();
    const log = crashedLog('WORKER_FAILED');
    for (const e of log) source.send(e);
    expect(events).toEqual(log);
    expect(events.map((e) => e.type).slice(-2)).toEqual(['job.error', 'job.status']);
    expect(closed).toEqual(['ENDED']);
  });

  it('JE-02 resumes with ?after= and drops what came before', () => {
    const { events, source } = subscribeJob(4);
    expect(source.url).toBe('http://s/api/v1/jobs/j/events?after=4');
    for (const e of builder.jobPassed.slice(0, 6)) source.send(e);
    expect(events.map((e) => e.id)).toEqual([5, 6]);
  });

  it('HttpAnalysisService subscribes at the job events URL', () => {
    const http = new HttpAnalysisService('http://s/api/v1', undefined, open);
    const sub = http.subscribeJobEvents(
      'job 1',
      () => undefined,
      () => undefined,
      2,
    );
    expect(MockEventSource.opened[0]?.url).toBe('http://s/api/v1/jobs/job%201/events?after=2');
    sub.close();
  });
});
