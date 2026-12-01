// uploadDataset uses XMLHttpRequest, which Node lacks; a stand-in records what is sent and
// answers as the test says. (MSW's XHR interception cannot read jsdom's FormData.)
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpAnalysisService } from '../../src/api/http-service';
import { ApiError } from '../../src/api/service';
import { builder } from '../tiny-builder';
import { discovery } from '../tiny-discovery';
import { tiny } from '../tiny-ribo';

/** The fields of a ProgressEvent the upload reads (Node has no ProgressEvent). */
type Progress = Pick<ProgressEvent, 'lengthComputable' | 'loaded' | 'total'>;

class FakeXhr {
  static sent: FakeXhr[] = [];
  method = '';
  url = '';
  body: FormData | null = null;
  status = 0;
  responseText = '';
  upload: { onprogress: ((e: Progress) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;

  open(method: string, url: string): void {
    this.method = method;
    this.url = url;
  }

  send(body: FormData): void {
    this.body = body;
    FakeXhr.sent.push(this);
  }

  progress(loaded: number, total: number): void {
    this.upload.onprogress?.({ lengthComputable: true, loaded, total });
  }

  answer(status: number, body: unknown): void {
    this.status = status;
    this.responseText = typeof body === 'string' ? body : JSON.stringify(body);
    this.onload?.();
  }
}

const http = new HttpAnalysisService('http://service.test/api/v1');
const files = [
  { path: 'manifest.toml', file: new Blob(['[dataset]\n']) },
  { path: 'counts/r1.tsv', file: new Blob(['a\tb\n1\t2\n']) },
];

function lastSent(): FakeXhr {
  const xhr = FakeXhr.sent.at(-1);
  if (xhr === undefined) throw new Error('nothing was sent');
  return xhr;
}

beforeEach(() => vi.stubGlobal('XMLHttpRequest', FakeXhr));
afterEach(() => {
  FakeXhr.sent = [];
  vi.unstubAllGlobals();
});

describe('CL-05 uploadDataset', () => {
  it('sends one files part per file, named by its relative path, and reports progress', async () => {
    const progress: [number, number][] = [];
    const pending = http.uploadDataset(files, (sent, total) => progress.push([sent, total]));
    const xhr = lastSent();
    expect([xhr.method, xhr.url]).toEqual(['POST', 'http://service.test/api/v1/datasets/upload']);
    const parts = xhr.body?.getAll('files') ?? [];
    expect(parts.map((p) => (p instanceof File ? p.name : p))).toEqual([
      'manifest.toml',
      'counts/r1.tsv',
    ]);
    const wire = await new Response(xhr.body).text();
    expect(wire).toContain('name="files"; filename="counts/r1.tsv"');
    expect(wire).toContain('a\tb\n1\t2\n');

    xhr.progress(10, 40);
    xhr.answer(201, { ...tiny.dataset, label: 'uploaded' });
    expect((await pending).label).toBe('uploaded');
    expect(progress).toEqual([
      [10, 40],
      [40, 40],
    ]);
  });

  it('without progress events the final call uses the file sizes', async () => {
    const progress: [number, number][] = [];
    const pending = http.uploadDataset(files, (sent, total) => progress.push([sent, total]));
    lastSent().answer(201, tiny.dataset);
    await pending;
    expect(progress).toEqual([[18, 18]]);
  });

  it('a refused upload rejects with its Problem; a failed one with NETWORK', async () => {
    const refused = http.uploadDataset(files);
    lastSent().answer(413, {
      ...tiny.problemManifestInvalid,
      status: 413,
      code: 'UPLOAD_TOO_LARGE',
    });
    await expect(refused).rejects.toMatchObject({ status: 413, code: 'UPLOAD_TOO_LARGE' });

    const proxy = http.uploadDataset(files);
    lastSent().answer(502, '<html>bad gateway</html>');
    await expect(proxy).rejects.toMatchObject({
      code: 'HTTP_502',
      detail: '<html>bad gateway</html>',
    });

    const offline = http.uploadDataset(files);
    lastSent().onerror?.();
    const error = await offline.catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, code: 'NETWORK' });
  });
});

describe('CB-04 builder uploads', () => {
  it('uploadFixture sends one files part per relative path; progress ends at total', async () => {
    const progress: [number, number][] = [];
    const pending = http.uploadFixture('draft 1', files, (sent, total) =>
      progress.push([sent, total]),
    );
    const xhr = lastSent();
    expect([xhr.method, xhr.url]).toEqual([
      'POST',
      'http://service.test/api/v1/adapter-drafts/draft%201/fixture',
    ]);
    const parts = xhr.body?.getAll('files') ?? [];
    expect(parts.map((p) => (p instanceof File ? p.name : p))).toEqual([
      'manifest.toml',
      'counts/r1.tsv',
    ]);
    xhr.progress(10, 40);
    xhr.answer(200, builder.draft);
    expect(await pending).toEqual(builder.draft);
    expect(progress).toEqual([
      [10, 40],
      [40, 40],
    ]);
  });

  it('importAdapter sends the zip as one file part; a refusal rejects with its Problem', async () => {
    const zip = new Blob(['PK']);
    const pending = http.importAdapter(zip);
    const xhr = lastSent();
    expect([xhr.method, xhr.url]).toEqual(['POST', 'http://service.test/api/v1/adapters/import']);
    expect(xhr.body?.getAll('file')).toHaveLength(1);
    expect([...(xhr.body?.keys() ?? [])]).toEqual(['file']);
    xhr.answer(201, builder.draft);
    expect(await pending).toEqual(builder.draft);

    const refused = http.importAdapter(zip);
    lastSent().answer(422, { ...tiny.problemManifestInvalid, code: 'UPLOAD_INVALID' });
    await expect(refused).rejects.toMatchObject({ status: 422, code: 'UPLOAD_INVALID' });
  });
});

describe('DC-02 putDiscoveryData', () => {
  it('PUTs one files part per relative path; progress ends at total; a refusal rejects', async () => {
    const progress: [number, number][] = [];
    const pending = http.putDiscoveryData('draft 1', files, (sent, total) =>
      progress.push([sent, total]),
    );
    const xhr = lastSent();
    expect([xhr.method, xhr.url]).toEqual([
      'PUT',
      'http://service.test/api/v1/adapter-drafts/draft%201/discovery-data',
    ]);
    const parts = xhr.body?.getAll('files') ?? [];
    expect(parts.map((p) => (p instanceof File ? p.name : p))).toEqual([
      'manifest.toml',
      'counts/r1.tsv',
    ]);
    xhr.answer(200, discovery.draftData);
    expect(await pending).toEqual(discovery.draftData);
    expect(progress).toEqual([[18, 18]]);

    const refused = http.putDiscoveryData('draft 1', files);
    lastSent().answer(413, {
      ...tiny.problemManifestInvalid,
      status: 413,
      code: 'PAYLOAD_TOO_LARGE',
    });
    await expect(refused).rejects.toMatchObject({ status: 413, code: 'PAYLOAD_TOO_LARGE' });
  });
});
