// An error shown where it happened, with the server's own problem lines (spec 7.8, 8). Takes an
// ApiError or a Problem DTO (a failed run's `error`): both have these fields.
import { useState } from 'react';

import { copyText } from './clipboard';

export interface ProblemView {
  status: number;
  code: string;
  title: string;
  detail?: string | null;
  problems?: string[];
}

/** The text Copy details puts on the clipboard. */
export function problemDetails(error: ProblemView): string {
  return [
    `${error.title} (${error.code}, HTTP ${error.status})`,
    ...(error.detail ? [error.detail] : []),
    ...(error.problems ?? []).map((p) => `- ${p}`),
  ].join('\n');
}

export function ProblemPanel({ error }: { error: ProblemView }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  const problems = error.problems ?? [];
  return (
    <section className="problem" role="alert">
      <h3>{error.title}</h3>
      {error.detail ? <p>{error.detail}</p> : null}
      {problems.length > 0 ? (
        <ul>
          {problems.map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      ) : null}
      <div className="row spread">
        <small className="mono muted">{error.code}</small>
        <span className="row">
          {copied === null ? null : (
            <small className="muted">{copied ? 'Copied' : 'Copy failed'}</small>
          )}
          <button
            type="button"
            onClick={() => void copyText(problemDetails(error)).then(setCopied)}
          >
            Copy details
          </button>
        </span>
      </div>
    </section>
  );
}
