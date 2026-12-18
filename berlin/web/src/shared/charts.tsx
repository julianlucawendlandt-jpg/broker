/** Hausgemachte SVG-Diagramme: wenige Formen, jede mit Legende, Tastaturbedienung und Tabellenansicht.
 *  Regeln, die hier eingebaut sind und von den Seiten nicht umgangen werden koennen:
 *  eine Achse je Diagramm, feste Farbreihenfolge, Farbe nie als einziger Traeger,
 *  Beschriftungen in Textfarbe, zurueckhaltendes Raster. */
import { useCallback, useId, useRef, useState, type ReactNode } from 'react';
import { useTween } from './motion';

/* ---------- Tooltip ---------- */

interface Tip {
  x: number;
  y: number;
  node: ReactNode;
}

function useTip() {
  const [tip, setTip] = useState<Tip | null>(null);
  const show = useCallback((e: { clientX: number; clientY: number } | DOMRect, node: ReactNode) => {
    const p = 'clientX' in e ? { x: e.clientX, y: e.clientY } : { x: e.left + e.width / 2, y: e.top };
    setTip({ x: p.x, y: p.y, node });
  }, []);
  const hide = useCallback(() => setTip(null), []);
  const el =
    tip === null ? null : (
      <div className="tooltip" style={{ left: Math.min(tip.x + 14, window.innerWidth - 300), top: Math.max(tip.y - 12, 8) }} role="presentation">
        {tip.node}
      </div>
    );
  return { show, hide, el };
}

/* ---------- Tastaturnavigation ueber die Marken eines Diagramms ---------- */

function useRoving(count: number, onMove: (i: number, rect: DOMRect | null) => void) {
  const ref = useRef<SVGSVGElement | null>(null);
  const [active, setActive] = useState(-1);

  const go = (i: number) => {
    const next = Math.max(0, Math.min(count - 1, i));
    setActive(next);
    const el = ref.current?.querySelector<SVGGraphicsElement>(`[data-mark="${next}"]`);
    onMove(next, el ? el.getBoundingClientRect() : null);
  };

  const onKeyDown = (e: React.KeyboardEvent<SVGSVGElement>) => {
    const k = e.key;
    if (k === 'ArrowRight' || k === 'ArrowDown') { e.preventDefault(); go(active + 1); }
    else if (k === 'ArrowLeft' || k === 'ArrowUp') { e.preventDefault(); go(active <= 0 ? 0 : active - 1); }
    else if (k === 'Home') { e.preventDefault(); go(0); }
    else if (k === 'End') { e.preventDefault(); go(count - 1); }
    else if (k === 'Escape') { setActive(-1); onMove(-1, null); }
  };

  return { ref, active, onKeyDown, onBlur: () => { setActive(-1); onMove(-1, null); } };
}

/* ---------- Gemeinsamer Rahmen ---------- */

export function Figure({
  caption,
  legend,
  children,
  table,
}: {
  caption?: ReactNode;
  legend?: { name: string; color: string; kind?: 'fill' | 'line' }[];
  children: ReactNode;
  table?: ReactNode;
}) {
  return (
    <figure className="figure">
      {legend && legend.length > 1 ? (
        <ul className="legend">
          {legend.map((l) => (
            <li key={l.name}>
              <span
                className={`swatch${l.kind === 'line' ? ' line' : ''}`}
                style={l.kind === 'line' ? { borderTopColor: l.color, width: '1.1rem' } : { background: l.color }}
                aria-hidden="true"
              />
              {l.name}
            </li>
          ))}
        </ul>
      ) : null}
      {children}
      {caption ? <figcaption>{caption}</figcaption> : null}
      {table}
    </figure>
  );
}

const C1 = 'var(--series-1)';
const C2 = 'var(--series-2)';
const C3 = 'var(--series-3)';
export const seriesColors = [C1, C2, C3];

/** Achsenschritte von 0 aufwaerts. Der oberste Schritt liegt immer auf oder ueber dem groessten Wert,
 *  damit keine Marke ueber den Zeichenbereich hinauslaeuft. */
