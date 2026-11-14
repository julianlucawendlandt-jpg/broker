// An error shown where it happened, with the server's own problem lines (spec 7.8, 8). Takes an
// ApiError or a Problem DTO (a failed run's `error`): both have these fields. The adapter
// builder adds what to do about it and a link to where it is (builder spec 7.7, 8).
import { useState } from 'react';

import type { SourceLocation } from '../api/service';
import { copyText } from './clipboard';

export interface ProblemView {
  status: number;
  code: string;
  title: string;
  detail?: string | null;
  problems?: string[];
  location?: SourceLocation | null;
}

export interface ProblemPanelProps {
  error: ProblemView;
  /** What to do about it (builder problem codes). */
  hint?: string | null;
  /** Shows the location as a link that calls this. */
  onLocation?: (location: SourceLocation) => void;
}

/** "logic/features.star:23:12"; the line and column when known. */
export function locationText({ path, line, column }: SourceLocation): string {
  return [path, line, line === null ? null : column].filter((p) => p !== null).join(':');
}

/** The text Copy details puts on the clipboard. */
export function problemDetails(error: ProblemView): string {
  return [
    `${error.title} (${error.code}, HTTP ${error.status})`,
    ...(error.detail ? [error.detail] : []),
    ...(error.problems ?? []).map((p) => `- ${p}`),
  ].join('\n');
}

export function ProblemPanel({ error, hint = null, onLocation }: ProblemPanelProps) {
  const [copied, setCopied] = useState<boolean | null>(null);
  const problems = error.problems ?? [];
  const location = error.location ?? null;
  return (
    <section className="problem" role="alert">
      <h3>{error.title}</h3>
      {error.detail ? <p>{error.detail}</p> : null}
      {location !== null && onLocation !== undefined ? (
        <p>
          <button type="button" className="link mono" onClick={() => onLocation(location)}>
            {locationText(location)}
          </button>
        </p>
      ) : null}
      {problems.length > 0 ? (
        <ul>
          {problems.map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      ) : null}
      {hint ? <p className="hint">{hint}</p> : null}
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
