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
