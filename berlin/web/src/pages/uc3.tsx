/** Use Case 3 – Fahrraddiebstahl: Sagt die Uhrzeit etwas, die Helligkeit aber nicht – und hält das bei jeder Schärfe der Tatzeit?
 *
 *  Aufbau der Seite: Oben steht die Knopfreihe über die Schärfestufen der Tatzeit, darunter die Kennzahlen und
 *  Antworten der gewählten Stufe. Vor jeder Antwort darf der Lesende selbst tippen; die Antworten der Bühne
 *  bleiben bis dahin verdeckt. Die volle Kurve und alles Erklärende steckt in Klappfächern. */
import { useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { caseById } from '../shared/cases';
import { groupBy, useProvenance, useTables } from '../shared/data';
import { gain, hourLabel, human, n0, pct } from '../shared/format';
import { num, numOr, type Row } from '../shared/tsv';
import { verdict } from '../shared/verdict';
import { useCountUp } from '../shared/motion';
import { Guess, GuessNumber, GuessSummary, useGuesses } from '../shared/guess';
import { More, Note, Page, Punch, Section, Stage, Status, TableView, Tile, Verdict, VerdictLegend } from '../shared/ui';
import { BarProfile, VerdictMatrix, type BarDatum } from '../shared/charts';

const meta = caseById('uc3');

/**
 * Die Stunden der festen Nachtspanne. Das ist die Definition der Vermutung „nacht“ (features.py des Laufs),
 * kein Messwert – sie steht deshalb nicht in einer Tabelle.
 */
const NACHT_STUNDEN: ReadonlySet<number> = new Set([22, 23, 0, 1, 2, 3, 4]);

/** Reihenfolge der vier Vermutungen: erst die Uhrzeit, dann die drei Helligkeitsvarianten. */
const VERMUTUNGEN = ['nacht', 'dunkelheit', 'dunkel_anteil', 'daemmerung'];
const HELLIGKEIT = VERMUTUNGEN.filter((h) => h !== 'nacht');

/** Tipprunden, deren Antwort die Bühne sonst vorwegnähme. */
const ID_DUNKEL = 'uc3-dunkelheit';
const ID_NACHT = 'uc3-nachtspanne';
const ID_UNSCHARF = 'uc3-ohne-tatzeit';

interface Stufe {
  stunden: number;
  gezaehlt: number | null;
  anteilScharf: number | null;
  einheiten: number | null;
  bezirke: number | null;
  antworten: Map<string, Row>;
}

const stufenName = (s: Stufe): string => `bis ${n0(s.stunden)} h`;

function Uc3() {
  const prov = useProvenance(meta.dir);
  const t = useTables(meta.dir, {
    verdicts: 'verdicts.tsv',
    stunden: 'stundenprofil.tsv',
    kurve: 'schaerfekurve.tsv',
  });
  const guesses = useGuesses();

  /** Gewählte Schärfestufe (Index); null heißt: die Stufe, mit der die Seite insgesamt rechnet. */
  const [wahl, setWahl] = useState<number | null>(null);

  const kurve = t.data?.kurve ?? [];
  const stufen = useMemo<Stufe[]>(
    () =>
      [...groupBy(kurve, 'max_stunden').values()]
        .map((rows) => {
          const first = rows[0];
          return {
            stunden: numOr(first, 'max_stunden'),
            gezaehlt: num(first, 'gezaehlt'),
            anteilScharf: num(first, 'anteil_scharf'),
            einheiten: num(first, 'einheiten'),
            bezirke: num(first, 'bezirke'),
            antworten: new Map(rows.map((r) => [r['hypothese'] ?? '', r] as const)),
          };
        })
        .sort((a, b) => a.stunden - b.stunden),
    [kurve],
  );

  /* ---------- Schärfekurve: welche Stufe rechnet die Seite insgesamt? ---------- */
  const verdictRows = t.data?.verdicts ?? [];
  const vNacht = verdictRows.find((r) => r['hypothese'] === 'nacht');
  const nachtGewinn = num(vNacht, 'vorhersagegewinn');
  const hauptIdx = Math.max(
    stufen.findIndex((s) => {
      const g = num(s.antworten.get('nacht'), 'vorhersagegewinn');
      return g !== null && nachtGewinn !== null && Math.abs(g - nachtGewinn) < 1e-9;
    }),
    0,
  );
  const idx = wahl ?? hauptIdx;
  const aktiv = stufen[idx];
  const haupt = stufen[hauptIdx];

  /* Die Kennzahlen der gewählten Stufe zählen auf ihren neuen Stand, statt umzuspringen. */
  const animTaten = useCountUp(aktiv?.gezaehlt ?? 0);
  const animAnteil = useCountUp((aktiv?.anteilScharf ?? 0) * 100);
  const animBereiche = useCountUp(aktiv?.einheiten ?? 0);

  if (t.error !== null || t.data === null) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error={t.error} what="Die Ergebnisse des Laufs" />
      </Page>
    );
  }
  if (aktiv === undefined || haupt === undefined) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error="schaerfekurve.tsv enthält keine Schärfestufen" what="Die Schärfekurve" />
      </Page>
    );
  }

  /* ---------- Stundenprofil ---------- */
  const profil = t.data.stunden.map((r) => ({
    stunde: numOr(r, 'stunde'),
    anzahl: numOr(r, 'diebstaehle'),
    anteil: numOr(r, 'anteil'),
    abschnitt: r['tagesabschnitt'] ?? '',
  }));
  const summe = profil.reduce((a, p) => a + p.anzahl, 0);
  const spitze = profil.reduce<(typeof profil)[number] | null>((m, p) => (m === null || p.anzahl > m.anzahl ? p : m), null);
  const tiefpunkt = profil.reduce<(typeof profil)[number] | null>((m, p) => (m === null || p.anzahl < m.anzahl ? p : m), null);
  const nachtAnteil = profil.filter((p) => NACHT_STUNDEN.has(p.stunde)).reduce((a, p) => a + p.anteil, 0);
  const nachtStunden = profil.filter((p) => NACHT_STUNDEN.has(p.stunde)).length;

  const balken: BarDatum[] = profil.map((p) => ({
    label: hourLabel(p.stunde),
    value: p.anzahl,
    mark: NACHT_STUNDEN.has(p.stunde),
    tip: `${pct(p.anteil, 1)} aller Diebstähle im Profil · ${p.abschnitt}`,
  }));

  /* ---------- Vermutungen ---------- */
  const vRows = VERMUTUNGEN.map((h) => verdictRows.find((r) => r['hypothese'] === h)).filter(
    (r): r is Row => r !== undefined,
  );
  const vDunkel = vRows.find((r) => r['hypothese'] === 'dunkelheit');
  const helligkeitRows = vRows.filter((r) => HELLIGKEIT.includes(r['hypothese'] ?? ''));
  const helligkeitPower = helligkeitRows.map((r) => num(r, 'trennschaerfe')).filter((v): v is number => v !== null);
  const powerMin = helligkeitPower.length > 0 ? Math.min(...helligkeitPower) : null;
  const powerMax = helligkeitPower.length > 0 ? Math.max(...helligkeitPower) : null;
  const helligkeitAllesNein =
    helligkeitRows.length > 0 && helligkeitRows.every((r) => verdict(r['verdict']).key === 'ABSENT_AT_ADEQUATE_POWER');

  const unscharfAnteil = haupt.anteilScharf === null ? null : 1 - haupt.anteilScharf;
  const key = (s: Stufe, h: string): string => verdict(s.antworten.get(h)?.['verdict']).key;
  /** Stufen, auf denen mindestens eine Helligkeitsvermutung nachweisbar wäre. */
  const helligkeitJa = stufen.filter((s) => HELLIGKEIT.some((h) => key(s, h) === 'RECOVERABLE'));
  /** Stufen mit genug Daten für eine Antwort, auf denen die Nachtspanne trotzdem verschwindet. */
  const nachtWeg = stufen.filter((s) => key(s, 'nacht') === 'ABSENT_AT_ADEQUATE_POWER');
  const nachtJa = stufen.filter((s) => key(s, 'nacht') === 'RECOVERABLE');
  const zuWenig = stufen.filter((s) => VERMUTUNGEN.every((h) => key(s, h) === 'UNDERPOWERED'));
  const besteNacht = stufen.reduce<Stufe | null>((m, s) => {
    const g = num(s.antworten.get('nacht'), 'vorhersagegewinn');
    const gm = m === null ? null : num(m.antworten.get('nacht'), 'vorhersagegewinn');
    return g !== null && (gm === null || g > gm) ? s : m;
  }, null);

  /* Die Antworten auf der Bühne wären sonst die Lösung der Tipprunden – sie erscheinen erst nach den Tipps. */
  const antwortenFrei = guesses[ID_DUNKEL] !== undefined && guesses[ID_NACHT] !== undefined;
  const anteilFrei = guesses[ID_UNSCHARF] !== undefined;

  return (
    <Page meta={meta} prov={prov.data}>
      {/* ---------- Das Bedienelement steht oben ---------- */}
      <Stage split>
        <div>
          <p className="eyebrow">Die Schärfe der Tatzeit</p>
          <Punch>
            Wie genau muss die Tatzeit bekannt sein, damit ein Befund <em>hält</em>?
          </Punch>
          <p className="sub" style={{ marginBottom: '1rem' }}>
            Bei einem Fahrraddiebstahl ist die Tatzeit oft nur ein Zeitraum: Das Rad stand am Freitagabend noch da und
            fehlte am Montagmorgen. Wählen Sie, wie breit dieser Zeitraum höchstens sein darf. Je schmaler, desto
            weniger Taten bleiben übrig.
          </p>
          <div className="controls">
            <div className="control">
              <span id="stufe-label">Der Tatzeitraum darf höchstens so breit sein:</span>
              <div className="seg" role="group" aria-labelledby="stufe-label">
                {stufen.map((s, i) => (
                  <button
                    key={s.stunden}
                    type="button"
                    aria-pressed={i === idx}
                    aria-label={`Tatzeitraum bis ${n0(s.stunden)} Stunden`}
                    onClick={() => setWahl(i)}
                  >
                    {stufenName(s)}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>

        <div role="status" aria-live="polite">
          <div className="grid three">
            <Tile k="Gezählte Taten" v={n0(Math.round(animTaten))} />
            <Tile
              k="Anteil der Datei"
              v={anteilFrei ? pct(animAnteil / 100, 1) : '?'}
              u={anteilFrei ? undefined : 'Erscheint nach Ihrer Schätzung unten.'}
            />
            <Tile
              k="Zählbereiche"
              v={n0(Math.round(animBereiche))}
              u={`in ${n0(aktiv.bezirke)} Bezirken`}
            />
          </div>

          {antwortenFrei ? (
            <>
              <VerdictMatrix
                rowHeader="Vermutung bei dieser Stufe"
                columns={['Antwort', 'Trennschärfe']}
                rows={VERMUTUNGEN.map((h) => {
                  const r = aktiv.antworten.get(h);
                  return {
                    label: human(h),
                    cells: [<Verdict value={r?.['verdict']} />, <span className="tabular">{pct(num(r, 'trennschaerfe'), 0)}</span>],
                  };
                })}
                caption={`Antworten bei einem Tatzeitraum von höchstens ${n0(aktiv.stunden)} Stunden`}
              />
              {zuWenig.includes(aktiv) ? (
                <p className="small">
                  <strong>Auch ein „zu wenig Daten“ ist ein Ergebnis.</strong> Hier zählen nur Taten, deren Tatzeit auf
                  die Stunde genau feststeht. Das reicht für keine der vier Vermutungen – auch nicht für die
                  Nachtspanne. Es sagt etwas über die Datenmenge, nicht über Berlin.
                </p>
              ) : null}
              <p className="small muted">
                {aktiv.stunden === haupt.stunden
                  ? 'Das ist die Stufe, mit der die Hauptrechnung dieser Seite arbeitet.'
                  : `Zum Vergleich: Die Hauptrechnung dieser Seite verwendet die Stufe ${stufenName(haupt)}.`}
              </p>
            </>
          ) : (
            <div className="card" style={{ marginTop: '1rem' }}>
              <p style={{ margin: 0 }}>
                <strong>Die Antworten der vier Vermutungen erscheinen hier, sobald Sie unten beide Fragen getippt
                haben.</strong>
              </p>
              <p className="small muted" style={{ marginBottom: 0 }}>
                Die Knopfreihe wirkt schon jetzt auf die Zahlen. <a href="#raten">Zu den Tipprunden</a>
              </p>
            </div>
          )}
        </div>
      </Stage>

      {/* ---------- Mitraten ---------- */}
      <Section id="raten" title="Und jetzt Sie" lead="Bevor die Auswertung ihre Antworten zeigt: Was würden Sie tippen?">
        <Guess
          id={ID_DUNKEL}
          frage="Werden Fahrräder gestohlen, weil es dunkel ist?"
          hinweis="Geprüft wurde die für jeden Tag nachgerechnete Dunkelheit – gegen zurückgehaltene Zählungen und gegen eine absichtlich vertauschte Vermutung."
          antwort={vDunkel?.['verdict']}
          aufloesung={
            <>
              Nein – und das ist belegt, nicht nur nicht gefunden. Die Datenmenge hätte einen Effekt dieser Größe mit
              einer Chance von {pct(powerMin, 0)} bis {pct(powerMax, 0)} entdeckt.{' '}
              {helligkeitAllesNein
                ? 'Das gilt für alle drei Helligkeitsvermutungen: Dunkelheit am Tag, Dunkelheit als Anteil der Stunde und Dämmerung. '
                : ''}
              Wer Fahrraddiebstahl mit mehr Licht bekämpfen will, bekommt aus diesen Daten keine Rückendeckung. Was
              trägt, ist die Uhrzeit – dazu die letzte Frage.
            </>
          }
        />

        <GuessNumber
          id={ID_UNSCHARF}
          frage="Wie viele von 100 Fahrraddiebstählen haben keine brauchbare Tatzeit?"
          hinweis={
            <>
              Die Datei nennt zu jeder Tat einen Zeitraum, in dem sie geschehen sein muss. Die Hauptrechnung nimmt nur
              Taten, deren Zeitraum höchstens {n0(haupt.stunden)} Stunden breit ist. Gesucht ist der Rest.
            </>
          }
          min={0}
          max={100}
          step={1}
          start={50}
          antwort={unscharfAnteil === null ? 0 : Math.round(unscharfAnteil * 100)}
          einheit="%"
          format={(v) => n0(v)}
          faktor={1.25}
          aufloesung={
            <>
              Es sind <strong>{pct(unscharfAnteil, 0)}</strong>: Nur {pct(haupt.anteilScharf, 0)} der Datei haben einen
              Zeitraum von höchstens {n0(haupt.stunden)} Stunden. Die übrigen Taten sind nur als langer Zeitraum
              bekannt („zwischen Freitagabend und Montagmorgen“). Sie legen keine Stunde fest und werden gezählt und
              verworfen. Darum der Regler oben: Je weiter man die Grenze öffnet, desto mehr Taten kommen dazu – aber
              desto weniger sagt die eingetragene Stunde über die Tat.
            </>
          }
        />

        <Guess
          id={ID_NACHT}
          frage="Und die Uhrzeit: Hilft es zu wissen, ob eine Stunde zwischen 22 und 4 Uhr liegt, um das Stehlen vorherzusagen?"
          hinweis={`Die feste Nachtspanne umfasst ${n0(nachtStunden)} Stunden (22 bis 4 Uhr einschließlich). Geprüft wurde, ob sie zurückgehaltene Zählungen besser vorhersagt – gegen eine absichtlich vertauschte Vermutung.`}
          antwort={vNacht?.['verdict']}
          aufloesung={
            <>
              Ja, die Nachtspanne ist nachweisbar – bei der Hauptrechnung mit einer Trennschärfe von{' '}
              {pct(num(vNacht, 'trennschaerfe'), 0)}. Sie fällt aber nicht mit dem Gipfel zusammen
              {spitze === null ? '' : `: Die meisten Taten liegen in der Stunde ${hourLabel(spitze.stunde)}`}, also vor
              Mitternacht. Gleichzeitig sagt die Uhrzeit nicht „es ist dunkel“, sondern „niemand sieht hin“.
              {nachtWeg.length > 0
                ? ` Und der Befund hält nicht überall: Bei ${nachtWeg.map((s) => stufenName(s)).join(' und ')} verschwindet er. Probieren Sie es oben aus.`
                : ''}
            </>
          }
        />
      </Section>

      {/* ---------- Das Tagesprofil ---------- */}
      <Section
        id="stundenprofil"
        title="Wann am Tag gestohlen wird"
        lead={
          spitze !== null && tiefpunkt !== null ? (
            <>
              Die meisten Diebstähle gibt es in der Stunde {hourLabel(spitze.stunde)} ({n0(spitze.anzahl)} Taten), die
              wenigsten in der Stunde {hourLabel(tiefpunkt.stunde)} ({n0(tiefpunkt.anzahl)} Taten). Dazwischen liegt
              ein Faktor von etwa {n0(tiefpunkt.anzahl > 0 ? spitze.anzahl / tiefpunkt.anzahl : null)}.
            </>
          ) : undefined
        }
      >
        <div className="card">
          <h3>Diebstähle je Stunde des Tages</h3>
          <p className="small muted" style={{ marginTop: 0 }}>
            Die schraffierten Balken sind die {n0(nachtStunden)} Stunden der festen Nachtspanne. In ihnen liegen{' '}
            {pct(nachtAnteil, 0)} der {n0(summe)} Diebstähle im Profil.
          </p>
          <BarProfile
            data={balken}
            format={(v) => n0(v)}
            valueName="Diebstähle"
            baseName="übrige Stunden"
            markName={human('nacht')}
            everyNthLabel={3}
            caption="Der Gipfel liegt am frühen Abend, der Tiefpunkt am frühen Morgen. Die Nachtspanne fällt nicht mit dem Gipfel zusammen: Die meisten Räder verschwinden schon vor Mitternacht."
            table={
              <TableView summary="Alle 24 Stunden als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Stunde</th>
                      <th scope="col">Tagesabschnitt</th>
                      <th scope="col" className="num">Diebstähle</th>
                      <th scope="col" className="num">Anteil</th>
                      <th scope="col">feste Nachtspanne</th>
                    </tr>
                  </thead>
                  <tbody>
                    {profil.map((p) => (
                      <tr key={p.stunde}>
                        <td>{hourLabel(p.stunde)}</td>
                        <td className="muted small">{p.abschnitt}</td>
                        <td className="num">{n0(p.anzahl)}</td>
                        <td className="num">{pct(p.anteil, 1)}</td>
                        <td>{NACHT_STUNDEN.has(p.stunde) ? 'ja' : 'nein'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>
      </Section>

      {/* ---------- Hintergrund, eingeklappt ---------- */}
      <Section id="hintergrund" title="Zum Nachlesen">
        <More summary="Die ganze Schärfekurve: alle Stufen, alle Vermutungen">
          <p className="small muted">
            Jede Zeile ist eine Schärfestufe, jede Spalte eine Vermutung. Wo das Abzeichen von Zeile zu Zeile wechselt,
            hängt der Befund an der Genauigkeit der Akten.
          </p>
          <VerdictMatrix
            rowHeader="Tatzeitraum"
            columns={VERMUTUNGEN.map((h) => human(h))}
            rows={stufen.map((s) => ({
              label: stufenName(s),
              sub: `${n0(s.gezaehlt)} Taten · ${pct(s.anteilScharf, 0)} der Datei`,
              cells: VERMUTUNGEN.map((h) => <Verdict value={s.antworten.get(h)?.['verdict']} />),
            }))}
            caption={
              <>
                {helligkeitJa.length === 0
                  ? 'Auf keiner Stufe wird eine der drei Helligkeitsvermutungen nachweisbar. '
                  : `Auf ${n0(helligkeitJa.length)} Stufe(n) wird eine Helligkeitsvermutung nachweisbar. `}
                {nachtJa.length > 0 ? `Die Nachtspanne ist auf ${n0(nachtJa.length)} von ${n0(stufen.length)} Stufen nachweisbar. ` : ''}
                {zuWenig.length > 0 ? 'Auf der schärfsten Stufe reicht die Datenmenge für keine Antwort. ' : ''}
              </>
            }
          />
          <ul className="small" style={{ margin: '1rem 0 0', paddingLeft: '1.2rem', display: 'grid', gap: '.5rem' }}>
            <li>
              <strong>Die Helligkeit hält als Nein durch.</strong>{' '}
              {helligkeitJa.length === 0
                ? 'Auf jeder Stufe, auf der die Daten für eine Antwort reichen, lautet sie „sicher nicht vorhanden“. Das ist kein Zufallsergebnis einer einzelnen Auswahl, sondern eine Aussage über die Stadt.'
                : `Auf ${n0(helligkeitJa.length)} Stufe(n) kippt sie jedoch ins Ja – dort sollte man vorsichtig sein.`}
            </li>
            <li>
              <strong>Die Uhrzeit trägt auf fast allen Stufen.</strong>{' '}
              {nachtJa.length > 0 ? `Die Nachtspanne ist auf ${n0(nachtJa.length)} von ${n0(stufen.length)} Stufen nachweisbar` : 'Die Nachtspanne ist auf keiner Stufe nachweisbar'}
              {besteNacht !== null
                ? `; ihr Vorhersagegewinn ist bei ${stufenName(besteNacht)} am größten (${gain(num(besteNacht.antworten.get('nacht'), 'vorhersagegewinn'))} nats je Zählung).`
                : '.'}{' '}
              {nachtWeg.length > 0
                ? `Bei ${nachtWeg.map((s) => stufenName(s)).join(' und ')} verschwindet sie dagegen. Der Grund: Liegt zwischen „zuletzt gesehen“ und „Diebstahl bemerkt“ ein ganzer Tag oder mehr, dann ist die eingetragene Stunde keine Tatzeit mehr, sondern der Mittelwert zweier Termine, die der Anzeigende frei gewählt hat. Je unschärfer der Zeitraum, desto mehr misst die Auswertung das Anzeigeverhalten statt der Tat.`
                : ''}
            </li>
          </ul>
          <p style={{ marginBottom: 0 }}>
            <strong>
              Ein Befund, der von der schärfsten bis zur unschärfsten Stufe hält, ist eine Aussage über die Stadt.
              Einer, der erst mit den unscharfen Akten auftaucht, ist eine Aussage über die Akten.
            </strong>
          </p>
        </More>

        <More summary="Die vier Vermutungen im Detail, mit Trennschärfe und Vorhersagegewinn">
          <p className="small muted">
            Geprüft wurden vier Vermutungen darüber, was eine Stunde besonders diebstahlsträchtig macht: die feste
            Nachtspanne, die berechnete Dunkelheit, der Anteil der Stunde, in dem es dunkel ist, und die Dämmerung. Jede
            musste sich an zurückgehaltenen Zählungen bewähren und dem Zufallstest standhalten – das ist dieselbe
            Rechnung mit absichtlich vertauschter Vermutung.
          </p>
          <VerdictMatrix
            rowHeader="geprüfte Vermutung"
            columns={['Antwort', 'Trennschärfe', 'Vorhersagegewinn']}
            rows={vRows.map((r) => ({
              label: human(r['hypothese'] ?? ''),
              cells: [
                <Verdict value={r['verdict']} />,
                <span className="tabular">{pct(num(r, 'trennschaerfe'), 0)}</span>,
                <span className="tabular small">{gain(num(r, 'vorhersagegewinn'))} nats je Zählung</span>,
              ],
            }))}
            caption="Nur die Uhrzeit wird bestätigt. Die Trennschärfe ist die Chance, einen Effekt dieser Größe zu finden, wenn es ihn gibt. Der Vorhersagegewinn sagt, wie viel besser die Vermutung zurückgehaltene Zählungen vorhersagt."
          />
          <p className="small" style={{ marginBottom: 0 }}>
            <strong>Warum ein belegtes Nein wertvoll ist:</strong> „Sicher nicht vorhanden“ heißt nicht „wir haben nichts
            gefunden“. Es heißt: Die Datenmenge hätte einen Effekt dieser Größe mit einer Chance von {pct(powerMin, 0)}{' '}
            bis {pct(powerMax, 0)} gefunden – und er ist trotzdem nicht da.
          </p>
        </More>

        <More summary="Was die vier möglichen Antworten bedeuten">
          <VerdictLegend />
        </More>

        <Note k="Rückmeldung an die datenhaltende Stelle:">
          Fast drei von vier Fahrraddiebstählen haben keine brauchbare Tatzeit ({pct(unscharfAnteil, 0)} bei der hier
          verwendeten Grenze). Das ist korrekt und dokumentiert – aber es steht nicht in der Datei, sondern in einer
          PDF daneben. Ein Feld für die Breite des Tatzeitraums in der Datei selbst würde verhindern, dass eine
          Auswertung versehentlich das Anzeigeverhalten statt der Tat misst. Außerdem bleiben Taten der letzten 14
          Tage außen vor, weil die Datei tagesaktuell ist und sich noch füllt; ein Stichtag, ab dem ein Datensatz als
          abgeschlossen gilt, wäre hilfreich.
        </Note>

        <GuessSummary prefix="uc3" gesamt={3} />
      </Section>
    </Page>
  );
}

createRoot(document.getElementById('root')!).render(<Uc3 />);
