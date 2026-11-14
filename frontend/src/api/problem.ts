// The one error type of the port (spec section 4.3). Every rejection of an AnalysisService
// method is an ApiError: a server Problem, a network failure, or an unexpected body.
import type { Problem, SourceLocation } from './generated';

/** Codes the client adds to the server's Problem codes. */
export type ClientCode = 'NETWORK' | 'UNEXPECTED' | `HTTP_${number}`;
export type ErrorCode = Problem['code'] | ClientCode;

const DETAIL_CHARS = 200;

export class ApiError extends Error {
  readonly status: number; // 0 when no response arrived
  readonly code: ErrorCode;
  readonly title: string;
  readonly detail: string | null;
  readonly problems: string[];
  /** Where in a draft's files the problem lies (Starlark errors; builder spec BA-2). */
  readonly location: SourceLocation | null;

  constructor(fields: {
    status: number;
    code: ErrorCode;
    title: string;
    detail?: string | null;
    problems?: string[];
    location?: SourceLocation | null;
  }) {
    super(fields.detail ? `${fields.title}: ${fields.detail}` : fields.title);
    this.name = 'ApiError';
    this.status = fields.status;
    this.code = fields.code;
    this.title = fields.title;
    this.detail = fields.detail ?? null;
    this.problems = fields.problems ?? [];
    this.location = fields.location ?? null;
  }
}

function isProblem(x: unknown): x is Problem {
  if (typeof x !== 'object' || x === null) return false;
  const p = x as Record<string, unknown>;
  return typeof p.status === 'number' && typeof p.code === 'string' && typeof p.title === 'string';
}

/**
 * The ApiError for anything a request can fail with:
 * - an ApiError: itself;
 * - a Problem body: the same fields;
 * - a TypeError (fetch could not connect): status 0, code NETWORK;
 * - any other body (text or non-Problem JSON) with the response's `status`: code HTTP_<status>,
 *   detail = its first 200 characters;
 * - any other value without a status (a bug, a parse failure): status 0, code UNEXPECTED.
 */
export function toApiError(x: unknown, status?: number): ApiError {
  if (x instanceof ApiError) return x;
  if (isProblem(x)) {
    return new ApiError({
      status: x.status,
      code: x.code,
      title: x.title,
      detail: x.detail,
      problems: x.problems ?? [],
      location: x.location,
    });
  }
  if (x instanceof TypeError) {
    return new ApiError({
      status: 0,
      code: 'NETWORK',
      title: 'Service not reachable',
      detail: x.message,
    });
  }
  if (status !== undefined) {
    const body = typeof x === 'string' ? x : JSON.stringify(x);
    return new ApiError({
      status,
      code: `HTTP_${status}`,
      title: `HTTP error ${status}`,
      detail: body.slice(0, DETAIL_CHARS),
    });
  }
  const detail = x instanceof Error ? `${x.name}: ${x.message}` : String(x);
  return new ApiError({ status: 0, code: 'UNEXPECTED', title: 'Unexpected error', detail });
}

export function isCode(e: unknown, code: ErrorCode): e is ApiError {
  return e instanceof ApiError && e.code === code;
}
