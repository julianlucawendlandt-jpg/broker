// A JSON value as a collapsible tree (the run record, spec 7.7). Objects and arrays fold;
// the top level starts open.
function Leaf({ value }: { value: unknown }) {
  if (value === null) return <span className="muted">null</span>;
  if (typeof value === 'string') return <code>{JSON.stringify(value)}</code>;
  return (
    <code>
      {typeof value === 'number' || typeof value === 'boolean'
        ? String(value)
        : JSON.stringify(value)}
    </code>
  );
}

function Node({ name, value, open }: { name: string; value: unknown; open: boolean }) {
  if (value === null || typeof value !== 'object') {
    return (
      <li>
        <span className="muted">{name}: </span>
        <Leaf value={value} />
      </li>
    );
  }
  const entries = Array.isArray(value)
    ? value.map((v: unknown, i) => [String(i), v] as const)
    : Object.entries(value as Record<string, unknown>);
  const size = Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`;
  return (
    <li>
      <details open={open}>
        <summary>
          {name} <span className="muted">{size}</span>
        </summary>
        <ul>
          {entries.map(([k, v]) => (
            <Node key={k} name={k} value={v} open={false} />
          ))}
        </ul>
      </details>
    </li>
  );
}

export function JsonTree({ value, name = 'run' }: { value: unknown; name?: string }) {
  return (
    <div className="tree">
      <ul style={{ paddingLeft: 0 }}>
        <Node name={name} value={value} open />
      </ul>
    </div>
  );
}