const niceTicks = (max: number, count = 4): number[] => {
  if (!Number.isFinite(max) || max <= 0) return [0];
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
  const out: number[] = [];
  for (let v = 0; out.length < 40; v += step) {
    out.push(Number(v.toFixed(10)));
    if (v >= max - step * 1e-9) break;
  }
  return out;
};

/* ---------- Balken ---------- */

export interface BarDatum {
  label: string;
  value: number;
  /** hebt den Balken hervor - erhaelt eigene Farbe UND Schraffur, nie Farbe allein */
  mark?: boolean;
  tip?: ReactNode;
}

export function BarProfile({
  data,
  format,
  valueName,
  markName,
  baseName,
  caption,
  height = 240,
  everyNthLabel = 1,
  table,
}: {
  data: BarDatum[];
  format: (v: number) => string;
  valueName: string;
  markName?: string;
  baseName?: string;
  caption?: ReactNode;
  height?: number;
  everyNthLabel?: number;
  table?: ReactNode;
}) {
  const tip = useTip();
  const pid = useId().replace(/:/g, '');
  const W = 760;
  const H = height;
  const padL = 54;
  const padR = 10;
  const padB = 34;
  const padT = 12;
  const iw = W - padL - padR;
  const ih = H - padT - padB;
  const max = Math.max(...data.map((d) => d.value), 0);
  /** Die Achse richtet sich nach dem Zielwert, nur die Balken wachsen hinein. */
  const shown = useTween(data.map((d) => d.value));
  const ticks = niceTicks(max);
  const top = ticks[ticks.length - 1] ?? 1;
  /** Wenige Kategorien duerfen keine Balkenplatten erzeugen: Breite begrenzen und mittig setzen. */
  const bw = Math.min(iw / Math.max(data.length, 1), 76);
  const x0 = padL + (iw - bw * data.length) / 2;
  const y = (v: number) => padT + ih - (v / top) * ih;

  const tipFor = (d: BarDatum) => (
    <>
      <div className="tt-k">{d.label}</div>
      <b>{format(d.value)}</b> {valueName}
      {d.tip ? <div className="small muted">{d.tip}</div> : null}
    </>
  );

  const rov = useRoving(data.length, (i, rect) => {
    const d = data[i];
    if (i < 0 || !d || !rect) tip.hide();
    else tip.show(rect, tipFor(d));
  });

  const hasMarks = data.some((d) => d.mark);
  const legend = hasMarks
    ? [
        { name: baseName ?? valueName, color: C1 as string },
        { name: markName ?? 'hervorgehoben', color: C2 as string },
      ]
    : [];

  return (
    <Figure caption={caption} legend={legend} table={table}>
      <svg
        ref={rov.ref}
        className="chart"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        tabIndex={0}
        aria-label={`${valueName}: ${data.length} Balken. Mit den Pfeiltasten durch die Werte gehen.`}
        onKeyDown={rov.onKeyDown}
        onBlur={rov.onBlur}
      >
        <defs>
          <pattern id={`hatch-${pid}`} width="6" height="6" patternTransform="rotate(45)" patternUnits="userSpaceOnUse">
            <rect width="6" height="6" fill={C2} />
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--surface-1)" strokeWidth="2" strokeOpacity="0.45" />
          </pattern>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line className="grid-line" x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} />
            <text className="tick" x={padL - 8} y={y(t) + 4} textAnchor="end">
              {format(t)}
            </text>
          </g>
        ))}
        <line className="axis-line" x1={padL} x2={W - padR} y1={y(0)} y2={y(0)} />
        <g role="list">
          {data.map((d, i) => {
            const v = shown[i] ?? d.value;
            const h = Math.max(((v / top) * ih) | 0, v > 0 ? 2 : 0);
            const x = x0 + i * bw + 1;
            const w = Math.max(bw - 2, 1);
            return (
              <g key={d.label + i} role="listitem" aria-label={`${d.label}: ${format(d.value)} ${valueName}`}>
                <rect
                  data-mark={i}
                  x={x}
                  y={y(0) - h}
                  width={w}
                  height={h}
                  rx={Math.min(4, w / 2)}
                  fill={d.mark ? `url(#hatch-${pid})` : C1}
                  stroke={rov.active === i ? 'var(--ink)' : 'none'}
                  strokeWidth={rov.active === i ? 1.5 : 0}
                />
                <rect
                  className="hit"
                  x={x}
                  y={padT}
                  width={w}
                  height={ih}
                  onMouseMove={(e) => tip.show(e, tipFor(d))}
                  onMouseLeave={tip.hide}
                />
              </g>
            );
          })}
        </g>
        {data.map((d, i) =>
          i % everyNthLabel === 0 ? (
            <text key={`l${i}`} className="tick" x={x0 + i * bw + bw / 2} y={H - padB + 16} textAnchor="middle">
              {d.label}
            </text>
          ) : null,
        )}
      </svg>
      {tip.el}
    </Figure>
  );
}

