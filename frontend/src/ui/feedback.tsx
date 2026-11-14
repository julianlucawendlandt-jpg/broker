// Loading and progress indicators (spec 8): skeletons sized like the content, no full-screen
// spinners.
export function Skeleton({ height = '1.2rem', lines = 1 }: { height?: string; lines?: number }) {
  return (
    <div aria-busy="true" aria-label="Loading" className="cards">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className="skeleton" style={{ height }} />
      ))}
    </div>
  );
}

export function Spinner({ label = 'Refreshing' }: { label?: string }) {
  return <span className="spinner" role="status" aria-label={label} />;
}

/** A bar for a share in [0, 1]. */
export function ProgressBar({ value, label }: { value: number; label: string }) {
  const percent = Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div
      className="progress"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
    >
      <div style={{ width: `${percent}%` }} />
    </div>
  );
}

/** An upload's progress: the bar and the bytes sent so far. */
export function UploadProgress({ sent, total }: { sent: number; total: number }) {
  return (
    <div className="row">
      <ProgressBar value={total === 0 ? 1 : sent / total} label="Upload" />
      <small className="muted">
        {sent} / {total} bytes sent
      </small>
    </div>
  );
}
