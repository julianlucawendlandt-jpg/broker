// Small shared pieces: terms with explanations, outcome chips, marker patterns, the gain
// interval, errors.
import type { ReactNode } from 'react';
import { ApiError } from '../api/client';
import { OUTCOME_TITLE, likelihoodGain, type Outcome } from '../domain/findings';
import { GLOSSARY } from '../domain/glossary';
import type { Marker, Token } from '../domain/markers';
import { useAtLeast } from './level';

/** A term with its explanation on hover or focus; the exact definition from Detailed on. */
export function Term({ id, children }: { id: keyof typeof GLOSSARY; children?: ReactNode }) {
  const t = GLOSSARY[id];
  const exact = useAtLeast('detailed');
  if (!t) return <>{children}</>;
  return (
    <span className="term" tabIndex={0}>
      {children ?? t.term}
      <span className="tip" role="tooltip">
        {t.plain}
        {exact && t.exact ? (
          <>
            <br />
            <br />
            <em>{t.exact}</em>
          </>
        ) : null}
      </span>
    </span>
  );
}

export function OutcomeChip({ outcome }: { outcome: Outcome }) {
  return <span className={`chip o-${outcome}`}>{OUTCOME_TITLE[outcome]}</span>;
}

function Tok({ t }: { t: Token }) {
  if (t.kind === 'absent')
    return (
      <span className="tok absent" title="This step did not record the field">
        –
      </span>
    );
  if (t.kind === 'text')
    return (
      <span className="tok text" title={t.note}>
        {t.note}
      </span>
    );
  return <span className="tok">{t.raw}</span>;
}

function Seq({ tokens }: { tokens: Token[] }) {
  return (
    <>
      {tokens.map((t, i) => (
        <span key={i} className="pattern">
          {i > 0 ? <span className="arrow">→</span> : null}
          <Tok t={t} />
        </span>
      ))}
    </>
  );
}

/** A marker as a person reads it: the subject, and a step pattern drawn as a sequence. */
export function MarkerView({ marker }: { marker: Marker }) {
  return (
    <span className="pattern">
      <span>{marker.subject}</span>
      {marker.sequence ? (
        <>
          <span className="arrow">:</span>
          <Seq tokens={marker.sequence} />
        </>
      ) : null}
      {marker.then ? (
        <>
          <span className="arrow">:</span>
          <Seq tokens={marker.then.first} />
          <span className="gap">… {marker.then.gap} steps later …</span>
          <Seq tokens={marker.then.second} />
        </>
      ) : null}
      {marker.suffix ? <span className="muted small">#{marker.suffix}</span> : null}
    </span>
  );
}

/**
 * The prediction improvement with its 95 % range, on a shared scale: zero marked, the range as
 * a bar, the estimate as a dot. `max` is the largest value on the scale (shared by a list).
 */
export function GainBar({
  gain,
  low,
  high,
  max,
}: {
  gain: number | null;
  low: number | null;
  high: number | null;
  max: number;
}) {
  if (gain === null) return <span className="muted small">no estimate</span>;
  const W = 220;
  const H = 30;
  const min = -max * 0.25;
  const x = (v: number) => ((Math.max(min, Math.min(max, v)) - min) / (max - min)) * W;
  const lo = low ?? gain;
  const hi = high ?? gain;
  const crosses = lo <= 0;
  const color = crosses ? 'var(--open)' : 'var(--ok)';
  const label = `${(likelihoodGain(gain) * 100).toFixed(1)} %`;
  return (
    <svg
      width={W}
      height={H}
      role="img"
      aria-label={`Prediction improvement ${label}, range ${(likelihoodGain(lo) * 100).toFixed(1)} % to ${(likelihoodGain(hi) * 100).toFixed(1)} %`}
    >
      <line x1={x(0)} x2={x(0)} y1={2} y2={H - 10} stroke="var(--line-strong)" strokeWidth={1} />
      <line x1={0} x2={W} y1={12} y2={12} stroke="var(--line)" strokeWidth={1} />
      <rect
        x={x(lo)}
        y={8}
        width={Math.max(2, x(hi) - x(lo))}
        height={8}
        rx={4}
        fill={color}
        opacity={0.35}
      />
      <circle cx={x(gain)} cy={12} r={5} fill={color} stroke="var(--panel)" strokeWidth={2} />
      <text x={x(0)} y={H - 1} fontSize={9} textAnchor="middle" fill="var(--ink-3)">
        0
      </text>
      <text x={W} y={H - 1} fontSize={9} textAnchor="end" fill="var(--ink-3)">
        {label}
      </text>
    </svg>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error instanceof ApiError ? error : null;
  return (
    <div className="error" role="alert">
      <strong>{e ? e.message : String(error)}</strong>
      {e && e.problems.length ? (
        <ul>
          {e.problems.map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function when(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString() : '–';
}

export function duration(from?: string | null, to?: string | null): string {
  if (!from) return '–';
  const ms = (to ? new Date(to) : new Date()).getTime() - new Date(from).getTime();
  const m = Math.floor(ms / 60000);
  const s = Math.round((ms % 60000) / 1000);
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : m ? `${m} min ${s} s` : `${s} s`;
}
