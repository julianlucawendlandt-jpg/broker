/** Use Case 1 – Radverkehr: Wie lange muss Berlin zählen, damit eine Veränderung belegbar ist?
 *
 *  Aufbau der Seite: Das Bedienbare steht oben. Erst danach kommt Text, und der meiste Text
 *  steckt in Klappfächern. Vor jeder Antwort darf der Lesende selbst tippen. */
import { useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { caseById } from '../shared/cases';
import { useProvenance, useTables } from '../shared/data';
import { euro, gain, human, n0, n1, pct } from '../shared/format';
import { num, numOr } from '../shared/tsv';
import { useCountUp } from '../shared/motion';
import { Guess, GuessNumber, GuessSummary } from '../shared/guess';
import { More, Note, Page, Punch, Section, Stage, Status, TableView, Tile, Verdict, VerdictLegend } from '../shared/ui';
import { ScatterPlot, VerdictMatrix, type ScatterPoint } from '../shared/charts';

const meta = caseById('uc1');

/** Log-Verhältnis in eine Veränderung in Prozent, wie man sie ausspricht. */
const asPercentChange = (logRatio: number): number => Math.exp(logRatio) - 1;

function Uc1() {
  const prov = useProvenance(meta.dir);
  const t = useTables(meta.dir, {
    verdicts: 'verdicts.tsv',
    frontier: 'frontier.tsv',
    prognose: 'prognose.tsv',
    stellen: 'zaehlstellen.tsv',
  });

  /** Zielgröße: Welche Veränderung soll nachweisbar sein? */
  const [zielProzent, setZielProzent] = useState(12);

  const frontier = t.data?.frontier ?? [];
  const designs = useMemo(
    () =>
      frontier
        .map((r) => ({
          zaehlstellen: numOr(r, 'zaehlstellen'),
          wochen: numOr(r, 'wochen'),
          trennschaerfe: numOr(r, 'trennschaerfe'),
          mdePct: asPercentChange(numOr(r, 'kleinster_nachweisbarer_effekt')),
          kosten: numOr(r, 'kosten'),
        }))
        .sort((a, b) => a.kosten - b.kosten),
    [frontier],
  );

  const guenstigster = designs.find((d) => d.mdePct <= zielProzent / 100) ?? null;

  /* Die Kennzahlen des gewählten Entwurfs zählen auf ihren neuen Stand, statt umzuspringen. */
  const animStellen = useCountUp(guenstigster?.zaehlstellen ?? 0);
  const animWochen = useCountUp(guenstigster?.wochen ?? 0);
  const animKosten = useCountUp(guenstigster?.kosten ?? 0);
  const animPower = useCountUp(guenstigster?.trennschaerfe ?? 0);

  if (t.error !== null || t.data === null) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error={t.error} what="Die Ergebnisse des Laufs" />
      </Page>
    );
  }

  const p = t.data.prognose[0];
  const benoetigt = num(p, 'benoetigte_einheiten') ?? 10;
  const vorhanden = num(p, 'einheiten') ?? 0;
  const effekt = num(p, 'effekt');

  const punkte: ScatterPoint[] = designs.map((d) => ({
    x: d.kosten,
    y: d.mdePct * 100,
    label: `${n0(d.zaehlstellen)} Zählstellen × ${n0(d.wochen)} ${d.wochen === 1 ? 'Woche' : 'Wochen'}`,
    group: d.mdePct <= zielProzent / 100 ? 'reicht für das Ziel' : 'reicht nicht',
    pick: guenstigster !== null && d === guenstigster,
  }));

  const vMap = new Map(t.data.verdicts.map((r) => [r['hypothese'], r]));

  return (
    <Page meta={meta} prov={prov.data}>
      {/* ---------- Das Instrument steht oben ---------- */}
      <Stage split>
        <div>
          <p className="eyebrow">Der Planungsrechner</p>
          <Punch>
            Sagen Sie, was nachweisbar sein soll. Die Daten sagen, <em>was es kostet</em>.
          </Punch>
          <p className="sub" style={{ marginBottom: '1rem' }}>
            Zu klein geplant heißt am Ende „kein Effekt nachweisbar“ – und das sagt dann nichts über den Radverkehr,
            sondern nur über das Budget. Diese Rechnung steht <em>vor</em> der Messung.
          </p>
          <div className="controls">
            <label className="control" style={{ flex: '1 1 100%' }}>
              <span>Nachweisbar sein soll eine Veränderung von</span>
              <input
                type="range"
                min={1}
                max={20}
                step={1}
                value={zielProzent}
                onChange={(e) => setZielProzent(Number(e.target.value))}
                aria-valuetext={`${zielProzent} Prozent`}
                style={{ width: '100%', maxWidth: '22rem' }}
              />
              <output className="tabular" style={{ fontSize: '2rem', fontWeight: 700, lineHeight: 1.1 }}>
                {n0(zielProzent)} %
              </output>
            </label>
          </div>
        </div>

        <div>
          {guenstigster === null ? (
            <div className="card" role="status">
              <p style={{ marginTop: 0 }}>
                <strong>Kein Entwurf im Raster schafft das.</strong>
              </p>
              <p style={{ marginBottom: 0 }} className="small">
                Eine Veränderung von {n0(zielProzent)} % weist keine der {n0(designs.length)} gerechneten Kampagnen
                nach – auch die größte nicht. Das ist kein Fehler, sondern die Antwort: Für so feine Unterschiede müsste
                anders gemessen werden, nicht nur länger.
              </p>
            </div>
          ) : (
            <div className="grid two" role="status" aria-live="polite">
              <Tile k="Zählstellen" v={n0(Math.round(animStellen))} />
              <Tile
                k="Dauer"
                v={
                  <>
                    {n0(Math.round(animWochen))}{' '}
                    <span style={{ fontSize: '.5em', fontWeight: 600 }}>
                      {guenstigster.wochen === 1 ? 'Woche' : 'Wochen'}
                    </span>
                  </>
                }
              />
              <Tile k="Kosten" v={euro(animKosten)} u="Aufbau und Betrieb je Zählstelle" />
              <Tile k="Trennschärfe" v={pct(animPower, 0)} u="Chance, die Veränderung wirklich zu finden" />
            </div>
          )}
        </div>
      </Stage>

      {/* ---------- Mitraten: die eigentliche Überraschung ---------- */}
      <Section
        id="raten"
        title="Und jetzt Sie"
        lead="Bevor die Auswertung ihre Zahlen zeigt: Was würden Sie tippen?"
      >
        <GuessNumber
          id="uc1-einheiten"
          frage={
            <>
              Berlin hat 2024 rund {n0(vorhanden)} Zählstellenwochen ausgewertet. Wie viele davon hätten genügt, um den
              Regeneffekt sicher zu belegen?
            </>
          }
          hinweis="Eine Zählstellenwoche ist eine Zählstelle, eine Kalenderwoche lang. Gesucht ist die Zahl, ab der die Rechnung den Effekt mit 80 % Wahrscheinlichkeit findet."
          min={0}
          max={Math.max(Math.round(vorhanden), 100)}
          step={1}
          start={Math.round(Math.max(vorhanden, 100) / 2)}
          antwort={benoetigt}
          einheit="Zählstellenwochen"
          format={(v) => n0(v)}
          aufloesung={
            <>
              <strong>{n0(benoetigt)} Zählstellenwochen</strong> hätten gereicht – von {n0(vorhanden)} tatsächlich
              ausgewerteten. Das ist die gute Nachricht dieser Seite: Für Effekte dieser Größe misst Berlin bereits weit
              mehr als nötig. Die Frage ist nicht, ob genug gezählt wird, sondern{' '}
              <em>wie klein eine Veränderung sein darf, die man noch sehen will</em>. Deshalb der Regler oben: Je feiner
              das Ziel, desto steiler die Kosten.
            </>
          }
        />

        <Guess
          id="uc1-dunkelheit"
          frage="Lässt sich aus Berlins Zähldaten belegen, dass bei Dunkelheit anders geradelt wird?"
          hinweis="Geprüft gegen zurückgehaltene Zählungen und gegen eine absichtlich vertauschte Vermutung – wer nur im selben Datensatz sucht, findet immer etwas."
          antwort={vMap.get('dunkelheit')?.['verdict']}
          aufloesung={
            <>
              Ja – und zwar bei voller Trennschärfe. Dunkelheit, Regen, Feiertag und Ferientag sind alle vier
              nachweisbar. Bemerkenswert ist weniger das Ergebnis als die Leichtigkeit: Bei dieser Datenmenge ist nicht
              die Frage, <em>ob</em> etwas zu finden ist, sondern ob das Gefundene groß genug ist, um eine Entscheidung
              zu tragen.
            </>
          }
        />
      </Section>

      {/* ---------- Der Zusammenhang, den der Regler abfährt ---------- */}
      <Section
        id="kurve"
        title="Mehr Geld kauft immer weniger Genauigkeit"
        lead="Jeder Punkt ist eine mögliche Kampagne. Links unten ist besser: wenig Geld, kleine Veränderungen trotzdem nachweisbar. Der umrandete Punkt folgt Ihrem Regler."
      >
        <div className="card">
          <ScatterPlot
            points={punkte}
            groups={['reicht für das Ziel', 'reicht nicht']}
            xName="Kosten"
            yName="kleinste nachweisbare Veränderung"
            formatX={(v) => euro(v)}
            formatY={(v) => `${n1(v)} %`}
            caption="Die Kurve flacht schnell ab. Genau das ist die Information, die eine Ausschreibung braucht – und die in keiner Zähldatei steht."
            table={
              <TableView summary={`Alle ${n0(designs.length)} Entwürfe als Tabelle`}>
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col" className="num">Zählstellen</th>
                      <th scope="col" className="num">Wochen</th>
                      <th scope="col" className="num">Kosten</th>
                      <th scope="col" className="num">Trennschärfe</th>
                      <th scope="col" className="num">kleinste nachweisbare Veränderung</th>
                    </tr>
                  </thead>
                  <tbody>
                    {designs.map((d, i) => (
                      <tr key={i}>
                        <td className="num">{n0(d.zaehlstellen)}</td>
                        <td className="num">{n0(d.wochen)}</td>
                        <td className="num">{euro(d.kosten)}</td>
                        <td className="num">{pct(d.trennschaerfe, 0)}</td>
                        <td className="num">{n1(d.mdePct * 100)} %</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>

        <Note k="Was eine Verwaltung davon hat:">
          Die Frage „reicht unser Budget?“ wird beantwortbar, <em>bevor</em> gemessen wird. Der Zieleffekt dieser
          Planung sind {n0(asPercentChange(effekt ?? 0) * 100)} % Unterschied; die vorhandenen Daten belegen bereits
          Veränderungen ab {n1(asPercentChange(numOr(p, 'kleinster_nachweisbarer_effekt')) * 100)} %.
        </Note>
      </Section>

      {/* ---------- Hintergrund, eingeklappt ---------- */}
      <Section id="hintergrund" title="Zum Nachlesen">
        <More summary="Alle vier geprüften Vermutungen mit Trennschärfe und Vorhersagegewinn">
          <VerdictMatrix
            rowHeader="geprüfte Vermutung"
            columns={['Antwort', 'Trennschärfe', 'Vorhersagegewinn']}
            rows={t.data.verdicts.map((r) => ({
              label: human(r['hypothese'] ?? ''),
              cells: [
                <Verdict value={r['verdict']} />,
                <span className="tabular">{pct(num(r, 'trennschaerfe'), 0)}</span>,
                <span className="tabular small">{gain(num(r, 'vorhersagegewinn'))} nats je Zählung</span>,
              ],
            }))}
            caption="Der Vorhersagegewinn sagt, wie viel besser die Vermutung zurückgehaltene Zählungen vorhersagt."
          />
        </More>

        <More summary="Was die vier möglichen Antworten bedeuten">
          <VerdictLegend />
        </More>

        <More summary={`Die ${n0(t.data.stellen.length)} Dauerzählstellen, auf denen das beruht`}>
          <p className="small muted">
            Jede Zählstelle liefert Stundenwerte je Fahrtrichtung. Die zwei Richtungen derselben Stelle sind zwei
            Hälften derselben Messung – keine zweite, unabhängige Messung. Deshalb wird gegen den Jahresvergleich
            geprüft.
          </p>
          <div className="tbl-wrap">
            <table className="data">
              <caption>
                Dauerzählstellen im Lauf 2024, Quelle: Senatsverwaltung für Umwelt, Mobilität, Verbraucher- und
                Klimaschutz
              </caption>
              <thead>
                <tr>
                  <th scope="col">Zählstelle</th>
                  <th scope="col">Bezirk</th>
                  <th scope="col">Richtungen</th>
                  <th scope="col">Daten seit</th>
                </tr>
              </thead>
              <tbody>
                {t.data.stellen.map((r) => (
                  <tr key={r['segment_id']}>
                    <td>{r['name']}</td>
                    <td>{r['bezirk']}</td>
                    <td className="muted small">{r['richtungen'] === 'lft+rgt' ? 'beide' : 'nur eine'}</td>
                    <td className="tabular small">{(r['erste_daten'] ?? '').split('-').reverse().join('.')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </More>

        <Note k="Rückmeldung an die datenhaltende Stelle:">
          Eine leere Richtungsspalte heißt einmal „diese Richtung existiert nicht“ und einmal „keine Messung“ – welche
          von beiden, steht nur in den Metadaten. Ein Ausfallkennzeichen in der Datei selbst würde die 17 % verworfenen
          Wochen erklärbar machen. Außerdem antwortet die katalogisierte Gesamtdatei automatisierten Abrufen mit HTTP
          403; gelesen wurde deshalb die Spiegelung des bürgerwissenschaftlichen Projekts „Berlin zählt Mobilität“.
        </Note>

        <GuessSummary prefix="uc1" gesamt={2} />
      </Section>
    </Page>
  );
}

createRoot(document.getElementById('root')!).render(<Uc1 />);
