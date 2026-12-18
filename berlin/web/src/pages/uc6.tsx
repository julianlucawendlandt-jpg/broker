/** Use Case 6 – Vornamen: Was verschweigt eine Veröffentlichung, ohne zu lügen?
 *
 *  Aufbau der Seite: Oben steht die Jahreswahl mit den Standesämtern. Dann tippt der Lesende
 *  vier Mal, bevor die Auswertung antwortet. Erklärendes steckt in Klappfächern. */
import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { caseById } from '../shared/cases';
import { distinct, groupBy, useProvenance, useTables } from '../shared/data';
import { gain, human, n0, n1, n3, pct, pp } from '../shared/format';
import { num, numOr } from '../shared/tsv';
import { useCountUp } from '../shared/motion';
import { Guess, GuessNumber, GuessSummary } from '../shared/guess';
import { More, Note, Page, Punch, Section, Stage, Status, TableView, Tile, Verdict, VerdictLegend } from '../shared/ui';
import { BarProfile, Dumbbell, VerdictMatrix, type BarDatum, type DumbbellRow } from '../shared/charts';

const meta = caseById('uc6');

/** Wie viele Namen im Hantel-Diagramm stehen. */
const HANTEL_ZEILEN = 8;

type SortKey = 'name' | 'geschlecht' | 'nennungen' | 'standesamt' | 'anteil' | 'erwartet' | 'ueberhang';
type SortDir = 'asc' | 'desc';

interface NameRow {
  key: string;
  name: string;
  geschlecht: string;
  nennungen: number;
  standesamt: string;
  anteil: number;
  erwartet: number;
  ueberhang: number;
}

const geschlechtWort = (g: string): string => (g === 'w' ? 'weiblich' : g === 'm' ? 'männlich' : g);

/** Kurzform eines Standesamts für die Balkenbeschriftung: Initialen bei Doppelnamen, sonst die ersten drei Buchstaben. */
function kuerzel(standesamt: string): string {
  const teile = standesamt.split('-').filter((t) => t.length > 0);
  if (teile.length > 1) return teile.map((t) => t.charAt(0)).join('');
  return standesamt.slice(0, 3);
}

/** Verständliche Bezeichnung der vier Umgangsweisen mit den entfernten Zellen. */
const szenarioInfo: Record<string, { label: string; sub: string }> = {
  IGNORIEREN: { label: 'Ignorieren', sub: 'so gelesen, wie veröffentlicht – die Lücke bleibt eine Lücke' },
  PROPORTIONAL: {
    label: 'Anteilig auffüllen',
    sub: 'die entfernte Menge wird auf die fehlenden Standesämter verteilt, im Verhältnis ihrer Größe',
  },
  KLEINSTE: { label: 'Ins kleinste auffüllen', sub: 'die gesamte entfernte Menge landet im kleinsten der fehlenden Standesämter' },
  GROESSTE: { label: 'Ins größte auffüllen', sub: 'die gesamte entfernte Menge landet im größten der fehlenden Standesämter' },
};

/** Was jede der geprüften Vermutungen behauptet – in einem Satz. */
const vermutungSatz: Record<string, string> = {
  vorjahresprofil: 'Ein Name wird dort beurkundet, wo er im Vorjahr beurkundet wurde.',
  fremdprofil:
    'Gegenprobe: Ein Name wird dort beurkundet, wo ein anderer, nahezu gleich häufiger Name im Vorjahr beurkundet wurde. Das darf nicht stimmen.',
  selten_x_vorjahresprofil: 'Das Vorjahresprofil trägt bei seltenen Namen noch stärker als bei häufigen.',
};

/** Prozentwert für den Schätzregler: ganze Zahl ohne, sonst mit einer Nachkommastelle. */
const prozentFormat = (v: number): string => (Number.isInteger(v) ? n0(v) : n1(v));

