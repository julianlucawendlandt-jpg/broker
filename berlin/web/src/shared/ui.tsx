/** Gemeinsame Bausteine aller sechs Seiten. */
import type { ReactNode } from 'react';
import { cases, type CaseMeta } from './cases';
import { verdict, allVerdicts } from './verdict';
import { ScoreChip } from './guess';
import { useInView } from './motion';
import type { Provenance } from './data';

const base = import.meta.env.BASE_URL;

export function TopBar({ current }: { current?: CaseMeta['id'] }) {
  return (
    <header className="topbar">
      <div className="topbar-inner">
        <a className="home" href={`${base}index.html`}>
          Berlin: offene Daten, belastbar gelesen
        </a>
        <nav aria-label="Die sechs Use Cases">
          {cases.map((c) => (
            <a key={c.id} href={`${base}${c.id}.html`} aria-current={c.id === current ? 'page' : undefined}>
              {c.nav}
            </a>
          ))}
        </nav>
        <ScoreChip prefix={current} />
      </div>
    </header>
  );
}

/** Seitenkopf: stellt die Frage und verraet die Antwort NICHT - es wird ja erst getippt. */
export function PageHead({ meta }: { meta: CaseMeta }) {
  const nr = meta.id.slice(2);
  return (
    <div className="page-head">
      <p className="eyebrow">Use Case {nr} · {meta.nav}</p>
      <h1>{meta.title}</h1>
      <p className="lede">{meta.question}</p>
    </div>
  );
}

/** Die Buehne: das Bedienbare steht oben auf der Seite, nicht hinter drei Absaetzen. */
export function Stage({ children, split }: { children: ReactNode; split?: boolean }) {
  return <div className="stage">{split ? <div className="stage-split wide">{children}</div> : children}</div>;
}

/** Eine grosse Aussage in wenigen Worten. */
export function Punch({ children }: { children: ReactNode }) {
  return <p className="punch">{children}</p>;
}

/** Hintergrund, Methodik, lange Erklaerungen: vorhanden, aber nicht im Weg. */
export function More({ summary, children }: { summary: string; children: ReactNode }) {
  return (
    <details className="more">
      <summary>{summary}</summary>
      {children}
    </details>
  );
}

/** Blendet seinen Inhalt beim Hereinscrollen ein. */
export function FadeIn({ children }: { children: ReactNode }) {
  const { ref, seen } = useInView<HTMLDivElement>();
  return (
    <div ref={ref} className={`fade-in${seen ? ' seen' : ''}`}>
      {children}
    </div>
  );
}

/** Zieht den Lesenden zur naechsten Seite weiter. */
export function NextCase({ current }: { current: CaseMeta['id'] }) {
  const i = cases.findIndex((c) => c.id === current);
  const next = cases[(i + 1) % cases.length];
  if (!next) return null;
  return (
    <nav className="next" aria-label="Weiterlesen">
      <div>
        <p className="k">Nächste Frage an Berlins Daten</p>
        <a href={`${base}${next.id}.html`}>{next.title} →</a>
      </div>
      <a className="small" href={`${base}index.html`}>
        Alle sechs im Überblick
      </a>
    </nav>
  );
}

export function Section({
  id,
  title,
  lead,
  children,
}: {
  id?: string;
  title: string;
  lead?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={id} aria-labelledby={id ? `${id}-h` : undefined}>
      <h2 id={id ? `${id}-h` : undefined}>{title}</h2>
      {lead ? <p className="sub">{lead}</p> : null}
      {children}
    </section>
  );
}

export function Tile({ k, v, u }: { k: string; v: ReactNode; u?: ReactNode }) {
  return (
    <div className="tile">
      <p className="k">{k}</p>
      <div className="v tabular">{v}</div>
      {u ? <div className="u">{u}</div> : null}
    </div>
  );
}

export function Hero({ k, v, u }: { k: string; v: ReactNode; u?: ReactNode }) {
  return (
    <div className="hero">
      <p className="k muted small" style={{ margin: '0 0 .4rem' }}>
        {k}
      </p>
      <div className="v tabular">{v}</div>
      {u ? <p className="sub" style={{ margin: '.5rem 0 0' }}>{u}</p> : null}
    </div>
  );
}

