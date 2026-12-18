/** Use Case 4 – Unfälle: Wen trifft es im Dunkeln – über den Verkehr hinaus, der ohnehin da war? */
import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { caseById } from '../shared/cases';
import { distinct, useProvenance, useTables } from '../shared/data';
import { hourLabel, human, monthName, n0, pct, pp } from '../shared/format';
import { num, numOr, type Row } from '../shared/tsv';
import { verdict } from '../shared/verdict';
import { useCountUp } from '../shared/motion';
import { Guess, GuessSummary, useGuesses } from '../shared/guess';
import { More, Note, Page, Punch, Section, Stage, Status, TableView, Tile, Verdict, VerdictLegend } from '../shared/ui';
import { BarProfile, LineChart, VerdictMatrix, type BarDatum } from '../shared/charts';

const meta = caseById('uc4');

/** Ab dieser Abweichung (Anteil, 0…1) gilt Polizeiangabe und Rechnung für eine Stunde nicht mehr als übereinstimmend. */
const TOLERANZ = 0.1;

/** „a, b und c“ */
const aufzaehlung = (items: string[]): string =>
  items.length <= 1 ? (items[0] ?? '') : `${items.slice(0, -1).join(', ')} und ${items[items.length - 1] ?? ''}`;

/** Kurzname für die Knopfreihe; die vollen Bezeichnungen stehen in der Tabelle. */
const KURZ: Record<string, string> = {
  rad: 'Rad',
  fuss: 'Fuß',
  krad: 'Kraftrad',
  schwer: 'Schwere Folgen',
  alle: 'Alle zusammen',
};

/** Welche Tipprunde die Antwort auf „Dunkelheit“ einer Gruppe zurückhält. Fußgänger warten auf die erste Runde, schwere Folgen auf die letzte. */
const TIPP_ID: Record<string, string> = {
  rad: 'uc4-dunkel-rad',
  fuss: 'uc4-dunkel-rad',
  krad: 'uc4-dunkel-krad',
  schwer: 'uc4-dunkel-alle',
  alle: 'uc4-dunkel-alle',
};

const findCell = (rows: Row[], gruppe: string, hypothese: string): Row | undefined =>
  rows.find((r) => r['gruppe'] === gruppe && r['hypothese'] === hypothese);

/** Eine Zelle der Antwortmatrix: Abzeichen plus Trennschärfe; „nicht geprüft“ mit Grund. */
function VerdictCell({ row }: { row: Row | undefined }) {
  if (row === undefined) return <span className="muted">–</span>;
  const raw = row['verdict'] ?? '';
  if (raw === 'NOT_EVALUATED') {
    return (
      <div>
        <span className="muted">nicht geprüft</span>
        <div className="small muted">Grund: {row['grund']}</div>
      </div>
    );
  }
  const trennschaerfe = num(row, 'trennschaerfe');
  return (
    <div>
      <Verdict value={raw} />
      {trennschaerfe !== null ? <div className="small muted">Trennschärfe {pct(trennschaerfe, 0)}</div> : null}
    </div>
  );
}

