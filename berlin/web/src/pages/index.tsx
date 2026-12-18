/** Startseite: der Einstieg in die sechs Fragen – mit einer Tipprunde zum Aufwärmen
 *  und einem Tippstand, der über alle Seiten mitläuft. */
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { cases } from '../shared/cases';
import { Guess, tally, useGuesses, resetGuesses } from '../shared/guess';
import { More, Note, Punch, Section, Stage, TopBar, VerdictLegend } from '../shared/ui';

const base = import.meta.env.BASE_URL;

function Tippstand() {
  const store = useGuesses();
  const gesamt = tally(store);
  if (gesamt.answered === 0) {
    return (
      <p className="sub" style={{ marginBottom: 0 }}>
        Noch kein Tipp abgegeben. Jede der sechs Seiten stellt ein bis vier Fragen – und verrät ihre Antwort erst,
        wenn Sie getippt haben.
      </p>
    );
  }
  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      <h3 style={{ marginTop: 0 }}>
        Ihr Tippstand: {gesamt.correct} von {gesamt.answered} richtig
      </h3>
      <ul className="plain small" style={{ display: 'grid', gap: '.35rem', marginTop: '.6rem' }}>
        {cases.map((c) => {
          const s = tally(store, c.id);
          return (
            <li key={c.id}>
              <a href={`${base}${c.id}.html`}>{c.nav}</a>{' '}
              <span className="muted">
                {s.answered === 0 ? '– noch nicht gespielt' : `– ${s.correct} von ${s.answered} richtig`}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="small" style={{ marginBottom: 0 }}>
        <button
          type="button"
          onClick={resetGuesses}
          style={{ font: 'inherit', background: 'none', border: 'none', padding: 0, color: 'var(--series-1)', cursor: 'pointer', textDecoration: 'underline' }}
        >
          Tippstand zurücksetzen
        </button>
      </p>
    </div>
  );
}

function Landing() {
  return (
    <>
      <a className="skip-link" href="#inhalt">
        Zum Inhalt springen
      </a>
      <TopBar />
      <div className="wrap">
        <div className="page-head">
          <p className="eyebrow">Beitrag zum Open-Data-Wettbewerb Berlin 2026/27</p>
          <h1>Sechs Fragen an Berlins Daten. Raten Sie mit.</h1>
          <p className="lede">
            Ein Dashboard zeigt, was in den Daten steht. Es sagt nicht, ob es das zeigt, <em>weil es so ist</em> – oder
            weil zu wenig gemessen wurde. Diese sechs Auswertungen sagen es dazu. Und bevor sie es sagen, dürfen Sie
            tippen.
          </p>
        </div>

        <main id="inhalt">
          <Stage>
            <p className="eyebrow">Zum Aufwärmen</p>
            <Punch>
              Die meisten tippen hier falsch. <em>Das ist der ganze Punkt.</em>
            </Punch>
            <Guess
              id="uc0-bezirk"
              frage="Verrät der Bezirk, wie die Altersstruktur eines einzelnen Kiezes aussieht?"
              hinweis="Berlin veröffentlicht die Einwohnerzahlen nach Alter für 542 Planungsräume. Die Frage: Reicht die Bezirkszugehörigkeit, um das Altersprofil eines Planungsraums vorherzusagen?"
              antwort="ABSENT_AT_ADEQUATE_POWER"
              aufloesung={
                <>
                  Nein – und das ist nicht „wir haben nichts gefunden“, sondern ein <strong>belegtes Nein</strong>: Die
                  Datenmenge hätte gereicht, einen Zusammenhang dieser Größe zu finden, und er ist nicht da. Wer
                  Altersdaten über Bezirke mittelt, mittelt genau das weg, was den Kiez ausmacht.{' '}
                  <a href={`${base}uc5.html`}>Die ganze Rechnung dazu →</a>
                </>
              }
            />
            <p className="small muted" style={{ margin: '1rem 0 0' }}>
              Genau diese Unterscheidung – „nichts gefunden“ gegen „sicher nicht vorhanden“ – trennt jede der sechs
              Auswertungen. Sie ist der Unterschied zwischen einer Aussage über die Stadt und einer Aussage über die
              Datenmenge.
            </p>
          </Stage>

          <Section
            title="Die sechs Fragen"
            lead="Je eine Frage, ein Datensatz, eine Antwort. Das Ergebnis steht auf der Seite – nach Ihrem Tipp."
          >
            <div className="grid two">
              {cases.map((c) => (
                <article key={c.id} className="card linked">
                  <p className="eyebrow" style={{ margin: 0 }}>
                    Use Case {c.id.slice(2)} · {c.nav}
                  </p>
                  <h3 style={{ marginTop: '.2rem', fontSize: '1.15rem' }}>
                    <a href={`${base}${c.id}.html`}>{c.title}</a>
                  </h3>
                  <p className="small muted" style={{ marginTop: '.3rem' }}>
                    {c.question}
                  </p>
                  <details className="table-view" style={{ marginTop: '.5rem' }}>
                    <summary>Ergebnis vorab verraten</summary>
                    <p className="small" style={{ margin: '.4rem 0 0' }}>
                      {c.takeaway}
                    </p>
                  </details>
                </article>
              ))}
            </div>
            <Tippstand />
          </Section>

          <Section title="Wie hier gelesen wird">
            <VerdictLegend />
            <Note k="Der Fall, den sonst niemand liefert:">
              ein <strong>belegbares Nein</strong>. „Kein Effekt gefunden“ heißt in den meisten Auswertungen nur: wir
              haben nicht genug gemessen. Hier wird beides getrennt – und wo die Antwort „zu wenig Daten“ lautet,
              rechnet die Auswertung aus, wie viel mehr es bräuchte: in Zählstellenwochen, in Euro.
            </Note>
          </Section>

          <Section
            title="Was die Daten über sich selbst verraten haben"
            lead="Gemessen, nicht vermutet – jeder Punkt steht mit Datum und Antwort des Servers im jeweiligen Herkunftsnachweis."
          >
            <div className="card">
              <ul style={{ paddingLeft: '1.1rem', margin: 0 }} className="small">
                <li>
                  <strong>Ein Katalogverweis, der mit HTTP 200 eine Webseite liefert.</strong> Berlins Katalog und
                  GovData nennen für die Einwohnerdaten der LOR-Planungsräume eine CSV-Adresse, die mit{' '}
                  <code>text/html</code> antwortet. Für eine automatisierte Auswertung ist das schlechter als ein 404:
                  Der Link sieht gesund aus. (<a href={`${base}uc5.html`}>Use Case 5</a>)
                </li>
                <li>
                  <strong>Eine Datei, die mal abgewiesen und mal ausgeliefert wird.</strong> Dieselbe Unfall-CSV
                  antwortete am 15.12.2026 mit HTTP 403 und am 16.12.2026 mit HTTP 200. Schwankende Erreichbarkeit ist
                  schlechter als ein dauerhaftes Nein. (<a href={`${base}uc4.html`}>Use Case 4</a>)
                </li>
                <li>
                  <strong>Ein Anteil ohne seinen Nenner.</strong> Der veröffentlichte Hilfsfristanteil steigt genau
                  dann, wenn die Zahl der gemessenen Einsätze fällt. (<a href={`${base}uc2.html`}>Use Case 2</a>)
                </li>
                <li>
                  <strong>Unschärfe und Zensur, die in der Datei nicht markiert sind.</strong> Drei von vier
                  Fahrraddiebstählen haben keine brauchbare Tatzeit; 43 % aller Namensnennungen sind auf Bezirksebene
                  unsichtbar. Beides steht nur in einer PDF daneben. (<a href={`${base}uc3.html`}>Use Case 3</a>,{' '}
                  <a href={`${base}uc6.html`}>Use Case 6</a>)
                </li>
              </ul>
            </div>
          </Section>

          <More summary="Wie diese Seiten gemacht sind">
            <p className="small">
              Jede Seite lädt ausschließlich die Dateien eines Auswertungslaufs – dieselben TSV-Tabellen, die auch im
              Repository liegen, unverändert und byteweise identisch. Im Browser wird nichts nachgerechnet. Zu jedem Use
              Case liegen der vollständige Bericht und ein Herkunftsnachweis mit SHA-256 jeder geladenen Quelldatei bei;
              beides ist am Fuß jeder Seite verlinkt. Jedes Diagramm ist mit der Tastatur bedienbar und führt seine
              Zahlen zusätzlich als Tabelle. Beim Schreiben von Code und Text wurde Claude (Anthropic) eingesetzt; die
              inhaltliche Verantwortung liegt bei den Einreichenden, die Zahlen stammen ausschließlich aus dem
              Auswertungslauf.
            </p>
          </More>
        </main>

        <footer className="sources">
          <h2>Lizenz und Nachnutzung</h2>
          <p>
            Alle verwendeten Datensätze stammen von <a href="https://daten.berlin.de">daten.berlin.de</a> und sind auf
            jeder Seite einzeln mit Link, Lizenz und Quellenvermerk genannt. Diese Darstellungen stehen unter CC BY 4.0,
            der Quellcode unter MIT. Die angezeigten Zahlen sind eine unveränderte Kopie eines Auswertungslaufs; zu
            jedem Use Case liegen Bericht, Tabellen und ein Herkunftsnachweis mit SHA-256 jeder geladenen Datei bei.
          </p>
        </footer>
      </div>
    </>
  );
}

createRoot(document.getElementById('root')!).render(<Landing />);
