// The Plan page's hooks (planning frontend spec 6): the presets, and the plan of the current
// inputs, requested as they change.
import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';

import { toApiError, type ApiError, type PlanRequestBody, type PlanResponse } from '../api/service';
import { stableJson } from '../domain/settings';
import { useService } from './context';
import { keys } from './keys';

export const PLAN_DEBOUNCE_MS = 400;

/** The presets, requested once per session. */
export function usePlanPresets() {
  const service = useService();
  return useQuery({
    queryKey: keys.planPresets,
    queryFn: () => service.listPlanPresets(),
    staleTime: Infinity,
  });
}

/** What the page shows: the newest answer and the body it answers. */
export interface PlanAnswer {
  /** The newest plan answered, and the body (as canonical JSON) it is the plan of. */
  response: PlanResponse | null;
  responseBody: PlanRequestBody | null;
  responseKey: string | null;
  /** The newest failure, and the body it was the answer to; null after a success. */
  error: ApiError | null;
  errorKey: string | null;
  /** The current body is neither answered nor failed yet (waiting or in flight). */
  updating: boolean;
  /** Send the current body again, even if it was the last one sent. */
  retry: () => void;
}

interface Answered {
  response: PlanResponse | null;
  responseBody: PlanRequestBody | null;
  responseKey: string | null;
  error: ApiError | null;
  errorKey: string | null;
}

const NOTHING: Answered = {
  response: null,
  responseBody: null,
  responseKey: null,
  error: null,
  errorKey: null,
};

/**
 * The plan of `body` (null while the browser's checks hold the request back), requested once the
 * body has not changed for PLAN_DEBOUNCE_MS (F-1, spec 6):
 * - a body equal to the last one sent (as canonical JSON) is not sent again;
 * - each request has its own AbortController and sequence number: a new request aborts the
 *   one before, and only the newest request's answer is applied (also when an aborted one
 *   answers late);
 * - `onAnswered` runs after each successful answer (the page writes its URL then).
 */
export function usePlan(
  body: PlanRequestBody | null,
  onAnswered?: (body: PlanRequestBody) => void,
): PlanAnswer {
  const service = useService();
  const key = body === null ? null : stableJson(body);
  const [answered, setAnswered] = useState<Answered>(NOTHING);
  const [attempt, setAttempt] = useState(0);
  const sent = useRef<{ key: string | null; seq: number; controller: AbortController | null }>({
    key: null,
    seq: 0,
    controller: null,
  });
  const onAnsweredRef = useRef(onAnswered);
  useEffect(() => {
    onAnsweredRef.current = onAnswered;
  }, [onAnswered]);

  useEffect(() => {
    if (key === null) return;
    const timer = setTimeout(() => {
      const last = sent.current;
      if (key === last.key) return;
      last.controller?.abort();
      const seq = last.seq + 1;
      const controller = new AbortController();
      sent.current = { key, seq, controller };
      // `key` is stableJson of the body: parsing it gives the body back.
      const request = JSON.parse(key) as PlanRequestBody;
      service.createPlan(request, controller.signal).then(
        (response) => {
          if (sent.current.seq !== seq) return;
          setAnswered((a) => ({
            ...a,
            response,
            responseBody: request,
            responseKey: key,
            error: null,
            errorKey: null,
          }));
          onAnsweredRef.current?.(request);
        },
        (error: unknown) => {
          if (sent.current.seq !== seq) return;
          sent.current.key = null; // a failed body may be sent again
          setAnswered((a) => ({ ...a, error: toApiError(error), errorKey: key }));
        },
      );
    }, PLAN_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [key, attempt, service]);

  // On unmount: abort what is in flight, and ignore its answer.
  useEffect(
    () => () => {
      const last = sent.current;
      last.controller?.abort();
      sent.current = { key: null, seq: last.seq + 1, controller: null };
    },
    [],
  );

  const retry = useCallback(() => {
    sent.current.key = null;
    setAnswered((a) => ({ ...a, errorKey: null })); // updating again until the new answer
    setAttempt((n) => n + 1);
  }, []);

  return {
    ...answered,
    updating: key !== null && key !== answered.responseKey && key !== answered.errorKey,
    retry,
  };
}