function Uc4() {
  const prov = useProvenance(meta.dir);
  const t = useTables(meta.dir, {
    verdicts: 'verdicts.tsv',
    jahre: 'verdicts_jahre.tsv',
    profil: 'stundenprofil.tsv',
    gruppen: 'gruppenkurve.tsv',
    licht: 'lichtvergleich.tsv',
  });

  const [gewaehlterMonat, setGewaehlterMonat] = useState<number | null>(null);
  const [gewaehlteGruppe, setGewaehlteGruppe] = useState('rad');
  const guesses = useGuesses();

  /* Kennzahlen der gewählten Gruppe: sie zählen auf ihren neuen Stand, statt umzuspringen. */
  const gruppenZeilen = t.data?.gruppen ?? [];
  const aktiveGruppe = gruppenZeilen.some((r) => r['gruppe'] === gewaehlteGruppe)
    ? gewaehlteGruppe
    : (gruppenZeilen[0]?.['gruppe'] ?? gewaehlteGruppe);
  const aktiveZeile = gruppenZeilen.find((r) => r['gruppe'] === aktiveGruppe);
  const animUnfaelle = useCountUp(num(aktiveZeile, 'gezaehlt') ?? 0);
  const animEinheiten = useCountUp(num(aktiveZeile, 'einheiten') ?? 0);
  const animAnteil = useCountUp(num(aktiveZeile, 'anteil_gruppe') ?? 0);

  if (t.error !== null || t.data === null) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error={t.error} what="Die Ergebnisse des Laufs" />
      </Page>
    );
  }

  const { verdicts, jahre, profil, gruppen, licht } = t.data;

  /* ---------- Stundenprofil ---------- */
  const stunden = profil
    .map((r) => ({
      stunde: numOr(r, 'stunde'),
      gezaehlt: numOr(r, 'gezaehlt'),
      vergleich: numOr(r, 'vergleichsgruppe'),
      anteil: numOr(r, 'anteil_gruppe'),
    }))
    .sort((a, b) => a.stunde - b.stunde);
  const summeRad = stunden.reduce((s, h) => s + h.gezaehlt, 0);
  const summeAlle = stunden.reduce((s, h) => s + h.gezaehlt + h.vergleich, 0);
  const meisteStunde = stunden.reduce<(typeof stunden)[number] | null>(
    (best, h) => (best === null || h.gezaehlt > best.gezaehlt ? h : best),
    null,
  );
  const hoechsterAnteil = stunden.reduce<(typeof stunden)[number] | null>(
    (best, h) => (best === null || h.anteil > best.anteil ? h : best),
    null,
  );

  const absolutDaten: BarDatum[] = stunden.map((h) => ({
    label: hourLabel(h.stunde),
    value: h.gezaehlt,
    mark: meisteStunde !== null && h.stunde === meisteStunde.stunde,
    tip: `${n0(h.vergleich)} Unfälle anderer Art in dieser Stunde`,
  }));
  const anteilDaten: BarDatum[] = stunden.map((h) => ({
    label: hourLabel(h.stunde),
    value: h.anteil,
    mark: hoechsterAnteil !== null && h.stunde === hoechsterAnteil.stunde,
    tip: `${n0(h.gezaehlt)} von ${n0(h.gezaehlt + h.vergleich)} Unfällen`,
  }));
  const formatAnteil = (v: number): string => pct(v, Math.abs(v * 100 - Math.round(v * 100)) < 1e-9 ? 0 : 1);

  const profilTabelle = (summary: string) => (
    <TableView summary={summary}>
      <table className="data">
        <thead>
          <tr>
            <th scope="col">Stunde</th>
            <th scope="col" className="num">Radunfälle</th>
            <th scope="col" className="num">alle übrigen Unfälle</th>
            <th scope="col" className="num">Anteil der Radunfälle</th>
          </tr>
        </thead>
        <tbody>
          {stunden.map((h) => (
            <tr key={h.stunde}>
              <th scope="row" style={{ fontWeight: 500 }}>{hourLabel(h.stunde)}</th>
              <td className="num">{n0(h.gezaehlt)}</td>
              <td className="num">{n0(h.vergleich)}</td>
              <td className="num">{pct(h.anteil, 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableView>
  );

  /* ---------- Gruppen ---------- */
  const gruppenSchluessel = distinct(gruppen, 'gruppe');
  const hypothesen = distinct(gruppen, 'hypothese');
  const bezeichnung = (g: string): string => gruppen.find((r) => r['gruppe'] === g)?.['bezeichnung'] ?? g;
  const gezaehltVon = (g: string): number | null => num(gruppen.find((r) => r['gruppe'] === g), 'gezaehlt');

  const radDunkel = findCell(gruppen, 'rad', 'dunkel_anteil');
  const kradDunkel = findCell(gruppen, 'krad', 'dunkel_anteil');
  const schwerDunkel = findCell(gruppen, 'schwer', 'dunkel_anteil');
  const alleDunkel = findCell(gruppen, 'alle', 'dunkel_anteil');
  const alleAntwort = verdict(alleDunkel?.['verdict']);
  const teilGruppen = gruppenSchluessel.filter((g) => g !== 'alle');
  const dunkelAntwort = (g: string) => verdict(findCell(gruppen, g, 'dunkel_anteil')?.['verdict']);
  const abweichend = teilGruppen.filter((g) => dunkelAntwort(g).key !== alleAntwort.key);
  const gleich = teilGruppen.filter((g) => dunkelAntwort(g).key === alleAntwort.key);
  const nachweisbar = teilGruppen.filter((g) => dunkelAntwort(g).key === 'RECOVERABLE');

  /* Die Antwort zur Dunkelheit bleibt auf der Bühne verdeckt, bis die zugehörige Tipprunde beantwortet ist. */
  const gesperrt = (g: string): boolean => guesses[TIPP_ID[g] ?? 'uc4-dunkel-rad'] === undefined;
  const hypothesenGeordnet = [...hypothesen].sort(
    (a, b) => Number(b === 'dunkel_anteil') - Number(a === 'dunkel_anteil'),
  );

  /* ---------- Zurückgehaltene Bezirke gegen Jahrgänge ---------- */
  const halten = verdicts.filter((r) => {
    const j = jahre.find((o) => o['hypothese'] === r['hypothese']);
    return verdict(r['verdict']).key === 'RECOVERABLE' && verdict(j?.['verdict']).key === 'RECOVERABLE';
  });

  /* ---------- Lichtangabe gegen Sonnenstand ---------- */
  const lichtZeilen = licht.map((r) => ({
    monat: numOr(r, 'monat'),
    stunde: numOr(r, 'stunde'),
    polizei: numOr(r, 'polizei_dunkelheit'),
    berechnet: numOr(r, 'berechnet_dunkel'),
    differenz: numOr(r, 'differenz'),
  }));
  type LichtZeile = (typeof lichtZeilen)[number];
  const monate = [...new Set(lichtZeilen.map((l) => l.monat))].sort((a, b) => a - b);
  const monat = gewaehlterMonat ?? monate[0] ?? 1;
  const imMonat = lichtZeilen.filter((l) => l.monat === monat).sort((a, b) => a.stunde - b.stunde);
  const groessteAbweichung = imMonat.reduce<LichtZeile | null>(
    (best, l) => (best === null || Math.abs(l.differenz) > Math.abs(best.differenz) ? l : best),
    null,
  );

  const uebereinstimmend = lichtZeilen.filter((l) => Math.abs(l.differenz) < TOLERANZ).length;
  const anteilUebereinstimmend = lichtZeilen.length === 0 ? null : uebereinstimmend / lichtZeilen.length;
  const mittlereAbweichungJeStunde = new Map<number, { summe: number; anzahl: number }>();
  for (const l of lichtZeilen) {
    const alt = mittlereAbweichungJeStunde.get(l.stunde) ?? { summe: 0, anzahl: 0 };
    mittlereAbweichungJeStunde.set(l.stunde, { summe: alt.summe + Math.abs(l.differenz), anzahl: alt.anzahl + 1 });
  }
  const schwierigeStunden = [...mittlereAbweichungJeStunde.entries()]
    .map(([stunde, v]) => ({ stunde, mittel: v.summe / v.anzahl }))
    .filter((h) => h.mittel >= TOLERANZ)
    .sort((a, b) => a.stunde - b.stunde);

  const lichtTabelle = (
    <TableView summary={`Die 24 Stunden im ${monthName(monat)} als Tabelle`}>
      <table className="data">
        <thead>
          <tr>
            <th scope="col">Stunde</th>
            <th scope="col" className="num">Lichtangabe der Polizei</th>
            <th scope="col" className="num">berechneter Sonnenstand</th>
            <th scope="col" className="num">Differenz</th>
          </tr>
        </thead>
        <tbody>
          {imMonat.map((l) => (
            <tr key={l.stunde}>
              <th scope="row" style={{ fontWeight: 500 }}>{hourLabel(l.stunde)}</th>
              <td className="num">{pct(l.polizei, 0)}</td>
              <td className="num">{pct(l.berechnet, 0)}</td>
              <td className="num">{pp(l.differenz, 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableView>
  );

  return (
    <Page meta={meta} prov={prov.data}>
      {/* ---------- Das Bedienbare steht oben ---------- */}
      <Stage split>
        <div>
          <p className="eyebrow">Fünf Gruppen von Unfällen</p>
          <Punch>
            Dieselbe Frage, fünf Gruppen. <em>Klicken Sie durch.</em>
          </Punch>
          <p className="sub" style={{ marginBottom: '1rem' }}>
            Sagt die Dunkelheit voraus, wann im Tag die Unfälle einer Gruppe liegen – über den Verkehr hinaus, der in
            dieser Stunde ohnehin da war? Die Antwort zur Dunkelheit hält die Seite zurück, bis Sie unten getippt haben.
          </p>
          <div className="controls">
            <div className="control" style={{ flex: '1 1 100%' }}>
              <span id="gruppe-label">Gruppe von Unfällen</span>
              <div className="seg" role="group" aria-labelledby="gruppe-label">
                {gruppenSchluessel.map((g) => (
                  <button
                    key={g}
                    type="button"
                    aria-pressed={g === aktiveGruppe}
                    aria-label={bezeichnung(g)}
                    onClick={() => setGewaehlteGruppe(g)}
                  >
                    {KURZ[g] ?? bezeichnung(g)}
                  </button>
                ))}
              </div>
            </div>
          </div>
          <div className="grid three" style={{ marginTop: '1rem' }} role="status" aria-live="polite">
            <Tile k="Unfälle" v={n0(Math.round(animUnfaelle))} />
            <Tile k="Bezirksmonate" v={n0(Math.round(animEinheiten))} />
            <Tile k="Anteil" v={pct(animAnteil, 0)} u="aller Unfälle" />
          </div>
        </div>

        <div>
          <p className="small muted" style={{ margin: '0 0 .5rem' }}>
            {bezeichnung(aktiveGruppe)}
          </p>
          <div className="tbl-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Vermutung</th>
                  <th scope="col">Antwort dieser Gruppe</th>
                </tr>
              </thead>
              <tbody>
                {hypothesenGeordnet.map((h) => {
                  const verdeckt = h === 'dunkel_anteil' && gesperrt(aktiveGruppe);
                  const zeile = findCell(gruppen, aktiveGruppe, h);
                  const tr = num(zeile, 'trennschaerfe');
                  return (
                    <tr key={h}>
                      <th scope="row" style={{ fontWeight: h === 'dunkel_anteil' ? 700 : 500 }}>
                        {human(h)}
                      </th>
                      <td>
                        {verdeckt ? (
                          <span className="muted small">
                            verdeckt – <a href="#raten">erst unten tippen</a>
                          </span>
                        ) : zeile?.['verdict'] === 'NOT_EVALUATED' ? (
                          <VerdictCell row={zeile} />
                        ) : (
                          <>
                            <Verdict value={zeile?.['verdict']} />
                            {tr !== null ? <span className="small muted"> Trennschärfe {pct(tr, 0)}</span> : null}
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      </Stage>

      {/* ---------- Mitraten: dieselbe Frage, mehrmals ---------- */}
      <Section
        id="raten"
        title="Und jetzt Sie"
        lead="Dreimal dieselbe Frage für andere Gruppen: Sagt die berechnete Dunkelheit je Stunde die Unfälle vorher – über den Verkehr hinaus, der in der Stunde ohnehin da war?"
      >
        <Guess
          id="uc4-dunkel-rad"
          frage="Sagt die Dunkelheit Radunfälle vorher, über den Verkehr hinaus?"
          hinweis={
            <>
              Geprüft an {n0(num(radDunkel, 'gezaehlt'))} Radunfällen aus {n0(num(radDunkel, 'einheiten'))} Bezirksmonaten.
            </>
          }
          antwort={radDunkel?.['verdict']}
          aufloesung={
            <>
              Ja, bei einer Trennschärfe von {pct(num(radDunkel, 'trennschaerfe'), 0)}. Die Dunkelheit erklärt, wann
              Radunfälle passieren – nicht bloß, dass dann viel Verkehr ist. Merken Sie sich diese Antwort: Gleich wird
              dieselbe Frage anders beantwortet.
            </>
          }
        />

        <Guess
          id="uc4-dunkel-krad"
          frage="Dieselbe Frage für Kraftradunfälle: Sagt die Dunkelheit sie vorher?"
          hinweis={
            <>
              Geprüft an {n0(num(kradDunkel, 'gezaehlt'))} Unfällen aus {n0(num(kradDunkel, 'einheiten'))}{' '}
              Bezirksmonaten, genauso wie bei Rad.
            </>
          }
          antwort={kradDunkel?.['verdict']}
          aufloesung={
            <>
              Sicher nicht vorhanden. Die Trennschärfe liegt bei {pct(num(kradDunkel, 'trennschaerfe'), 0)}: Die Daten
              hätten einen Zusammenhang gefunden, wenn es ihn gäbe. Ein Kraftradunfall liegt im Tag also nicht anders,
              als es der übrige Verkehr der Stunde erwarten lässt. Die feste Nachtspanne dagegen ist bei Kraftrad{' '}
              {verdict(findCell(gruppen, 'krad', 'nachtstunden')?.['verdict']).label}.
            </>
          }
        />

        <Guess
          id="uc4-dunkel-alle"
          frage="Und alle Unfälle in einem Topf, wie ein gewöhnliches Dashboard sie zeigt?"
          hinweis={
            <>
              {n0(num(alleDunkel, 'gezaehlt'))} Unfälle, ohne Vergleichsgruppe.
            </>
          }
          antwort={alleDunkel?.['verdict']}
          aufloesung={
            <>
              {alleAntwort.label[0]?.toUpperCase()}
              {alleAntwort.label.slice(1)}, bei einer Trennschärfe von {pct(num(alleDunkel, 'trennschaerfe'), 0)}.
              Dieselbe Antwort gilt nur für: {gleich.length === 0 ? 'keine Gruppe' : aufzaehlung(gleich.map((g) => bezeichnung(g)))}.
              Eine andere Antwort gilt für:{' '}
              {abweichend.length === 0 ? 'keine Gruppe' : aufzaehlung(abweichend.map((g) => bezeichnung(g)))}.{' '}
              <strong>
                Wer alles zusammenwirft, übersieht, was bei{' '}
                {nachweisbar.length === 0 ? 'keiner Gruppe' : aufzaehlung(nachweisbar.map((g) => KURZ[g] ?? bezeichnung(g)))}{' '}
                nachweisbar ist.
              </strong>{' '}
              Bei {bezeichnung('schwer')} ({n0(num(schwerDunkel, 'gezaehlt'))} Unfälle, Trennschärfe{' '}
              {pct(num(schwerDunkel, 'trennschaerfe'), 0)}) lautet die Antwort „{verdict(schwerDunkel?.['verdict']).label}“:
              weder belegt noch ausgeschlossen, eine Aussage über die Datenmenge und nicht über Berlin.
            </>
          }
        />
      </Section>

      {/* ---------- Das Stundenprofil ---------- */}
      <Section
        id="profil"
        title="Welcher Anteil der Unfälle einer Stunde ist ein Radunfall?"
        lead={
          <>
            Von {n0(summeAlle)} Unfällen mit Personenschaden hatten {n0(summeRad)} eine Fahrradbeteiligung.
          </>
        }
      >
        <div className="card">
          <BarProfile
            data={anteilDaten}
            format={formatAnteil}
            valueName="aller Unfälle dieser Stunde"
            baseName="Anteil Radunfälle"
            markName="Höchststand"
            everyNthLabel={3}
            caption={
              hoechsterAnteil === null ? undefined : (
                <>
                  Zwischen {hourLabel(hoechsterAnteil.stunde)} sind {pct(hoechsterAnteil.anteil, 1)} aller Unfälle
                  Radunfälle – obwohl dort absolut nicht die meisten Unfälle passieren. Der Morgenberufsverkehr ist eine
                  Fahrradstunde.
                </>
              )
            }
            table={profilTabelle('Anteil je Stunde als Tabelle')}
          />
        </div>
      </Section>

      {/* ---------- Hintergrund, eingeklappt ---------- */}
      <Section id="hintergrund" title="Zum Nachlesen">
        <More summary="Gegenprobe auf die Daten selbst: Stimmt die Lichtangabe der Polizei mit dem Sonnenstand überein?">
          <p className="small muted">
            Die Unfalldaten tragen eine erfasste Lichtangabe. Hier steht sie neben dem für denselben Ort und dieselbe
            Stunde berechneten Sonnenstand. Wählen Sie einen Monat.
          </p>
          <div>
          <div className="controls">
            <label className="control">
              <span>Monat</span>
              <select value={monat} onChange={(e) => setGewaehlterMonat(Number(e.target.value))}>
                {monate.map((m) => (
                  <option key={m} value={m}>
                    {monthName(m)}
                  </option>
                ))}
              </select>
            </label>
            {groessteAbweichung === null ? (
              <p role="status" style={{ margin: 0 }}>Für diesen Monat liegen keine Werte vor.</p>
            ) : (
              <p role="status" className="small" style={{ margin: 0, flex: '1 1 20rem' }}>
                <strong>Größte Abweichung im {monthName(monat)}: {pp(groessteAbweichung.differenz, 0)}</strong> um{' '}
                {hourLabel(groessteAbweichung.stunde)} (Polizei {pct(groessteAbweichung.polizei, 0)}, Rechnung{' '}
                {pct(groessteAbweichung.berechnet, 0)}). In {pct(anteilUebereinstimmend, 0)} aller Monats-Stunden liegen
                beide Angaben weniger als {n0(TOLERANZ * 100)} Prozentpunkte auseinander.
              </p>
            )}
          </div>

          <LineChart
            series={[
              { name: 'Polizei', points: imMonat.map((l) => ({ x: l.stunde, y: l.polizei })) },
              { name: 'berechnet', points: imMonat.map((l) => ({ x: l.stunde, y: l.berechnet })) },
            ]}
            formatY={(v) => pct(v, 0)}
            formatX={(v) => String(v)}
            valueName="Dunkelheit"
            yFromZero
            caption={`Anteil der Dunkelheit je Stunde im ${monthName(monat)}; waagerecht der Beginn der Stunde. „Polizei“: erfasste Lichtangabe, „berechnet“: Sonnenstand, über die Tage des Monats gemittelt.`}
            table={lichtTabelle}
          />
          </div>
        </More>

        <More summary="Wie viele Radunfälle passieren in jeder Stunde? (absolute Zahlen)">
          <p className="small muted">
            Beide Blicke zeigen dieselben Unfälle. Die absolute Zahl folgt dem Verkehr; der Anteil darüber zeigt, wann ein
            Unfall am ehesten ein Radunfall ist.
          </p>
          <BarProfile
            data={absolutDaten}
            format={n0}
            valueName="Radunfälle"
            baseName="Radunfälle"
            markName="Höchststand"
            everyNthLabel={3}
            caption={
              meisteStunde === null ? undefined : (
                <>
                  Die meisten Radunfälle gibt es zwischen {hourLabel(meisteStunde.stunde)}: {n0(meisteStunde.gezaehlt)}. Das
                  folgt dem Verkehr – nachmittags und am frühen Abend sind am meisten Menschen unterwegs.
                </>
              )
            }
            table={profilTabelle('Anzahl je Stunde als Tabelle')}
          />
        </More>

        <More summary="Alle Antworten im Detail: fünf Gruppen, zurückgehaltene Bezirke und Jahrgänge">
          <p className="small muted">
            Gefragt wird jedes Mal: Sagt diese Vermutung vorher, wann im Tag die Unfälle der Gruppe liegen – über das
            Stundenprofil aller übrigen Unfälle hinaus? Die letzte Zeile, „alle Unfälle mit Personenschaden“, hat keine
            Vergleichsgruppe: Sie steht für die Frage, die ein gewöhnliches Dashboard stellt.
          </p>
          <VerdictMatrix
            rowHeader="Gruppe von Unfällen"
            columns={hypothesen.map((h) => human(h))}
            rows={gruppenSchluessel.map((g) => ({
              label: bezeichnung(g),
              sub: `${n0(gezaehltVon(g))} Unfälle`,
              cells: hypothesen.map((h) => <VerdictCell key={h} row={findCell(gruppen, g, h)} />),
            }))}
            caption="Jede Zelle ist die Antwort auf eine Vermutung für eine Gruppe. Die Trennschärfe ist die Chance, einen Effekt dieser Größe zu finden, wenn es ihn gibt – ist sie hoch, bedeutet „sicher nicht vorhanden“ wirklich ein Nein."
          />
          <h3>Hält der Befund, egal was man zurückhält?</h3>
          <p className="small muted">
            „Zurückhalten“ heißt: Ein Teil der Daten wird der Rechnung vorenthalten und erst danach zur Prüfung
            hervorgeholt. Hier geschieht das auf zwei Arten – einmal werden ganze Bezirke zurückgehalten, einmal ganze
            Jahrgänge. Ein Befund, der beide Male hält, hängt weder am Bezirk noch am Jahrgang.
          </p>
          <VerdictMatrix
            rowHeader="Vermutung (Radunfälle)"
            columns={['Bezirke zurückgehalten', 'Jahrgänge zurückgehalten']}
            rows={verdicts.map((r) => ({
              label: human(r['hypothese'] ?? ''),
              cells: [
                <VerdictCell key="bezirke" row={r} />,
                <VerdictCell key="jahre" row={jahre.find((o) => o['hypothese'] === r['hypothese'])} />,
              ],
            }))}
            caption="Dieselben vier Vermutungen, zwei verschiedene Arten, Daten für die Prüfung zurückzuhalten."
          />
          <Note k="Was daraus folgt:">
            Bei {n0(halten.length)} von {n0(verdicts.length)} Vermutungen hält der Befund beide Male
            {halten.length > 0 ? <>: {aufzaehlung(halten.map((r) => human(r['hypothese'] ?? '')))}</> : null}. Bei den
            übrigen kann die Prüfung auf einer der beiden Arten nicht entscheiden – das ist eine Aussage über die
            Datenmenge, nicht über Berlin.
          </Note>
          <VerdictLegend />
        </More>

        <More summary="Die Idee und die vier Vermutungen">
          <p>
            Nachmittags passieren mehr Unfälle – weil nachmittags mehr Menschen unterwegs sind. Das ist keine Erkenntnis.
            Interessant wird es, wenn eine Gruppe von Unfällen <strong>anders über den Tag verteilt ist als alle übrigen
            Unfälle derselben Stunde</strong>. Deshalb wird jede Gruppe gegen die Unfälle gezählt, zu denen sie nicht
            gehört. Ein „nachweisbar“ heißt hier also nicht „in dieser Gruppe passiert nachts viel“, sondern: Die
            Dunkelheit sagt vorher, wo im Tag die Unfälle dieser Gruppe liegen – über den Verkehr hinaus, der ohnehin da
            war.
          </p>

          <ul className="plain small" style={{ display: 'grid', gap: '.4rem' }}>
            <li><strong>{human('dunkel_anteil')}:</strong> Wie viel von der Stunde es nach dem berechneten Sonnenstand dunkel ist.</li>
            <li><strong>{human('daemmerung_anteil')}:</strong> Wie viel von der Stunde Dämmerung ist, also weder hell noch ganz dunkel.</li>
            <li><strong>{human('nachtstunden')}:</strong> Eine feste Uhrzeitspanne für die Nacht, an jedem Tag des Jahres gleich, ganz ohne Sonnenstand.</li>
            <li><strong>{human('polizei_dunkelheit')}:</strong> Die Lichtangabe, die die Polizei zum Unfall erfasst hat.</li>
          </ul>
          <p>
            Zur Lichtangabe der Polizei: Die Übereinstimmung ist meist hoch. Die Abweichungen liegen in den Dämmerungsstunden
            {schwierigeStunden.length > 0
              ? ` (im Mittel über das Jahr besonders: ${aufzaehlung(schwierigeStunden.map((h) => hourLabel(h.stunde)))})`
              : ''}
            , und das ist genau dort erwartbar: Dort wechselt es innerhalb einer Stunde von hell zu dunkel, und eine
            Monatsmittelung über alle Tage trifft den einzelnen Tag nur ungefähr.
          </p>
        </More>

        <Note k="Rückmeldung an die datenhaltende Stelle:">
          (a) Dieselbe URL der Unfall-CSV der Polizei Berlin antwortete am 15.12.2026 mit HTTP 403 und am 16.12.2026 mit
          HTTP 200. Eine schwankende Erreichbarkeit ist für eine reproduzierbare Auswertung schlechter als ein dauerhaftes
          Nein. (b) Der Unfallatlas enthält keinen Tag des Monats; die Dunkelheit muss deshalb als Mittel über die Tage
          des Monats gerechnet werden, nicht für einen einzelnen Tag. Ein Datumsfeld würde diese Näherung überflüssig
          machen.
        </Note>

        <GuessSummary prefix="uc4" gesamt={3} />
      </Section>
    </Page>
  );
}

createRoot(document.getElementById('root')!).render(<Uc4 />);