/* ---------- Linien ueber die Zeit ---------- */

export interface LineSeries {
  name: string;
  points: { x: number; y: number }[];
}

export function LineChart({
  series,
  formatY,
  formatX = String,
  valueName,
  caption,
  height = 260,
  yFromZero = false,
  table,
}: {
  series: LineSeries[];
  formatY: (v: number) => string;
  formatX?: (v: number) => string;
  valueName: string;
  caption?: ReactNode;
  height?: number;
  yFromZero?: boolean;
  table?: ReactNode;
}) {
  const tip = useTip();
  const W = 760;
  const H = height;
  const padL = 58;
  const padR = 92;
  const padB = 34;
  const padT = 14;
  const iw = W - padL - padR;
  const ih = H - padT - padB;
  const all = series.flatMap((s) => s.points);
  const xs = all.map((p) => p.x);
  const ys = all.map((p) => p.y);
  const xMin = Math.min(...xs);
  const xMax = Math.max(...xs);
  const yMaxRaw = Math.max(...ys);
  const yMinRaw = yFromZero ? 0 : Math.min(...ys);
  const ticks = yFromZero ? niceTicks(yMaxRaw) : null;
  const yTop = ticks ? (ticks[ticks.length - 1] ?? yMaxRaw) : yMaxRaw + (yMaxRaw - yMinRaw) * 0.08;
  const yBot = ticks ? 0 : yMinRaw - (yMaxRaw - yMinRaw) * 0.08;
  const yVals = ticks ?? [yBot, yBot + (yTop - yBot) / 2, yTop];
  const x = (v: number) => padL + (xMax === xMin ? iw / 2 : ((v - xMin) / (xMax - xMin)) * iw);
  const y = (v: number) => padT + ih - ((v - yBot) / (yTop - yBot || 1)) * ih;

  const flat = series.flatMap((s, si) => s.points.map((p) => ({ ...p, si, name: s.name })));
  /** Beim Wechsel der Auswahl gleiten die Linien auf ihren neuen Stand, statt zu springen.
   *  Die Achse bleibt dabei stehen - sie richtet sich nach den Zielwerten. */
  const shownY = useTween(flat.map((p) => p.y));
  const offs: number[] = [];
  {
    let acc = 0;
    for (const s of series) {
      offs.push(acc);
      acc += s.points.length;
    }
  }
  const yAt = (si: number, i: number, fallback: number): number => shownY[(offs[si] ?? 0) + i] ?? fallback;

  /** Enden zweier Linien koennen zusammenfallen; dann werden die Namen untereinander gesetzt. */
  const labelY = new Map<number, number>();
  const ends = series
    .map((s, si) => {
      const last = s.points[s.points.length - 1];
      return last === undefined ? null : { si, y: y(last.y) };
    })
    .filter((e): e is { si: number; y: number } => e !== null)
    .sort((a, b) => a.y - b.y);
  let prevY = -Infinity;
  for (const e of ends) {
    const placed = e.y - prevY < 14 ? prevY + 14 : e.y;
    labelY.set(e.si, placed);
    prevY = placed;
  }
  const rov = useRoving(flat.length, (i, rect) => {
    const p = flat[i];
    if (i < 0 || !p || !rect) tip.hide();
    else
      tip.show(rect, (
        <>
          <div className="tt-k">
            {formatX(p.x)}
            {series.length > 1 ? ` · ${p.name}` : ''}
          </div>
          <b>{formatY(p.y)}</b> {valueName}
        </>
      ));
  });

  return (
    <Figure
      caption={caption}
      legend={series.map((s, i) => ({ name: s.name, color: seriesColors[i % 3] as string, kind: 'line' as const }))}
      table={table}
    >
      <svg
        ref={rov.ref}
        className="chart"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        tabIndex={0}
        aria-label={`${valueName} im Zeitverlauf. Mit den Pfeiltasten durch die Werte gehen.`}
        onKeyDown={rov.onKeyDown}
        onBlur={rov.onBlur}
      >
        {yVals.map((t) => (
          <g key={t}>
            <line className="grid-line" x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} />
            <text className="tick" x={padL - 8} y={y(t) + 4} textAnchor="end">
              {formatY(t)}
            </text>
          </g>
        ))}
        <line className="axis-line" x1={padL} x2={W - padR} y1={padT + ih} y2={padT + ih} />
        {series.map((s, si) => {
          const col = seriesColors[si % 3] as string;
          const d = s.points
            .map((p, i) => `${i === 0 ? 'M' : 'L'}${x(p.x).toFixed(1)},${y(yAt(si, i, p.y)).toFixed(1)}`)
            .join(' ');
          const last = s.points[s.points.length - 1];
          return (
            <g key={s.name}>
              <path d={d} fill="none" stroke={col} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
              {s.points.map((p, i) => (
                <circle
                  key={i}
                  data-mark={flat.findIndex((f) => f.si === si && f.x === p.x)}
                  cx={x(p.x)}
                  cy={y(yAt(si, i, p.y))}
                  r="4.5"
                  fill={col}
                  stroke="var(--surface-1)"
                  strokeWidth="2"
                />
              ))}
              {last ? (
                <text
                  className="label"
                  x={x(last.x) + 10}
                  y={(labelY.get(si) ?? y(last.y)) + 4}
                  style={{ fill: 'var(--ink)' }}
                >
                  {s.name}
                </text>
              ) : null}
            </g>
          );
        })}
        {series[0]?.points.map((p) => (
          <g key={`hx${p.x}`}>
            <text className="tick" x={x(p.x)} y={H - padB + 18} textAnchor="middle">
              {formatX(p.x)}
            </text>
            <rect
              className="hit"
              x={x(p.x) - iw / Math.max(series[0]!.points.length, 1) / 2}
              y={padT}
              width={iw / Math.max(series[0]!.points.length, 1)}
              height={ih}
              onMouseMove={(e) =>
                tip.show(e, (
                  <>
                    <div className="tt-k">{formatX(p.x)}</div>
                    {series.map((s, si) => {
                      const q = s.points.find((o) => o.x === p.x);
                      return q ? (
                        <div key={s.name}>
                          <span className="tt-k">{series.length > 1 ? `${s.name}: ` : ''}</span>
                          <b style={{ color: seriesColors[si % 3] }}>{formatY(q.y)}</b>
                        </div>
                      ) : null;
                    })}
                  </>
                ))
              }
              onMouseLeave={tip.hide}
            />
          </g>
        ))}
      </svg>
      {tip.el}
    </Figure>
  );
}

