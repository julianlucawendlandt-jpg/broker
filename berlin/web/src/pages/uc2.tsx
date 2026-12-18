/** Use Case 2 – Feuerwehr: Was verschiebt den Einsatzbedarf, und was sagt der Hilfsfristanteil ohne seinen Nenner?
 *
 *  Aufbau der Seite: Oben steht der Nenner-Befund zum Bedienen (Jahresauswahl und zwei Linien).
 *  Danach tippt der Lesende selbst, dann kommen die Diagramme, und die Erklärungen warten in Klappfächern. */
import { useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { caseById } from '../shared/cases';
import { distinct, useProvenance, useTables } from '../shared/data';
import { gain, human, n0, n1, n2, pct, pp } from '../shared/format';
import { num, numOr } from '../shared/tsv';
import { useCountUp } from '../shared/motion';
import { Guess, GuessSummary } from '../shared/guess';
import { More, Note, Page, Punch, Section, Stage, Status, TableView, Tile, Verdict, VerdictLegend } from '../shared/ui';
import { BarProfile, Dumbbell, LineChart, VerdictMatrix, type DumbbellRow } from '../shared/charts';

const meta = caseById('uc2');

/** Veränderung in Prozent als Text mit Vorzeichen, z. B. „−30 %“. */
const signedPct = (ratio: number): string => `${ratio < 0 ? '−' : ratio > 0 ? '+' : '±'}${n0(Math.abs(ratio) * 100)} %`;

interface Jahr {
  jahr: number;
  einsaetze: number;
  erreicht: number;
  anteil: number;
}

function Uc2() {
  const prov = useProvenance(meta.dir);
  const t = useTables(meta.dir, {
    verdicts: 'verdicts.tsv',
    einsatz: 'einsatzzahlen.tsv',
    basis: 'zeitziel_basis.tsv',
    vergleiche: 'zeitziel_vergleiche.tsv',
    schichten: 'zeitziel_schichten.tsv',
    befunde: 'zeitziel_befunde.tsv',
    aufloesung: 'aufloesung.tsv',
  });

  const [gewaehlt, setGewaehlt] = useState('');
  /** Das Jahr, dessen Kennzahlen oben stehen. */
  const [wahlJahr, setWahlJahr] = useState<number | null>(null);

  const basisRows = t.data?.basis;
  const jahre: Jahr[] = useMemo(
    () =>
      (basisRows ?? [])
        .map((r) => ({
          jahr: numOr(r, 'jahr'),
          einsaetze: numOr(r, 'gemessene_einsaetze'),
          erreicht: numOr(r, 'ziel_erreicht'),
          anteil: numOr(r, 'anteil'),
        }))
        .sort((a, b) => a.jahr - b.jahr),
    [basisRows],
  );

  /** Veränderung der gemessenen Einsätze gegenüber dem Vorjahr, nach Jahr. */
  const aenderung = useMemo(() => {
    const m = new Map<number, number>();
    jahre.forEach((j, i) => {
      const vor = jahre[i - 1];
      if (vor && vor.einsaetze > 0) m.set(j.jahr, j.einsaetze / vor.einsaetze - 1);
    });
    return m;
  }, [jahre]);

  /** Das Jahrespaar mit dem stärksten Einbruch der gemessenen Einsätze. */
  const einbruch = useMemo(
    () =>
      jahre.reduce<{ von: Jahr; bis: Jahr; rel: number } | null>((best, j, i) => {
        const vor = jahre[i - 1];
        const rel = aenderung.get(j.jahr);
        if (vor === undefined || rel === undefined) return best;
        return best === null || rel < best.rel ? { von: vor, bis: j, rel } : best;
      }, null),
    [jahre, aenderung],
  );

  /* Das gewählte Jahr; ohne Wahl der Einbruch, denn er ist der Befund. */
  const sel =
    jahre.find((j) => j.jahr === wahlJahr) ?? jahre.find((j) => j.jahr === einbruch?.bis.jahr) ?? jahre[jahre.length - 1];
  const selAenderung = sel === undefined ? undefined : aenderung.get(sel.jahr);
  const animAnteil = useCountUp(sel?.anteil ?? 0);
  const animEinsaetze = useCountUp(sel?.einsaetze ?? 0);
  const animAenderung = useCountUp(selAenderung ?? 0);

  const einsatzRows = t.data?.einsatz;
  const bezirke = useMemo(() => {
    const rows = einsatzRows ?? [];
    const jahrMax = Math.max(...rows.map((r) => numOr(r, 'jahr')));
    const out = new Map<string, { brand: number; hilfe: number; rettung: number }>();
    for (const r of rows) {
      if (numOr(r, 'jahr') !== jahrMax) continue;
      const k = r['bezirk'] ?? '';
      const cur = out.get(k) ?? { brand: 0, hilfe: 0, rettung: 0 };
      const v = numOr(r, 'einsaetze');
      if (r['einsatzart'] === 'brand') cur.brand += v;
      else if (r['einsatzart'] === 'hilfeleistung') cur.hilfe += v;
      else if (r['einsatzart'] === 'rettungsdienst') cur.rettung += v;
      out.set(k, cur);
    }
    return { jahr: jahrMax, rows: [...out.entries()].sort((a, b) => sum(b[1]) - sum(a[1])) };
  }, [einsatzRows]);

  if (t.error !== null || t.data === null) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error={t.error} what="Die Ergebnisse des Laufs" />
      </Page>
    );
  }

  const verdicts = t.data.verdicts;
  const vRow = (k: string) => verdicts.find((r) => r['hypothese'] === k);
  const feiertag = vRow('feiertag');
  const ferientag = vRow('ferientag');
  const hitze = vRow('hitzetag');
  const jahreswechsel = vRow('jahreswechsel');

  const tag = t.data.aufloesung.find((r) => numOr(r, 'tiefenanteil') === 1 && numOr(r, 'binbreite') === 1);
  const fensterRows = t.data.aufloesung
    .filter((r) => numOr(r, 'tiefenanteil') === 1)
    .sort((a, b) => numOr(a, 'binbreite') - numOr(b, 'binbreite'));

  const gesamt = bezirke.rows.reduce(
    (s, [, v]) => ({ brand: s.brand + v.brand, hilfe: s.hilfe + v.hilfe, rettung: s.rettung + v.rettung }),
    { brand: 0, hilfe: 0, rettung: 0 },
  );
  const rettungsAnteil = sum(gesamt) > 0 ? gesamt.rettung / sum(gesamt) : null;

  const insgesamt = t.data.vergleiche.filter((r) => r['bereich'] === 'insgesamt');

  const versionen = distinct(t.data.schichten, 'version');
  const version = gewaehlt !== '' && versionen.includes(gewaehlt) ? gewaehlt : (versionen[versionen.length - 1] ?? '');
  const schichtRows = t.data.schichten.filter((r) => r['version'] === version);
  const befundRows = t.data.befunde.filter((r) => r['version'] === version);
  const hantel: DumbbellRow[] = schichtRows.map((r) => ({
    label: human(r['schicht'] ?? ''),
    a: numOr(r, 'anteil_innen'),
    b: numOr(r, 'anteil_aussen'),
  }));

  const jahrIndex = sel === undefined ? 0 : jahre.indexOf(sel);

  return (
    <Page meta={meta} prov={prov.data}>
      {/* ---------- Der Befund steht oben: zwei Linien, ein Jahr zum Wählen ---------- */}
      <Stage split>
        <div>
          <p className="eyebrow">Der Anteil und sein Nenner</p>
          <Punch>
            Der Anteil steigt. Die Zahl der Einsätze, auf der er beruht, <em>fällt</em>.
          </Punch>
          <p className="sub" style={{ marginBottom: '1rem' }}>
            Ein Anteil ist ein Bruch, und ohne den Nenner lässt er sich nicht lesen. Ob die Hilfsfrist besser geworden
            ist oder nur ein anderer Teil der Einsätze gemessen wird, entscheidet der Anteil allein nicht.
          </p>
          {sel !== undefined ? (
            <>
              <div className="controls">
                <label className="control" style={{ flex: '1 1 100%' }}>
                  <span>Jahr</span>
                  <input
                    type="range"
                    min={0}
                    max={jahre.length - 1}
                    step={1}
                    value={jahrIndex}
                    onChange={(e) => setWahlJahr(jahre[Number(e.target.value)]?.jahr ?? null)}
                    aria-valuetext={String(sel.jahr)}
                    style={{ width: '100%', maxWidth: '22rem' }}
                  />
                  <output className="tabular" style={{ fontSize: '2rem', fontWeight: 700, lineHeight: 1.1 }}>
                    {sel.jahr}
                  </output>
                </label>
              </div>
              <div className="grid two" role="status" aria-live="polite">
                <Tile k="Anteil, der das Zeitziel erreicht" v={pct(animAnteil)} />
                <Tile k="Gemessene Einsätze" v={n0(Math.round(animEinsaetze))} />
                <Tile
                  k="Einsätze gegenüber Vorjahr"
                  v={selAenderung === undefined ? '–' : signedPct(animAenderung)}
                  u={selAenderung === undefined ? 'Für das erste Jahr gibt es kein Vorjahr.' : undefined}
                />
              </div>
            </>
          ) : null}
        </div>

        <div>
          <LineChart
            series={[{ name: 'Anteil', points: jahre.map((j) => ({ x: j.jahr, y: j.anteil })) }]}
            formatY={(v) => pct(v, 0)}
            valueName="der gemessenen Einsätze erreichen das Zeitziel"
            height={200}
            caption="Oben: der veröffentlichte Anteil der Einsätze, die das Zeitziel erreichen."
            table={
              <TableView summary="Anteil und gemessene Einsätze je Jahr als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Jahr</th>
                      <th scope="col" className="num">gemessene Einsätze</th>
                      <th scope="col" className="num">Ziel erreicht</th>
                      <th scope="col" className="num">Anteil</th>
                      <th scope="col" className="num">Veränderung der Einsätze zum Vorjahr</th>
                    </tr>
                  </thead>
                  <tbody>
                    {jahre.map((j) => {
                      const a = aenderung.get(j.jahr);
                      return (
                        <tr key={j.jahr}>
                          <td>{j.jahr}</td>
                          <td className="num">{n0(j.einsaetze)}</td>
                          <td className="num">{n0(j.erreicht)}</td>
                          <td className="num">{pct(j.anteil)}</td>
                          <td className="num">{a === undefined ? '–' : signedPct(a)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </TableView>
            }
          />
          <LineChart
            series={[{ name: 'Einsätze', points: jahre.map((j) => ({ x: j.jahr, y: j.einsaetze })) }]}
            formatY={(v) => n0(v)}
            valueName="gemessene Einsätze"
            yFromZero
            height={200}
            caption="Darunter, dieselben Jahre: die Zahl der Einsätze, bei denen die Hilfsfrist überhaupt gemessen wurde. Die Achse beginnt bei null."
          />
        </div>
      </Stage>

      {/* ---------- Mitraten ---------- */}
      <Section
        id="raten"
        title="Und jetzt Sie"
        lead="Sechs Vermutungen wurden an den Einsatzzahlen geprüft. Drei davon dürfen Sie vorab einschätzen."
      >
        <Guess
          id="uc2-feiertag"
          frage="Muss die Feuerwehr an einem gesetzlichen Feiertag mit einem anderen Einsatzbedarf rechnen als an einem vergleichbaren Werktag?"
          hinweis="Geprüft gegen zurückgehaltene Daten und gegen eine absichtlich vertauschte Vermutung. Wer nur im selben Datensatz sucht, findet immer etwas."
          antwort={feiertag?.['verdict']}
          aufloesung={
            <>
              Nein, und das ist ein belegtes Nein, kein „nichts gefunden“. Die Trennschärfe liegt bei{' '}
              {pct(num(feiertag, 'trennschaerfe'), 0)}: Die Datenmenge hätte einen Effekt gefunden, wenn es ihn gäbe.
              Der Schätzbereich des Vorhersagegewinns schließt die Null ein, der Zufallstest liefert p ={' '}
              {n2(num(feiertag, 'p_holm'))}, und der Effekt zeigt sich nicht in jeder zurückgehaltenen Teilmenge. Die
              Feuerwehr muss am Feiertag nicht anders planen als an einem vergleichbaren Werktag. Dasselbe Urteil
              steht beim Niederschlag.
            </>
          }
        />

        <Guess
          id="uc2-ferientag"
          frage="Verschieben Berliner Schulferien den Einsatzbedarf?"
          hinweis="Geprüft wie der Feiertag: gegen zurückgehaltene Daten und gegen eine vertauschte Vermutung."
          antwort={ferientag?.['verdict']}
          aufloesung={
            <>
              Ja. Der Zusammenhang zeigt sich auf zurückgehaltenen Daten und hält dem Zufallstest stand (p ={' '}
              {n2(num(ferientag, 'p_holm'))}). Der Vorhersagegewinn beträgt {gain(num(ferientag, 'vorhersagegewinn'))}{' '}
              nats je Zählung, die Trennschärfe {pct(num(ferientag, 'trennschaerfe'), 0)}. Der Feiertag zeigt, dass ein
              Kalendereintrag nicht automatisch etwas verschiebt. Die Ferien tun es.
            </>
          }
        />

        <Guess
          id="uc2-hitze"
          frage="Verschiebt ein Hitzetag den Einsatzbedarf?"
          hinweis="Als Hitzetag gilt ein Tag über 30 °C. Das Wetter stammt von der Station Tempelhof."
          antwort={hitze?.['verdict']}
          aufloesung={
            <>
              Ja. Hitze verschiebt den Einsatzbedarf nachweisbar: Die Vermutung sagt zurückgehaltene Zählungen besser
              voraus ({gain(num(hitze, 'vorhersagegewinn'))} nats je Zählung) und besteht den Zufallstest (p ={' '}
              {n2(num(hitze, 'p_holm'))}). Auch die Höchsttemperatur selbst und der Jahreswechsel sind nachweisbar
              (Jahreswechsel: {gain(num(jahreswechsel, 'vorhersagegewinn'))} nats je Zählung, p ={' '}
              {n2(num(jahreswechsel, 'p_holm'))}). Von den sechs geprüften Vermutungen sind vier nachweisbar und zwei
              sicher nicht vorhanden: gesetzlicher Feiertag und Niederschlag.
            </>
          }
        />
      </Section>

      {/* ---------- Die Diagramme ---------- */}
      <Section
        id="schichten"
        title="Wo das Ziel seltener erreicht wird"
        lead={
          <>
            Drei Gruppen von Planungsräumen werden mit dem Rest der Stadt verglichen: die <strong>Außenstadt</strong>,
            Planungsräume mit einer <strong>großen Fläche</strong> (über dem Median von 0,81 km²) und solche mit{' '}
            <strong>weiter Anfahrt</strong> (weiter als 1070 m Luftlinie zur nächsten Wache).
          </>
        }
      >
        <div className="card">
          <div className="controls">
            <label className="control">
              <span>Jahr der veröffentlichten Zahlen</span>
              <select value={version} onChange={(e) => setGewaehlt(e.target.value)}>
                {versionen.map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <Dumbbell
            rows={hantel}
            aName="innerhalb der Gruppe"
            bName="außerhalb der Gruppe"
            format={(v) => pct(v)}
            formatDiff={(v) => pp(v)}
            diffName="Abstand"
            caption={`Anteil der Einsätze, die das Zeitziel erreichen, ${version}: innerhalb der Gruppe gegen außerhalb. Die Zahl rechts ist der Abstand in Prozentpunkten (außerhalb minus innerhalb).`}
            table={
              <TableView summary={`Gruppen ${version} als Tabelle`}>
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Gruppe</th>
                      <th scope="col" className="num">Räume innerhalb</th>
                      <th scope="col" className="num">Räume außerhalb</th>
                      <th scope="col" className="num">Anteil innerhalb</th>
                      <th scope="col" className="num">Anteil außerhalb</th>
                      <th scope="col" className="num">Differenz</th>
                    </tr>
                  </thead>
                  <tbody>
                    {schichtRows.map((r, i) => (
                      <tr key={i}>
                        <th scope="row" style={{ fontWeight: 600 }}>{human(r['schicht'] ?? '')}</th>
                        <td className="num">{n0(num(r, 'n_innen'))}</td>
                        <td className="num">{n0(num(r, 'n_aussen'))}</td>
                        <td className="num">{pct(num(r, 'anteil_innen'))}</td>
                        <td className="num">{pct(num(r, 'anteil_aussen'))}</td>
                        <td className="num">{pp(num(r, 'differenz'))}</td>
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
      <Section id="nachlesen" title="Zum Nachlesen">
        {einbruch ? (
          <More summary="Was der Einbruch der gemessenen Einsätze heißt">
            <p className="small" style={{ marginTop: 0 }}>
              Der Anteil steigt genau dann, wenn die Zahl der gemessenen Einsätze fällt: von {einbruch.von.jahr} auf{' '}
              {einbruch.bis.jahr} um {signedPct(einbruch.rel)}, also von {n0(einbruch.von.einsaetze)} auf{' '}
              {n0(einbruch.bis.einsaetze)}. Der Anteil stieg im selben Zeitraum von {pct(einbruch.von.anteil)} auf{' '}
              {pct(einbruch.bis.anteil)}. Ein Vergleich der Anteile vergleicht dann keine gleiche Grundgesamtheit.
            </p>
          </More>
        ) : null}

        <More summary="Für die Planung taugt die Jahreszeit, nicht das Datum">
          <p className="small muted" style={{ marginTop: 0 }}>
            Wiederholt sich der Einsatzbedarf eines einzelnen Kalendertags von einem Jahr zum nächsten? Das Maß
            „Übereinstimmung“ geht von 0 % (keine) bis 100 % (identisch). Je breiter das Zeitfenster, desto mehr gleicht
            sich der Zufall aus.
          </p>
<div>
          <div className="grid four">
            <Tile
              k="Übereinstimmung eines einzelnen Kalendertags"
              v={pct(num(tag, 'uebereinstimmung'), 0)}
              u="zwischen zwei Jahren; der einzelne Tag wiederholt sich kaum"
            />
          </div>
          <BarProfile
            data={fensterRows.map((r) => ({
              label: `${n0(num(r, 'binbreite'))} ${num(r, 'binbreite') === 1 ? 'Tag' : 'Tage'}`,
              value: numOr(r, 'uebereinstimmung') * 100,
            }))}
            format={(v) => `${n0(v)} %`}
            valueName="Übereinstimmung zwischen zwei Jahren"
            caption="Auch bei breiteren Zeitfenstern bleibt die Übereinstimmung begrenzt: Verlässlich ist das grobe Muster der Jahreszeit, nicht der einzelne Kalendertag."
            table={
              <TableView summary="Übereinstimmung nach Zeitfenster als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Zeitfenster</th>
                      <th scope="col" className="num">Übereinstimmung</th>
                      <th scope="col" className="num">Unsicherheit (95 %)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {fensterRows.map((r, i) => (
                      <tr key={i}>
                        <td>{n0(num(r, 'binbreite'))} {num(r, 'binbreite') === 1 ? 'Tag' : 'Tage'}</td>
                        <td className="num">{pct(num(r, 'uebereinstimmung'), 0)}</td>
                        <td className="num">{pct(num(r, 'ci_lo'), 0)} bis {pct(num(r, 'ci_hi'), 0)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>
        </More>

        <More summary="Alle sechs geprüften Vermutungen, die vier möglichen Antworten und was sie bedeuten">
          <VerdictMatrix
            rowHeader="geprüfte Vermutung"
            columns={['Antwort', 'Trennschärfe', 'Vorhersagegewinn', 'Zufallstest (korrigiert)']}
            rows={verdicts.map((r) => ({
              label: human(r['hypothese'] ?? ''),
              cells: [
                <Verdict value={r['verdict']} />,
                <span className="tabular">{pct(num(r, 'trennschaerfe'), 0)}</span>,
                <span className="tabular small">{gain(num(r, 'vorhersagegewinn'))} nats je Zählung</span>,
                <span className="tabular small">p = {n2(num(r, 'p_holm'))}</span>,
              ],
            }))}
            caption="Trennschärfe: die Chance, einen Effekt dieser Größe zu finden, wenn es ihn gibt. Vorhersagegewinn: wie viel besser die Vermutung zurückgehaltene Zählungen vorhersagt. Zufallstest: dieselbe Rechnung mit absichtlich vertauschter Vermutung; ein kleiner Wert p heißt, dass die echte Vermutung deutlich besser abschneidet."
          />
          <VerdictLegend />
        </More>

        <More summary="Von Jahr zu Jahr: Jeder Jahresvergleich der Anteile, geprüft">
          <p className="small muted">
            „Nachweisbar“ heißt: Der Unterschied ist größer, als der Zufall erklären kann. Es sagt nicht, dass die
            Vergleichsgrundlage gleich ist – deshalb steht rechts, wie sich die Zahl der gemessenen Einsätze verändert
            hat.
          </p>
          <VerdictMatrix
            rowHeader="Jahresvergleich"
            columns={['Anteil vorher → nachher', 'Differenz', 'Antwort', 'Richtung', 'gemessene Einsätze']}
            rows={insgesamt.map((r) => {
              const hin = r['hinweise'] ?? '';
              const besser = hin.includes('Verbesserung');
              const schlechter = hin.includes('Verschlechterung');
              const nach = num(r, 'kandidat');
              const a = nach === null ? undefined : aenderung.get(nach);
              return {
                label: `${r['referenz'] ?? ''} → ${r['kandidat'] ?? ''}`,
                cells: [
                  <span className="tabular">
                    {pct(num(r, 'anteil_referenz'))} → {pct(num(r, 'anteil_kandidat'))}
                  </span>,
                  <span className="tabular">{pp(num(r, 'differenz'))}</span>,
                  <Verdict value={r['verdict']} />,
                  <span>{besser ? '▲ Verbesserung' : schlechter ? '▼ Verschlechterung' : 'keine Richtung'}</span>,
                  <span className="tabular small">{a === undefined ? '–' : signedPct(a)}</span>,
                ],
              };
            })}
            caption={
              <>
                Die Jahresvergleiche rechnen mit einem Durchschnitt über die Planungsräume, deshalb weichen die Anteile
                leicht von den veröffentlichten Gesamtanteilen oben ab. Starke Änderungen der Einsatzzahl in der letzten
                Spalte sind ein Warnzeichen: Dann vergleicht die Tabelle zwei unterschiedliche Grundgesamtheiten.
              </>
            }
          />
        </More>

        <More summary={`Befunde der Gruppen für ${version}: Antwort, Trennschärfe, Abstand`}>
          <VerdictMatrix
            rowHeader={`Befund ${version}`}
            columns={['Antwort', 'Trennschärfe', 'Abstand']}
            rows={befundRows.map((r) => {
              const innen = num(r, 'anteil_innen');
              const aussen = num(r, 'anteil_aussen');
              return {
                label: human(r['schicht'] ?? ''),
                cells: [
                  <Verdict value={r['verdict']} />,
                  <span className="tabular">{pct(num(r, 'trennschaerfe'), 0)}</span>,
                  <span className="tabular small">
                    {innen !== null && aussen !== null ? pp(innen - aussen) : '–'} innerhalb gegenüber außerhalb
                  </span>,
                ],
              };
            })}
            caption="Zu jedem Jahr gibt es nur einen Durchgang, also keine Wiederholungsprüfung. Die Antwort „nachweisbar“ heißt hier: Der Unterschied hält dem Zufallstest stand und zeigt sich auf zurückgehaltenen Planungsräumen."
          />
          <p className="small muted">Das Jahr wählen Sie im Diagramm „Wo das Ziel seltener erreicht wird“.</p>
          <p className="small muted" style={{ marginTop: 0 }}>
          Über alle Jahre und Gruppen liegt der Abstand zwischen {n1(
            Math.min(...t.data.schichten.map((r) => Math.abs(numOr(r, 'differenz')) * 100)),
          )}{' '}
          und {n1(Math.max(...t.data.schichten.map((r) => Math.abs(numOr(r, 'differenz')) * 100)))} Prozentpunkten. In allen Jahren wird
          das Ziel in diesen Gruppen seltener erreicht, auch in den Jahren, in denen der Gesamtanteil steigt.
        </p>
        </More>

        <More summary={`Einsätze je Bezirk ${bezirke.jahr}`}>
          <p className="small muted" style={{ marginTop: 0 }}>
            {rettungsAnteil !== null ? (
              <>
                Der Rettungsdienst macht mit {pct(rettungsAnteil, 0)} aller Einsätze den weitaus größten Teil aus; Brände
                und technische Hilfeleistungen sind vergleichsweise selten.
              </>
            ) : null}
          </p>
          <div className="tbl-wrap">
            <table className="data">
              <caption>Einsätze nach Bezirk und Einsatzart, Jahr {bezirke.jahr}</caption>
              <thead>
                <tr>
                  <th scope="col">Bezirk</th>
                  <th scope="col" className="num">Rettungsdienst</th>
                  <th scope="col" className="num">Hilfeleistung</th>
                  <th scope="col" className="num">Brand</th>
                  <th scope="col" className="num">Anteil Rettungsdienst</th>
                </tr>
              </thead>
              <tbody>
                {bezirke.rows.map(([name, v]) => (
                  <tr key={name}>
                    <th scope="row" style={{ fontWeight: 600 }}>{name}</th>
                    <td className="num">{n0(v.rettung)}</td>
                    <td className="num">{n0(v.hilfe)}</td>
                    <td className="num">{n0(v.brand)}</td>
                    <td className="num">{pct(sum(v) > 0 ? v.rettung / sum(v) : null, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </More>

        <Note k="Rückmeldung:">
          Der veröffentlichte Hilfsfristanteil steigt genau dann, wenn die Zahl der gemessenen Einsätze fällt
          {einbruch ? (
            <>
              {' '}
              (zwischen {einbruch.von.jahr} und {einbruch.bis.jahr} um {signedPct(einbruch.rel)})
            </>
          ) : null}
          . Ohne den Nenner daneben ist der Anteil nicht lesbar. Wir bitten darum, die Zahl der gemessenen Einsätze
          immer zusammen mit dem Anteil zu veröffentlichen und zu erklären, warum und wie sich der Kreis der gemessenen
          Einsätze geändert hat.
        </Note>

        <GuessSummary prefix="uc2" gesamt={3} />
      </Section>
    </Page>
  );
}

function sum(v: { brand: number; hilfe: number; rettung: number }): number {
  return v.brand + v.hilfe + v.rettung;
}

createRoot(document.getElementById('root')!).render(<Uc2 />);
