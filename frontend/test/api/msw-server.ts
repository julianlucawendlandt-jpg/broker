// One MSW server per test file, serving the API from a fresh FakeAnalysisService per test.
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, beforeEach } from 'vitest';

import { HttpAnalysisService } from '../../src/api/http-service';
import { FakeAnalysisService } from '../fake-service';
import { BASE, handlers } from '../msw/handlers';

export interface Backend {
  fake: FakeAnalysisService;
  http: HttpAnalysisService;
  requests: string[]; // "METHOD /path?query", in order
}

/** `make` builds the fake each test starts from (default: TinyRibo). */
export function withMswBackend(make = () => FakeAnalysisService.tinyRibo()): Backend {
  const server = setupServer();
  const backend: Backend = {
    fake: make(),
    http: new HttpAnalysisService(BASE),
    requests: [],
  };
  beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
  beforeEach(() => {
    backend.fake = make();
    backend.http = new HttpAnalysisService(BASE);
    backend.requests = [];
    server.resetHandlers(...handlers(backend.fake));
  });
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url);
    backend.requests.push(`${request.method} ${url.pathname}${url.search}`);
  });
  afterEach(() => server.resetHandlers());
  afterAll(() => server.close());
  return backend;
}