/* ---------- Streudiagramm ---------- */

export interface ScatterPoint {
  x: number;
  y: number;
  label: string;
  group?: string;
  /** hervorgehobener Punkt, zusaetzlich mit Ring und Beschriftung */
  pick?: boolean;
}

export function ScatterPlot({
  points,
  groups = [],
  formatX,
  formatY,
  xName,
  yName,
  caption,
  height = 300,
  table,
}: {
  points: ScatterPoint[];
  groups?: string[];
  formatX: (v: number) => string;
  formatY: (v: number) => string;
  xName: string;
  yName: string;
  caption?: ReactNode;
  height?: number;
  table?: ReactNode;
}) {
  const tip = useTip();
  const W = 760;
  const H = height;
  const padL = 58;
  const padR = 18;
  const padB = 46;
  const padT = 14;
  const iw = W - padL - padR;
  const ih = H - padT - padB;
  const xMax = Math.max(...points.map((p) => p.x));
  const yMax = Math.max(...points.map((p) => p.y));
  const xTicks = niceTicks(xMax, 4);
  const yTicks = niceTicks(yMax, 4);
  const xTop = xTicks[xTicks.length - 1] ?? 1;
  const yTop = yTicks[yTicks.length - 1] ?? 1;
  const x = (v: number) => padL + (v / xTop) * iw;
  const y = (v: number) => padT + ih - (v / yTop) * ih;
  const colorOf = (p: ScatterPoint) => seriesColors[Math.max(groups.indexOf(p.group ?? ''), 0) % 3] as string;

  const rov = useRoving(points.length, (i, rect) => {
    const p = points[i];
    if (i < 0 || !p || !rect) tip.hide();
    else
      tip.show(rect, (
        <>
          <div className="tt-k">{p.label}</div>
          <div>
            {xName}: <b>{formatX(p.x)}</b>
          </div>
          <div>
            {yName}: <b>{formatY(p.y)}</b>
          </div>
        </>
      ));
  });

  return (
    <Figure
      caption={caption}
      legend={groups.map((g, i) => ({ name: g, color: seriesColors[i % 3] as string }))}
      table={table}
    >
      <svg
        ref={rov.ref}
        className="chart"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        tabIndex={0}
        aria-label={`${yName} über ${xName}: ${points.length} Entwürfe. Mit den Pfeiltasten durch die Punkte gehen.`}
        onKeyDown={rov.onKeyDown}
        onBlur={rov.onBlur}
      >
        {yTicks.map((t) => (
          <g key={`y${t}`}>
            <line className="grid-line" x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} />
            <text className="tick" x={padL - 8} y={y(t) + 4} textAnchor="end">
              {formatY(t)}
            </text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text key={`x${t}`} className="tick" x={x(t)} y={H - padB + 18} textAnchor="middle">
            {formatX(t)}
          </text>
        ))}
        <line className="axis-line" x1={padL} x2={W - padR} y1={padT + ih} y2={padT + ih} />
        <text className="tick" x={padL + iw / 2} y={H - 6} textAnchor="middle">
          {xName}
        </text>
        {points.map((p, i) => (
          <g key={p.label + i}>
            {p.pick ? <circle cx={x(p.x)} cy={y(p.y)} r="11" fill="none" stroke="var(--ink)" strokeWidth="1.5" /> : null}
            <circle
              data-mark={i}
              cx={x(p.x)}
              cy={y(p.y)}
              r={p.pick ? 6.5 : 5.5}
              fill={colorOf(p)}
              stroke={rov.active === i ? 'var(--ink)' : 'var(--surface-1)'}
              strokeWidth="2"
            />
            <circle
              className="hit"
              cx={x(p.x)}
              cy={y(p.y)}
              r="14"
              onMouseMove={(e) =>
                tip.show(e, (
                  <>
                    <div className="tt-k">{p.label}</div>
                    <div>
                      {xName}: <b>{formatX(p.x)}</b>
                    </div>
                    <div>
                      {yName}: <b>{formatY(p.y)}</b>
                    </div>
                  </>
                ))
              }
              onMouseLeave={tip.hide}
            />
            {p.pick ? (
              <text
                className="label"
                x={x(p.x) + (x(p.x) > padL + iw * 0.6 ? -16 : 16)}
                y={y(p.y) - 14}
                textAnchor={x(p.x) > padL + iw * 0.6 ? 'end' : 'start'}
                paintOrder="stroke"
                stroke="var(--surface-1)"
                strokeWidth="4"
                strokeLinejoin="round"
              >
                {p.label}
              </text>
            ) : null}
          </g>
        ))}
      </svg>
      {tip.el}
    </Figure>
  );
}