function Uc6() {
  const prov = useProvenance(meta.dir);
  const t = useTables(meta.dir, {
    verdicts: 'verdicts.tsv',
    namen: 'namen.tsv',
    standesaemter: 'standesaemter.tsv',
    zensur: 'zensur.tsv',
    szenarien: 'zensurszenarien.tsv',
    streuung: 'streuung.tsv',
  });

  const [jahrWahl, setJahrWahl] = useState<string | null>(null);
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir }>({ key: 'ueberhang', dir: 'desc' });

  /* ---------- Standesämter je Jahrgang (vor dem Lade-Zweig, weil die Kennzahlen hochzählen) ---------- */
  const standesaemter = t.data?.standesaemter ?? [];
  const jahre = distinct(standesaemter, 'jahr').sort();
  const jahr = jahrWahl ?? jahre[jahre.length - 1] ?? '';
  const jahrRows = (groupBy(standesaemter, 'jahr').get(jahr) ?? [])
    .map((r) => ({
      name: r['standesamt'] ?? '',
      nennungen: numOr(r, 'nennungen'),
      anteil: numOr(r, 'anteil'),
    }))
    .sort((a, b) => b.nennungen - a.nennungen);
  const groesstes = jahrRows[0];
  const kleinstes = jahrRows[jahrRows.length - 1];
  const animGross = useCountUp(groesstes?.nennungen ?? 0);
  const animKlein = useCountUp(kleinstes?.nennungen ?? 0);

  if (t.error !== null || t.data === null) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error={t.error} what="Die Ergebnisse des Laufs" />
      </Page>
    );
  }
  const { verdicts, namen, zensur, szenarien, streuung } = t.data;

  /* ---------- Zensur: Summen über alle Jahrgänge ---------- */
  const zJahre = zensur.map((r) => ({
    jahr: numOr(r, 'jahr'),
    sichtbar: numOr(r, 'sichtbar'),
    mitNamen: numOr(r, 'entfernt_mit_namen'),
    ohneNamen: numOr(r, 'entfernt_ohne_namen'),
    gesamt: numOr(r, 'gesamt'),
    anteil: numOr(r, 'anteil_sichtbar'),
  }));
  const summe = (f: (j: (typeof zJahre)[number]) => number): number => zJahre.reduce((s, j) => s + f(j), 0);
  const gesamtAlle = summe((j) => j.gesamt);
  const sichtbarAlle = summe((j) => j.sichtbar);
  const mitNamenAlle = summe((j) => j.mitNamen);
  const ohneNamenAlle = summe((j) => j.ohneNamen);
  const unsichtbarAlle = mitNamenAlle + ohneNamenAlle;
  const unsichtbarAnteil = gesamtAlle > 0 ? unsichtbarAlle / gesamtAlle : null;
  const ersteZ = zJahre[0];
  const letzteZ = zJahre[zJahre.length - 1];
  const jahrSpanne = ersteZ && letzteZ ? `${ersteZ.jahr}–${letzteZ.jahr}` : '';
  const anteilUnsichtbar = (j: (typeof zJahre)[number] | undefined): number | null =>
    j && j.gesamt > 0 ? (j.mitNamen + j.ohneNamen) / j.gesamt : null;
  const letztesUnsichtbarAnteil = anteilUnsichtbar(letzteZ);
  const ersteUnsichtbarAnteil = anteilUnsichtbar(ersteZ);
  const letztesUnsichtbar = letzteZ ? letzteZ.mitNamen + letzteZ.ohneNamen : 0;

  const balken: BarDatum[] = jahrRows.map((r) => ({
    label: kuerzel(r.name),
    value: r.nennungen,
    tip: `${r.name}: ${pct(r.anteil, 1)} aller Nennungen des Jahrgangs`,
  }));

  /* ---------- Namenliste ---------- */
  const namenRows: NameRow[] = namen.map((r) => {
    const anteil = numOr(r, 'anteil_dort');
    const erwartet = numOr(r, 'erwartet_dort');
    return {
      key: `${r['name'] ?? ''}/${r['geschlecht'] ?? ''}`,
      name: r['name'] ?? '',
      geschlecht: r['geschlecht'] ?? '',
      nennungen: numOr(r, 'nennungen'),
      standesamt: r['staerkstes_standesamt'] ?? '',
      anteil,
      erwartet,
      ueberhang: anteil - erwartet,
    };
  });
  const ueberErwartet = namenRows.filter((r) => r.ueberhang > 0).length;
  const hantelRows = [...namenRows].sort((a, b) => b.ueberhang - a.ueberhang).slice(0, HANTEL_ZEILEN);
  const hantel: DumbbellRow[] = hantelRows.map((r) => ({
    label: `${r.name} · ${r.standesamt}`,
    a: r.erwartet,
    b: r.anteil,
  }));
  const charlotte = namenRows.find((r) => r.name === 'Charlotte');

  const sortValue = (r: NameRow, k: SortKey): string | number => {
    switch (k) {
      case 'name':
        return r.name;
      case 'geschlecht':
        return r.geschlecht;
      case 'nennungen':
        return r.nennungen;
      case 'standesamt':
        return r.standesamt;
      case 'anteil':
        return r.anteil;
      case 'erwartet':
        return r.erwartet;
      case 'ueberhang':
        return r.ueberhang;
    }
  };
  const sortiert = [...namenRows].sort((a, b) => {
    const va = sortValue(a, sort.key);
    const vb = sortValue(b, sort.key);
    const c = typeof va === 'number' && typeof vb === 'number' ? va - vb : String(va).localeCompare(String(vb), 'de');
    return sort.dir === 'asc' ? c : -c;
  });
  const sortBy = (key: SortKey) =>
    setSort((s) => ({ key, dir: s.key === key && s.dir === 'desc' ? 'asc' : key === 'name' || key === 'standesamt' || key === 'geschlecht' ? 'asc' : 'desc' }));
  const ariaSort = (key: SortKey): 'ascending' | 'descending' | 'none' =>
    sort.key !== key ? 'none' : sort.dir === 'asc' ? 'ascending' : 'descending';
  /* Bewusst eine Funktion und keine Komponente: Sonst baut React den Kopf bei jedem Klick neu auf, und der Tastaturfokus ginge verloren. */
  const sortHead = (k: SortKey, label: string, numeric?: boolean) => (
    <th key={k} scope="col" className={numeric ? 'num' : undefined} aria-sort={ariaSort(k)}>
      <button
        type="button"
        onClick={() => sortBy(k)}
        style={{ font: 'inherit', fontWeight: 650, color: 'inherit', background: 'none', border: 0, padding: 0, cursor: 'pointer' }}
      >
        {label}
        {sort.key === k ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ''}
      </button>
    </th>
  );

  /* ---------- Vermutungen und Szenarien ---------- */
  const vMap = new Map(verdicts.map((r) => [r['hypothese'], r]));
  const hypothesen = verdicts.map((r) => r['hypothese'] ?? '');
  const szenarioNamen = distinct(szenarien, 'szenario');
  const szenarioZeile = (s: string, h: string) =>
    szenarien.find((r) => r['szenario'] === s && r['hypothese'] === h);
  const hauptRows = szenarien.filter((r) => r['hypothese'] === 'vorjahresprofil');
  const hauptHaelt = hauptRows.filter((r) => r['verdict'] === 'RECOVERABLE').length;
  const auffuellungen = szenarioNamen.filter((s) => s !== 'IGNORIEREN');
  const falschAlarm = auffuellungen.filter((s) => szenarioZeile(s, 'fremdprofil')?.['verdict'] === 'RECOVERABLE');
  const gegenprobeOhneFuellung = szenarioZeile('IGNORIEREN', 'fremdprofil')?.['verdict'] === 'ABSENT_AT_ADEQUATE_POWER';
  const alleSchlagenAn = auffuellungen.length > 0 && falschAlarm.length === auffuellungen.length;
  const selten = 'selten_x_vorjahresprofil';
  const seltenBasis = szenarioZeile('IGNORIEREN', selten)?.['verdict'];
  const seltenWechsler = szenarioNamen.filter((s) => szenarioZeile(s, selten)?.['verdict'] !== seltenBasis);
  const ersteSzenario = szenarioZeile(auffuellungen[0] ?? '', 'vorjahresprofil');
  const ergaenzt = numOr(ersteSzenario, 'ergaenzte_nennungen');
  const nichtPlatzierbar = numOr(ersteSzenario, 'nicht_platzierbar');
  const szenarioName = (s: string): string => szenarioInfo[s]?.label ?? s;
  const streu = streuung[0];
  const streutMehr = (streu?.['multinomial_kompatibel'] ?? '').toUpperCase() === 'FALSE';
  const einheitenBasis = num(szenarioZeile('IGNORIEREN', 'vorjahresprofil'), 'einheiten');
  const haupt = vMap.get('vorjahresprofil');
  const gegen = vMap.get('fremdprofil');
  const gegenZeile = (s: string) => szenarioZeile(s, 'fremdprofil');

  return (
    <Page meta={meta} prov={prov.data}>
      {/* ---------- Die Bühne: Jahrgang wählen, Standesämter vergleichen ---------- */}
      <Stage split>
        <div>
          <p className="eyebrow">Die Namensliste</p>
          <Punch>
            {n0(jahrRows.length)} Standesämter, <em>sehr verschieden groß</em>.
          </Punch>
          <p className="sub" style={{ marginBottom: '1rem' }}>
            Die Liste häufiger Vornamen ordnet jeden Namen einem „Bezirk“ zu. Gemeint ist das Standesamt der
            Beurkundung – faktisch die Geburtsklinik, nicht der Wohnort der Familie.
          </p>
          <div className="controls" style={{ marginBottom: '1rem' }}>
            <div className="control">
              <span id="jahr-label">Jahrgang der Beurkundung</span>
              <div className="seg" role="group" aria-labelledby="jahr-label">
                {jahre.map((j) => (
                  <button key={j} type="button" aria-pressed={j === jahr} onClick={() => setJahrWahl(j)}>
                    {j}
                  </button>
                ))}
              </div>
            </div>
          </div>
          {groesstes && kleinstes ? (
            <div className="grid two" role="status" aria-live="polite">
              <Tile k="Größtes Standesamt" v={n0(Math.round(animGross))} u={`${groesstes.name}, Namensnennungen ${jahr}`} />
              <Tile k="Kleinstes Standesamt" v={n0(Math.round(animKlein))} u={`${kleinstes.name}, Namensnennungen ${jahr}`} />
            </div>
          ) : null}
        </div>

        <div>
          <h3 style={{ marginTop: 0 }}>Namensnennungen je Standesamt, Jahrgang {jahr}</h3>
          <BarProfile
            data={balken}
            format={(v) => n0(v)}
            valueName="Namensnennungen"
            height={220}
            caption={
              <>
                Geordnet vom größten zum kleinsten. Kürzel:{' '}
                {jahrRows.map((r, i) => (
                  <span key={r.name}>
                    {i > 0 ? ', ' : ''}
                    {kuerzel(r.name)} = {r.name}
                  </span>
                ))}
                . Die Unterschiede bilden Geburtskliniken ab, keine Wohnorte.
              </>
            }
            table={
              <TableView summary={`Nennungen je Standesamt ${jahr} als Tabelle`}>
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Standesamt</th>
                      <th scope="col" className="num">Namensnennungen</th>
                      <th scope="col" className="num">Anteil am Jahrgang</th>
                    </tr>
                  </thead>
                  <tbody>
                    {jahrRows.map((r) => (
                      <tr key={r.name}>
                        <td>{r.name}</td>
                        <td className="num">{n0(r.nennungen)}</td>
                        <td className="num">{pct(r.anteil, 1)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>
      </Stage>

      {/* ---------- Mitraten ---------- */}
      <Section
        id="raten"
        title="Und jetzt Sie"
        lead="Drei Fragen an eine der beliebtesten offenen Listen der Stadt. Tippen Sie, bevor die Auswertung antwortet."
      >
        <GuessNumber
          id="uc6-unsichtbar"
          frage={
            <>
              Die Liste nennt für jeden Namen die Bezirke, in denen er beurkundet wurde – für die Jahrgänge {jahrSpanne}.
              Wie viel Prozent aller Namensnennungen stehen in <em>keiner</em> Bezirksliste?
            </>
          }
          hinweis="Zellen mit höchstens einem Kind sind aus den Bezirkslisten entfernt, zum Schutz einzelner Personen. Gezählt werden Namensnennungen, nicht Kinder: Ein Kind mit drei Vornamen ergibt drei Nennungen. Gemeint sind alle Jahrgänge zusammen."
          min={0}
          max={100}
          step={1}
          start={10}
          antwort={(unsichtbarAnteil ?? 0) * 100}
          einheit="Prozent"
          format={prozentFormat}
          faktor={1.5}
          aufloesung={
            <>
              <strong>{pct(unsichtbarAnteil, 1)}</strong> – das sind {n0(unsichtbarAlle)} von {n0(gesamtAlle)}{' '}
              Nennungen aus den Jahrgängen {jahrSpanne}. Bezugsgröße ist die berlinweite Gesamtzahl aller Nennungen. Bei{' '}
              {n0(mitNamenAlle)} ist wenigstens der Name berlinweit bekannt, bei {n0(ohneNamenAlle)} nur noch die Zahl.
              Und es wird mehr: Im Jahrgang {letzteZ?.jahr} fehlen {pct(letztesUnsichtbarAnteil, 1)} ({n0(letztesUnsichtbar)}{' '}
              von {n0(letzteZ?.gesamt ?? 0)}), im Jahrgang {ersteZ?.jahr} waren es {pct(ersteUnsichtbarAnteil, 1)}. Die
              Folge steht nicht in der Datei, sondern in einer PDF daneben.
            </>
          }
        />

        <Guess
          id="uc6-vorjahresprofil"
          frage="Ein Name wurde im Vorjahr vor allem in bestimmten Standesämtern beurkundet. Sagt das vorher, wo er dieses Jahr beurkundet wird?"
          hinweis={
            <>
              Geprüft an {n0(einheitenBasis)} Namen, deren Anfangsbuchstaben die Rechnung nie gesehen hat – und gegen
              einen Zufallstest mit absichtlich vertauschten Profilen.
            </>
          }
          antwort={haupt?.['verdict']}
          aufloesung={
            <>
              Ja. Der Vorhersagegewinn beträgt {gain(num(haupt, 'vorhersagegewinn'))} je Zählung, der Zufallstest
              ergibt p = {n3(num(haupt, 'p'))}, die Trennschärfe liegt bei {pct(num(haupt, 'trennschaerfe'), 0)}. Gemeint
              ist der Ort der Beurkundung, also die Geburtsklinik, nicht der Wohnort. Zur Gegenprobe: Das Profil eines
              anderen, nahezu gleich häufigen Namens darf den Ort nicht vorhersagen. Es tut es nicht – bei{' '}
              {pct(num(gegen, 'trennschaerfe'), 0)} Trennschärfe, Vorhersagegewinn {gain(num(gegen, 'vorhersagegewinn'))},
              p = {n3(num(gegen, 'p'))}. Das ist ein belegtes Nein: Das Vorjahresprofil verrät etwas über genau diesen
              Namen.
              {streutMehr
                ? ' Dazu passt: Derselbe Name schwankt zwischen den Jahrgängen mehr, als reiner Zählzufall erklärt.'
                : ''}
            </>
          }
        />

        <Guess
          id="uc6-auffuellung"
          frage="Die entfernten Nennungen lassen sich nicht zurückholen, aber man kann sie auffüllen. Was meldet die Gegenprobe dann?"
          hinweis={
            <>
              Drei Arten, die Lücke zu schließen
              {ergaenzt > 0 ? <> ({n0(ergaenzt)} Nennungen werden ergänzt)</> : null}: anteilig auf die fehlenden
              Standesämter verteilt, alle ins kleinste oder alle ins größte.
            </>
          }
          antwort={alleSchlagenAn ? 'RECOVERABLE' : gegenZeile(auffuellungen[0] ?? '')?.['verdict']}
          aufloesung={
            <>
              Ja – bei {alleSchlagenAn ? 'allen' : `${n0(falschAlarm.length)} von`} {n0(auffuellungen.length)}{' '}
              Auffüllungen meldet die Gegenprobe „nachweisbar“, obwohl sie es nicht sein darf. Vorhersagegewinn:{' '}
              {auffuellungen.map((s, i) => (
                <span key={s}>
                  {i > 0 ? ', ' : ''}
                  {szenarioName(s).toLowerCase()} {gain(num(gegenZeile(s), 'vorhersagegewinn'))}
                </span>
              ))}
              {gegenprobeOhneFuellung ? '; beim Lesen wie veröffentlicht blieb sie still' : ''}.{' '}
              <strong>Wer die Lücke schließt, erzeugt genau den Befund, den sie verdeckt.</strong> Der Hauptbefund
              dagegen hält in {n0(hauptHaelt)} von {n0(hauptRows.length)} Lesarten.
            </>
          }
        />
      </Section>

      {/* ---------- Die Abbildungen ---------- */}
      <Section
        id="abbildungen"
        title="Welche Namen aus der Reihe fallen"
      >
        <div className="card">
          <p className="small muted" style={{ marginTop: 0 }}>
            Heller Punkt: der Anteil, den man im stärksten Standesamt eines Namens allein nach dessen Größe erwarten
            würde. Dunkler Punkt: der tatsächliche. Gezeigt werden die {n0(hantelRows.length)} Namen mit dem größten
            Überhang.
          </p>
          <Dumbbell
            rows={hantel}
            aName="erwartet nach Größe des Standesamts"
            bName="tatsächlicher Anteil"
            format={(v) => pct(v, 1)}
            caption={
              <>
                {charlotte ? (
                  <>
                    Ein Beispiel: {n0(charlotte.nennungen)} Nennungen von Charlotte, davon {pct(charlotte.anteil, 1)} in{' '}
                    {charlotte.standesamt}. Nach der Größe des Standesamts wären {pct(charlotte.erwartet, 1)} zu
                    erwarten.{' '}
                  </>
                ) : null}
                Von {n0(namenRows.length)} Namen liegen {n0(ueberErwartet)} über dem Erwartungswert; die übrigen
                liegen darunter oder gleichauf.
              </>
            }
            table={
              <TableView summary="Die Namen mit dem größten Überhang als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Name</th>
                      <th scope="col">Standesamt</th>
                      <th scope="col" className="num">erwartet</th>
                      <th scope="col" className="num">tatsächlich</th>
                      <th scope="col" className="num">Überhang</th>
                    </tr>
                  </thead>
                  <tbody>
                    {hantelRows.map((r) => (
                      <tr key={r.key}>
                        <td>{r.name}</td>
                        <td>{r.standesamt}</td>
                        <td className="num">{pct(r.erwartet, 1)}</td>
                        <td className="num">{pct(r.anteil, 1)}</td>
                        <td className="num">{pp(r.ueberhang, 1)}</td>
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
        <More summary="Die drei geprüften Vermutungen, ihre Prüfwerte und die vier möglichen Antworten">
          <p className="small muted">
            Jede Vermutung musste sich an zurückgehaltenen Zählungen bewähren (<strong>Vorhersagegewinn</strong>: wie
            viel besser sie diese vorhersagt als ohne die Vermutung; gemessen in nats, einer Rechengröße für
            Vorhersagegüte) und dem <strong>Zufallstest</strong> standhalten (dieselbe Rechnung mit absichtlich
            vertauschter Vermutung). Die <strong>Trennschärfe</strong> sagt, wie groß die Chance war, einen Effekt dieser
            Größe zu finden, wenn es ihn gibt.
          </p>
          <VerdictMatrix
            rowHeader="geprüfte Vermutung"
            columns={['Antwort', 'Trennschärfe', 'Vorhersagegewinn', 'Zufallstest (p)']}
            rows={verdicts.map((r) => ({
              label: human(r['hypothese'] ?? ''),
              sub: vermutungSatz[r['hypothese'] ?? ''],
              cells: [
                <Verdict value={r['verdict']} />,
                <span className="tabular">{pct(num(r, 'trennschaerfe'), 0)}</span>,
                <span className="tabular small">{gain(num(r, 'vorhersagegewinn'))} nats je Zählung</span>,
                <span className="tabular small">{n3(num(r, 'p'))}</span>,
              ],
            }))}
            caption="Ein kleines p heißt: Mit vertauschter Vermutung gelingt die Vorhersage fast nie so gut wie mit der echten."
          />
          <VerdictLegend />
        </More>

        <More summary="Alle vier Lesarten der entfernten Zellen im Vergleich">
          <ul className="plain small" style={{ display: 'grid', gap: '.4rem', marginBottom: '1.25rem' }}>
            {szenarioNamen.map((s) => (
              <li key={s}>
                <strong>{szenarioName(s)}:</strong> {szenarioInfo[s]?.sub ?? ''}
              </li>
            ))}
          </ul>
          {ergaenzt > 0 ? (
            <p className="small muted">
              Bei den drei Auffüllungen werden {n0(ergaenzt)} Nennungen ergänzt; {n0(nichtPlatzierbar)} lassen sich
              nirgends sinnvoll platzieren.
            </p>
          ) : null}
          <VerdictMatrix
            rowHeader="Umgang mit den entfernten Zellen"
            columns={hypothesen.map((h) => (
              <>
                {human(h)}
                {h === 'fremdprofil' ? <div className="small muted" style={{ fontWeight: 400 }}>darf nicht anschlagen</div> : null}
              </>
            ))}
            rows={szenarioNamen.map((s) => {
              const einheiten = num(szenarioZeile(s, hypothesen[0] ?? ''), 'einheiten');
              return {
                label: szenarioName(s),
                sub: einheiten !== null ? `${n0(einheiten)} Namen im Vergleich` : undefined,
                cells: hypothesen.map((h) => {
                  const r = szenarioZeile(s, h);
                  return (
                    <>
                      <Verdict value={r?.['verdict']} />
                      <div className="tabular small muted" style={{ marginTop: '.3rem' }}>
                        Vorhersagegewinn {gain(num(r, 'vorhersagegewinn'))}
                        <br />
                        Trennschärfe {pct(num(r, 'trennschaerfe'), 0)}, p = {n3(num(r, 'p'))}
                      </div>
                    </>
                  );
                }),
              };
            })}
            caption="Zeilen sind die vier Umgangsweisen, Spalten die geprüften Vermutungen. Die Spalte der Gegenprobe sollte überall „sicher nicht vorhanden“ zeigen."
          />
          <p className="small" style={{ marginTop: '1rem' }}>
            Kein Szenario ist die Wahrheit. Ein Befund, der unter allen vieren gleich ausfällt, hängt nicht an der
            Unterdrückung; einer, der wechselt, ist eine Aussage über die Unterdrückung.
            {seltenWechsler.length > 0
              ? ` So kippt auch die dritte Vermutung unter ${seltenWechsler.map(szenarioName).join(' und ')}: ein Hinweis, dass sie an der Unterdrückung hängt.`
              : ''}
          </p>
        </More>

        <More summary="Die entfernten Nennungen je Jahrgang: Diagramm und Aufteilung">
        <div>
          <h3 style={{ marginTop: 0 }}>Der sichtbare Anteil je Jahrgang</h3>
          <BarProfile
            data={zJahre.map((j) => ({ label: String(j.jahr), value: j.anteil * 100 }))}
            format={(v) => `${n0(v)} %`}
            valueName="sichtbarer Anteil der Namensnennungen"
            height={200}
            caption={
              <>
                Von Jahr zu Jahr wird ein kleinerer Teil der Nennungen auf Bezirksebene sichtbar
                {ersteZ && letzteZ
                  ? `: von ${pct(ersteZ.anteil, 1)} im Jahrgang ${ersteZ.jahr} auf ${pct(letzteZ.anteil, 1)} im Jahrgang ${letzteZ.jahr}.`
                  : '.'}
              </>
            }
            table={
              <TableView summary="Sichtbarer Anteil je Jahrgang als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Jahrgang</th>
                      <th scope="col" className="num">sichtbarer Anteil</th>
                    </tr>
                  </thead>
                  <tbody>
                    {zJahre.map((j) => (
                      <tr key={j.jahr}>
                        <td>{j.jahr}</td>
                        <td className="num">{pct(j.anteil, 1)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>
          <div className="tbl-wrap" style={{ marginTop: '1rem' }}>
            <table className="data">
              <caption>Aufteilung der Namensnennungen je Jahrgang: sichtbar, entfernt mit Namen, entfernt ohne Namen</caption>
              <thead>
                <tr>
                  <th scope="col">Jahrgang</th>
                  <th scope="col" className="num">sichtbar</th>
                  <th scope="col" className="num">entfernt, mit Namen</th>
                  <th scope="col" className="num">entfernt, ohne Namen</th>
                  <th scope="col" className="num">gesamt</th>
                  <th scope="col" className="num">sichtbarer Anteil</th>
                </tr>
              </thead>
              <tbody>
                {zJahre.map((j) => (
                  <tr key={j.jahr}>
                    <th scope="row" style={{ fontWeight: 600 }}>{j.jahr}</th>
                    <td className="num">{n0(j.sichtbar)}</td>
                    <td className="num">{n0(j.mitNamen)}</td>
                    <td className="num">{n0(j.ohneNamen)}</td>
                    <td className="num">{n0(j.gesamt)}</td>
                    <td className="num">{pct(j.anteil, 1)}</td>
                  </tr>
                ))}
                <tr>
                  <th scope="row" style={{ fontWeight: 700 }}>Alle Jahrgänge</th>
                  <td className="num"><strong>{n0(sichtbarAlle)}</strong></td>
                  <td className="num"><strong>{n0(mitNamenAlle)}</strong></td>
                  <td className="num"><strong>{n0(ohneNamenAlle)}</strong></td>
                  <td className="num"><strong>{n0(gesamtAlle)}</strong></td>
                  <td className="num"><strong>{pct(gesamtAlle > 0 ? sichtbarAlle / gesamtAlle : null, 1)}</strong></td>
                </tr>
              </tbody>
            </table>
          </div>
        </More>

        <More summary={`Alle ${n0(namenRows.length)} Namen der Liste mit Überhang (sortierbar)`}>
          <div className="tbl-wrap">
            <table className="data">
              <caption>
                Alle {n0(namenRows.length)} Namen der Liste. Auf die Spaltenköpfe klicken sortiert die Tabelle; der
                Überhang ist der tatsächliche Anteil minus der erwartete, in Prozentpunkten.
              </caption>
              <thead>
                <tr>
                  {sortHead('name', 'Name')}
                  {sortHead('geschlecht', 'Geschlecht')}
                  {sortHead('nennungen', 'Nennungen', true)}
                  {sortHead('standesamt', 'Stärkstes Standesamt')}
                  {sortHead('anteil', 'Anteil dort', true)}
                  {sortHead('erwartet', 'Erwartet dort', true)}
                  {sortHead('ueberhang', 'Überhang', true)}
                </tr>
              </thead>
              <tbody>
                {sortiert.map((r) => (
                  <tr key={r.key}>
                    <th scope="row" style={{ fontWeight: 600 }}>{r.name}</th>
                    <td className="muted small">{geschlechtWort(r.geschlecht)}</td>
                    <td className="num">{n0(r.nennungen)}</td>
                    <td>{r.standesamt}</td>
                    <td className="num">{pct(r.anteil, 1)}</td>
                    <td className="num">{pct(r.erwartet, 1)}</td>
                    <td className="num">{pp(r.ueberhang, 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </More>

        <Note k="Rückmeldung an die datenhaltende Stelle:">
          {pct(unsichtbarAnteil, 0)} aller Namensnennungen sind auf Bezirksebene unsichtbar
          {letzteZ ? ` (im Jahrgang ${letzteZ.jahr} sogar ${pct(letztesUnsichtbarAnteil, 0)})` : ''}. Das ist korrekt und
          dokumentiert – aber es steht nicht in der Datei, sondern in einer PDF daneben. Eine Markierung der
          unterdrückten Zellen <em>in der Datei selbst</em>, statt sie ersatzlos wegzulassen, würde jeder Auswertung
          erlauben, die Lücke als Lücke zu behandeln. Außerdem heißt „Bezirk“ hier Standesamt der Beurkundung: Eine
          eigene Spalte oder ein Hinweis in der Datei würde das Missverständnis ausräumen, die Zahlen zeigten, wo
          Familien wohnen. Ebenso gehört der Hinweis in die Datei, dass ab 2017 Namensnennungen und nicht Kinder gezählt
          werden.
        </Note>

        <GuessSummary prefix="uc6" gesamt={3} />
      </Section>
    </Page>
  );
}

createRoot(document.getElementById('root')!).render(<Uc6 />);