/** Ampel-Abzeichen: immer Zeichen und Wort, damit die Farbe nichts allein traegt. */
export function Verdict({ value, title }: { value: string | undefined; title?: string }) {
  const v = verdict(value);
  return (
    <span className={`verdict ${v.css}`} title={title ?? v.meaning}>
      <span className="sym" aria-hidden="true">
        {v.symbol}
      </span>
      <span>{v.label}</span>
    </span>
  );
}

/** Erklaert die vier Antworten - gehoert auf jede Seite genau einmal. */
export function VerdictLegend() {
  return (
    <div className="card">
      <h3>Die vier möglichen Antworten</h3>
      <p className="small muted" style={{ marginTop: 0 }}>
        Ein Dashboard zeigt, was in den Daten steht. Es sagt nicht, ob es das zeigt, weil es so ist – oder weil zu wenig
        gemessen wurde. Diese Auswertung antwortet auf beides.
      </p>
      <ul className="plain small" style={{ display: 'grid', gap: '.6rem' }}>
        {allVerdicts.map((v) => (
          <li key={v.key} style={{ display: 'grid', gridTemplateColumns: 'minmax(11rem, auto) 1fr', gap: '.75rem' }}>
            <span>
              <span className={`verdict ${v.css}`}>
                <span className="sym" aria-hidden="true">
                  {v.symbol}
                </span>
                <span>{v.label}</span>
              </span>
            </span>
            <span className="muted">{v.meaning}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Note({ k, children }: { k?: string; children: ReactNode }) {
  return (
    <div className="note">
      <p>
        {k ? <span className="note-k">{k} </span> : null}
        {children}
      </p>
    </div>
  );
}

export function Status({ error, what }: { error: string | null; what: string }) {
  return (
    <p className="status" role="status">
      {error === null ? `${what} werden geladen …` : `${what} konnten nicht geladen werden: ${error}`}
    </p>
  );
}

/** Tabellenansicht zu jedem Diagramm - eingeklappt, aber immer vorhanden. */
export function TableView({ summary, children }: { summary?: string; children: ReactNode }) {
  return (
    <details className="table-view">
      <summary>{summary ?? 'Zahlen als Tabelle'}</summary>
      <div className="tbl-wrap">{children}</div>
    </details>
  );
}

export function Sources({ meta, prov }: { meta: CaseMeta; prov: Provenance | null }) {
  const vermerk = prov?.sources?.['quellenvermerk'];
  return (
    <footer className="sources">
      <h2>Daten, Lizenz und Nachrechnen</h2>
      <p>
        Verwendete Datensätze (mindestens einer von <a href="https://daten.berlin.de">daten.berlin.de</a>, wie die
        Teilnahmebedingungen es verlangen):
      </p>
      <ul>
        {meta.datasets.map((d) => (
          <li key={d.href}>
            <a href={d.href}>{d.label}</a>
          </li>
        ))}
      </ul>
      {vermerk ? <p>{vermerk}</p> : null}
      <p>
        Lizenz der Daten: {meta.license}. Diese Seite und ihre Darstellungen: CC BY 4.0, Quellcode MIT. Alle Zahlen
        stammen unverändert aus einem Lauf der Auswertung; die Dateien liegen als Kopie bei:{' '}
        <a href={`${base}data/${meta.dir}/bericht.txt`}>Bericht</a>,{' '}
        <a href={`${base}data/${meta.dir}/provenance.json`}>Herkunftsnachweis</a> mit SHA-256 jeder geladenen Datei und
        allen Einstellungen.
        {prov ? <> Lauf vom {new Date(prov.written_at).toLocaleString('de-DE')}.</> : null}
      </p>
    </footer>
  );
}

/** Rahmen jeder Use-Case-Seite. */
export function Page({ meta, prov, children }: { meta: CaseMeta; prov: Provenance | null; children: ReactNode }) {
  return (
    <>
      <a className="skip-link" href="#inhalt">
        Zum Inhalt springen
      </a>
      <TopBar current={meta.id} />
      <div className="wrap">
        <PageHead meta={meta} />
        <main id="inhalt">{children}</main>
        <NextCase current={meta.id} />
        <Sources meta={meta} prov={prov} />
      </div>
    </>
  );
}