/* ---------- Hantel: zwei Werte je Zeile, mit Verbindung ---------- */

export interface DumbbellRow {
  label: string;
  a: number;
  b: number;
}

export function Dumbbell({
  rows,
  aName,
  bName,
  format,
  formatDiff,
  diffName = 'Differenz',
  caption,
  table,
}: {
  rows: DumbbellRow[];
  aName: string;
  bName: string;
  format: (v: number) => string;
  /** Eigene Schreibweise fuer den Abstand - Anteile unterscheiden sich in Prozentpunkten, nicht in Prozent. */
  formatDiff?: (v: number) => string;
  diffName?: string;
  caption?: ReactNode;
  table?: ReactNode;
}) {
  const fmtDiff = formatDiff ?? format;
  const tip = useTip();
  const W = 760;
  const rowH = 34;
  const padL = 170;
  const padR = 76;
  const padT = 10;
  const H = padT + rows.length * rowH + 30;
  const iw = W - padL - padR;
  const vals = rows.flatMap((r) => [r.a, r.b]);
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const pad = (hi - lo) * 0.12 || 0.02;
  const x = (v: number) => padL + ((v - (lo - pad)) / (hi - lo + 2 * pad)) * iw;

  const rov = useRoving(rows.length, (i, rect) => {
    const r = rows[i];
    if (i < 0 || !r || !rect) tip.hide();
    else
      tip.show(rect, (
        <>
          <div className="tt-k">{r.label}</div>
          <div>
            {aName}: <b>{format(r.a)}</b>
          </div>
          <div>
            {bName}: <b>{format(r.b)}</b>
          </div>
        </>
      ));
  });

  return (
    <Figure
      caption={caption}
      legend={[
        { name: aName, color: C1 },
        { name: bName, color: C2 },
      ]}
      table={table}
    >
      <svg
        ref={rov.ref}
        className="chart"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        tabIndex={0}
        aria-label={`Vergleich ${aName} gegen ${bName} für ${rows.length} Zeilen. Mit den Pfeiltasten durch die Zeilen gehen.`}
        onKeyDown={rov.onKeyDown}
        onBlur={rov.onBlur}
      >
        {rows.map((r, i) => {
          const cy = padT + i * rowH + rowH / 2;
          return (
            <g key={r.label} data-mark={i}>
              <text className="label" x={0} y={cy + 4}>
                {r.label}
              </text>
              <line x1={x(r.a)} x2={x(r.b)} y1={cy} y2={cy} stroke="var(--axis)" strokeWidth="2" />
              <circle cx={x(r.a)} cy={cy} r="6" fill={C1} stroke="var(--surface-1)" strokeWidth="2" />
              <circle cx={x(r.b)} cy={cy} r="6" fill={C2} stroke="var(--surface-1)" strokeWidth="2" />
              <text className="tick" x={W - padR + 6} y={cy + 4}>
                {fmtDiff(r.b - r.a)}
              </text>
              <rect
                className="hit"
                x={padL - 10}
                y={cy - rowH / 2}
                width={iw + 20}
                height={rowH}
                onMouseMove={(e) =>
                  tip.show(e, (
                    <>
                      <div className="tt-k">{r.label}</div>
                      <div>
                        {aName}: <b>{format(r.a)}</b>
                      </div>
                      <div>
                        {bName}: <b>{format(r.b)}</b>
                      </div>
                    </>
                  ))
                }
                onMouseLeave={tip.hide}
              />
            </g>
          );
        })}
        <text className="tick" x={W - padR + 6} y={padT + rows.length * rowH + 18}>
          {diffName}
        </text>
      </svg>
      {tip.el}
    </Figure>
  );
}

/* ---------- Antwortmatrix: Zeilen x Spalten, jede Zelle eine Antwort ---------- */

export function VerdictMatrix({
  columns,
  rows,
  rowHeader,
  caption,
}: {
  columns: ReactNode[];
  rows: { label: ReactNode; sub?: ReactNode; cells: ReactNode[] }[];
  rowHeader: string;
  caption?: ReactNode;
}) {
  return (
    <div className="tbl-wrap">
      <table className="data">
        {caption ? <caption>{caption}</caption> : null}
        <thead>
          <tr>
            <th scope="col">{rowHeader}</th>
            {columns.map((c, i) => (
              <th key={i} scope="col">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <th scope="row" style={{ fontWeight: 600, color: 'var(--ink)' }}>
                {r.label}
                {r.sub ? <div className="small muted" style={{ fontWeight: 400 }}>{r.sub}</div> : null}
              </th>
              {r.cells.map((c, j) => (
                <td key={j}>{c}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
