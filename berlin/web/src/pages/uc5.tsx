/** Use Case 5 – Einwohner: Wie weit reicht die Ähnlichkeit eines Planungsraums mit seiner Umgebung?
 *
 *  Aufbau der Seite: Oben steht die Leiter der drei Ebenen zum Hochklicken. Danach wird getippt.
 *  Methodik, Matrizen und Prüfsummen stecken in Klappfächern. */
import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../shared/styles.css';
import { caseById } from '../shared/cases';
import { useProvenance, useTables, distinct } from '../shared/data';
import { gain, human, n0, n3, pct } from '../shared/format';
import { num, numOr, type Row } from '../shared/tsv';
import { verdict } from '../shared/verdict';
import { useCountUp } from '../shared/motion';
import { Guess, GuessNumber, GuessSummary, useGuesses } from '../shared/guess';
import { More, Note, Page, Punch, Section, Stage, Status, TableView, Tile, Verdict, VerdictLegend } from '../shared/ui';
import { BarProfile, VerdictMatrix, type BarDatum } from '../shared/charts';

const meta = caseById('uc5');

/** Reihenfolge der Spalten: erst die echte Vermutung, dann die Gegenproben, dann der Vergleichswert. */
const ORDER = ['nachbarprofil', 'fremdprofil', 'fremdprofil_im_bezirk', 'bandbreite'];
const inOrder = (present: string[]): string[] => [
  ...ORDER.filter((h) => present.includes(h)),
  ...present.filter((h) => !ORDER.includes(h)),
];

/** Eine Zelle der Antwortmatrix: Abzeichen, darunter klein der Vorhersagegewinn. */
function AnswerCell({ r }: { r: Row | undefined }) {
  if (r === undefined) return <span className="muted small">–</span>;
  return (
    <div>
      <Verdict value={r['verdict']} />
      <div className="small muted tabular" style={{ marginTop: '.3rem' }}>
        Vorhersagegewinn {gain(num(r, 'vorhersagegewinn'))}
      </div>
    </div>
  );
}

/** „3 bis unter 5“ – die Klassengrenzen so, wie man sie ausspricht. */
const spanne = (r: Row | undefined): string => `${r?.['von'] ?? ''} bis unter ${r?.['bis'] ?? ''}`;

function Uc5() {
  const prov = useProvenance(meta.dir);
  const t = useTables(meta.dir, {
    verdicts: 'verdicts.tsv',
    regionen: 'verdicts_regionen.tsv',
    nachbarschaft: 'nachbarschaft.tsv',
    alter: 'altersprofil.tsv',
    summen: 'pruefsummen.tsv',
    verfuegbar: 'verfuegbarkeit.tsv',
    aufloesung: 'aufloesung.tsv',
    streuung: 'streuung.tsv',
  });
  const guesses = useGuesses();

  /* ---------- Die Leiter: Ebenen von eng nach weit ---------- */
  const nb = t.data?.nachbarschaft ?? [];
  const ebenen = [...new Set(nb.map((r) => r['bezeichnung'] ?? ''))].sort(
    (a, b) =>
      numOr(nb.find((r) => r['bezeichnung'] === b), 'ebene') - numOr(nb.find((r) => r['bezeichnung'] === a), 'ebene'),
  );
  const nbFind = (ebene: string, h: string): Row | undefined =>
    nb.find((r) => r['bezeichnung'] === ebene && r['hypothese'] === h);
  const nbGain = (ebene: string, h: string): number | null => num(nbFind(ebene, h), 'vorhersagegewinn');
  const innen = ebenen[0] ?? '';
  const mitte = ebenen[1] ?? '';
  const aussen = ebenen[ebenen.length - 1] ?? '';

  /* Die oberste Sprosse bleibt zu, bis die Tipprunde dazu beantwortet ist – sonst wäre sie keine. */
  const gesperrt = guesses['uc5-reichweite'] === undefined;
  const [wahl, setWahl] = useState(0);
  const idx = gesperrt && wahl >= ebenen.length - 1 ? Math.max(0, ebenen.length - 2) : Math.min(wahl, Math.max(0, ebenen.length - 1));
  const aktiv = nbFind(ebenen[idx] ?? '', 'nachbarprofil');
  const animGewinn = useCountUp(num(aktiv, 'vorhersagegewinn') ?? 0);

  if (t.error !== null || t.data === null) {
    return (
      <Page meta={meta} prov={prov.data}>
        <Status error={t.error} what="Die Ergebnisse des Laufs" />
      </Page>
    );
  }

  const { verdicts, regionen, nachbarschaft, alter, summen, verfuegbar, aufloesung, streuung } = t.data;

  /* ---------- Altersprofil ---------- */
  const grobe = distinct(alter, 'grobe_altersklasse');
  const profil: BarDatum[] = alter.map((r) => ({
    label: `${r['von'] ?? ''}–${r['bis'] ?? ''}`,
    value: numOr(r, 'je_lebensjahr'),
    tip: (
      <>
        Grobe Einteilung: {r['grobe_altersklasse']}. {n0(num(r, 'einwohner'))} Einwohner in {n0(num(r, 'jahre'))}{' '}
        {num(r, 'jahre') === 1 ? 'Lebensjahr' : 'Lebensjahren'}.
      </>
    ),
  }));
  const idxBreit = alter.findIndex((r) => numOr(r, 'jahre') > 1);
  const breit = idxBreit >= 0 ? alter[idxBreit] : undefined;
  const schmal = idxBreit >= 0 ? alter[idxBreit + 1] : undefined;

  /* ---------- Nachbarschaft ---------- */
  const hyps = inOrder(distinct(nachbarschaft, 'hypothese'));
  const trag = (ebene: string): boolean => verdict(nbFind(ebene, 'nachbarprofil')?.['verdict']).key === 'RECOVERABLE';
  const weitesteEbene = [...ebenen].reverse().find(trag) ?? '';
  const erste = nachbarschaft[0];
  const aktivName = ebenen[idx] ?? '';
  const verdFremd = verdicts.find((r) => r['hypothese'] === 'fremdprofil');

  /* ---------- Zwei Hälften ---------- */
  const hypsBeide = inOrder(distinct(verdicts, 'hypothese'));
  const tiefe = Math.max(...aufloesung.map((r) => numOr(r, 'tiefenanteil')));
  const aufl = aufloesung.filter((r) => numOr(r, 'tiefenanteil') === tiefe);
  const feinste = aufl.find((r) => numOr(r, 'binbreite') === Math.min(...aufl.map((x) => numOr(x, 'binbreite'))));
  const aufData: BarDatum[] = aufl.map((r) => ({
    label: `Breite ${n0(num(r, 'binbreite'))}`,
    value: numOr(r, 'uebereinstimmung'),
    tip: <>Vertrauensbereich {pct(num(r, 'ci_lo'), 0)} bis {pct(num(r, 'ci_hi'), 0)}</>,
  }));
  const s = streuung[0];

  /* ---------- Datenlage ---------- */
  const heil = summen.filter((r) => numOr(r, 'verletzt_von') === 0).length;

  return (
    <Page meta={meta} prov={prov.data}>
      {/* ---------- Die Leiter steht oben ---------- */}
      <Stage split>
        <div>
          <p className="eyebrow">Die Leiter der Nachbarschaft</p>
          <Punch>
            Wie weit reicht die Ähnlichkeit eines Ortes mit seiner <em>Umgebung</em>?
          </Punch>
          <p className="sub" style={{ marginBottom: '1rem' }}>
            Für jeden der {n0(num(erste, 'einheiten'))} Planungsräume wird die Umgebung in drei Stufen weiter gefasst.
            Steigen Sie die Leiter hoch und sehen Sie, ob das Altersprofil der Umgebung noch etwas über den einzelnen
            Ort sagt.
          </p>
          <div className="controls">
            <div className="control">
              <span id="leiter-label">
                Als Umgebung zählen die übrigen Planungsräume in dieser Einheit:
              </span>
              <div className="seg" role="group" aria-labelledby="leiter-label">
                {ebenen.map((e, i) => {
                  const zu = gesperrt && i === ebenen.length - 1;
                  return (
                    <button
                      key={e}
                      type="button"
                      aria-pressed={i === idx}
                      disabled={zu}
                      aria-label={zu ? `${e}, erst nach der Tipprunde unten` : `Umgebung auf Ebene ${e}`}
                      onClick={() => setWahl(i)}
                    >
                      {zu ? `${e} – erst tippen` : e}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
          {gesperrt ? (
            <p className="small muted" style={{ marginTop: '.6rem' }}>
              Die oberste Stufe öffnet sich, sobald Sie unter <a href="#raten">„Und jetzt Sie“</a> getippt haben.
            </p>
          ) : null}
        </div>

        <div role="status" aria-live="polite">
          <div className="grid two">
            <Tile
              k={`Antwort auf Ebene „${aktivName}“`}
              v={<Verdict value={aktiv?.['verdict']} />}
              u="Sagt das Altersprofil der Umgebung etwas über diesen Ort?"
            />
            <Tile
              k="Vorhersagegewinn"
              v={gain(animGewinn)}
              u="nats je Zählung: wie viel besser die Umgebung zurückgehaltene Zählungen vorhersagt"
            />
          </div>
        </div>
      </Stage>

      {/* ---------- Mitraten ---------- */}
      <Section
        id="raten"
        title="Und jetzt Sie"
      >
        <Guess
          id="uc5-reichweite"
          frage={
            <>
              Fasst man die Umgebung so weit, dass sie ganze Bezirke umfasst: Sagt ihr Altersprofil dann noch etwas über
              den einzelnen Ort?
            </>
          }
          hinweis={
            'Das ist die oberste Stufe der Leiter oben. Die unteren beiden können Sie dort schon ansehen.'
          }
          antwort={nbFind(aussen, 'nachbarprofil')?.['verdict']}
          aufloesung={
            <>
              Nein – und zwar als belegtes Nein (Zufallstest p = {n3(num(nbFind(aussen, 'nachbarprofil'), 'p'))}). Die
              Daten hätten gereicht, es zu finden. Der Vorhersagegewinn der echten Nachbarschaft bleibt dabei fast
              gleich: {gain(nbGain(innen, 'nachbarprofil'))}, {gain(nbGain(mitte, 'nachbarprofil'))},{' '}
              {gain(nbGain(aussen, 'nachbarprofil'))} auf den drei Ebenen. Das Urteil kippt trotzdem. Bei der Gegenprobe
              „{human('fremdprofil_im_bezirk')}“ <em>wächst</em> der Gewinn sogar von{' '}
              {gain(nbGain(innen, 'fremdprofil_im_bezirk'))} auf {gain(nbGain(aussen, 'fremdprofil_im_bezirk'))} – und
              sie ist auf jeder Ebene „sicher nicht vorhanden“. Es kommt also nicht darauf an, <em>wie viel</em> die
              Umgebung erklärt, sondern ob sie noch etwas über <em>diesen</em> Ort sagt oder nur noch über den Bezirk,
              in dem er liegt.
            </>
          }
        />

        <Guess
          id="uc5-fremdprofil"
          frage="Das Altersprofil aus einem ganz anderen Bezirk: Sagt es trotzdem etwas über die Zählungen eines Ortes?"
          hinweis="Es dient als Gegenprobe und dürfte eigentlich nichts erklären."
          antwort={verdFremd?.['verdict']}
          aufloesung={
            <>
              Doch, es ist nachweisbar – mit einem Vorhersagegewinn von {gain(num(verdFremd, 'vorhersagegewinn'))}.
              Die echte Nachbarschaft kommt auf {gain(nbGain(innen, 'nachbarprofil'))}, also etwa das Doppelte. Ein
              Teil dessen, was „Nachbarschaft“ zu erklären scheint, ist schlicht: Berlins Altersprofile ähneln sich
              überall. Deshalb zählt nur, was die echte Nachbarschaft <em>darüber hinaus</em> trägt. Hält man statt
              ganzer Bezirke je eine Hälfte einer Bezirksregion zurück, besteht die Gegenprobe: Dort ist das fremde
              Profil „{verdict(regionen.find((r) => r['hypothese'] === 'fremdprofil')?.['verdict']).label}“.
            </>
          }
        />

        <GuessNumber
          id="uc5-haelften"
          frage="Teilt man eine Bezirksregion in zwei Hälften: Zu wie viel Prozent stimmen beide darin überein, an welchen Stellen der Altersachse viele und an welchen wenige Menschen gezählt sind?"
          hinweis="Jede Person steht nur in einer Hälfte. Gemeint ist jedes Lebensjahr einzeln."
          min={0}
          max={1}
          step={0.01}
          start={0.5}
          antwort={numOr(feinste, 'uebereinstimmung')}
          einheit="Übereinstimmung"
          format={(v) => pct(v, 0)}
          faktor={1.1}
          aufloesung={
            <>
              Es sind <strong>{pct(num(feinste, 'uebereinstimmung'), 0)}</strong> (Vertrauensbereich{' '}
              {pct(num(feinste, 'ci_lo'), 0)} bis {pct(num(feinste, 'ci_hi'), 0)}), schon bei Klassenbreite{' '}
              {n0(num(feinste, 'binbreite'))}. Die feine Einteilung ist also keine Scheingenauigkeit: Die Altersachse
              wiederholt sich in voller Feinheit, auch in der Hälfte, die nie mitgerechnet wurde. Unten sieht man, wie
              das Vergröbern die Übereinstimmung nicht verbessert, sondern leicht verschlechtert.
            </>
          }
        />
      </Section>

      {/* ---------- Altersprofil ---------- */}
      <Section
        id="altersprofil"
        title="Das Altersprofil Berlins, nach feinen Altersklassen"
        lead={
          <>
            Dieselben Menschen stehen in {n0(alter.length)} feinen und {n0(grobe.length)} groben Altersklassen. Jede
            Vermutung musste die grobe Einteilung schlagen.
          </>
        }
      >
        <div className="card">
          <p className="small muted" style={{ marginTop: 0 }}>
            Die Klassen sind unterschiedlich breit, deshalb zeigt der Balken Einwohner <strong>je Lebensjahr</strong>
            {breit !== undefined && schmal !== undefined ? (
              <>
                : „{spanne(breit)}“ hat {n0(num(breit, 'einwohner'))} Einwohner, die nächste Klasse „{spanne(schmal)}“
                nur {n0(num(schmal, 'einwohner'))} – weil sie nur {n0(num(schmal, 'jahre'))} Lebensjahr umfasst. Je
                Lebensjahr sind es {n0(num(breit, 'je_lebensjahr'))} gegen {n0(num(schmal, 'je_lebensjahr'))}.
              </>
            ) : (
              '.'
            )}
          </p>
          <BarProfile
            data={profil}
            format={(v) => n0(v)}
            valueName="Einwohner je Lebensjahr"
            everyNthLabel={3}
            height={200}
            caption="Berlin am 31.12.2025: Die Achse zeigt die Altersspanne in Jahren (von–bis unter). Die grobe Einteilung steht im Hinweis, der beim Darüberfahren oder mit den Pfeiltasten erscheint."
            table={
              <TableView summary="Alle feinen Altersklassen als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">Feine Altersklasse (Jahre)</th>
                      <th scope="col">Grobe Altersklasse</th>
                      <th scope="col" className="num">Lebensjahre</th>
                      <th scope="col" className="num">Einwohner</th>
                      <th scope="col" className="num">je Lebensjahr</th>
                    </tr>
                  </thead>
                  <tbody>
                    {alter.map((r) => (
                      <tr key={r['position']}>
                        <td>{spanne(r)}</td>
                        <td>{r['grobe_altersklasse']}</td>
                        <td className="num">{n0(num(r, 'jahre'))}</td>
                        <td className="num">{n0(num(r, 'einwohner'))}</td>
                        <td className="num">{n0(num(r, 'je_lebensjahr'))}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>
      </Section>

      {/* ---------- Datenlage: bleibt sichtbar ---------- */}
      <Section
        id="daten"
        title="Was die Daten über sich selbst verraten haben"
      >
        <div className="card tbl-wrap">
          <table className="data small">
            <thead>
              <tr>
                <th scope="col">Adresse</th>
                <th scope="col" className="num">Status</th>
                <th scope="col">Inhaltstyp</th>
                <th scope="col">Geliefert wird</th>
                <th scope="col">Befund</th>
              </tr>
            </thead>
            <tbody>
              {verfuegbar.map((r, i) => {
                const html = (r['content_type'] ?? '').startsWith('text/html');
                return (
                  <tr key={i}>
                    <td className="small" style={{ overflowWrap: 'anywhere' }}>
                      <strong>{html ? 'Im Katalog genannt' : 'Tatsächlich gelesen, im Katalog nicht genannt'}</strong>
                      <div className="muted">{r['url']}</div>
                    </td>
                    <td className="num">HTTP {r['status']}</td>
                    <td className="small">{r['content_type']}</td>
                    <td>
                      <strong>{html ? 'Eine Webseite' : 'Die Datei'}</strong> ({r['liefert']})
                    </td>
                    <td className="small">{r['befund']}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="sub">
          Der Katalog-Link antwortet mit Status 200, liefert aber eine Webseite statt der Datei.{' '}
          <strong>Für eine automatisierte Auswertung ist das schlechter als ein 404: Der Link sieht gesund aus.</strong>
        </p>

        <Note k="Rückmeldung an die datenhaltende Stelle:">
          Der katalogisierte CSV-Link liefert eine Webseite; die echte Datei liegt auf dem Download-Server des Amtes
          unter einer Adresse, die der Katalog nicht nennt. Ein korrigierter Verweis wäre die kleinste denkbare
          Änderung mit der größten Wirkung für jede automatisierte Nachnutzung.
        </Note>
      </Section>

      {/* ---------- Zum Nachlesen ---------- */}
      <Section id="hintergrund" title="Zum Nachlesen">
        <More summary="Alle Antworten je Ebene, die vier Vermutungen und die Legende">
          <p className="small muted">
            Die Umgebung des Planungsraums sind hier die übrigen Räume derselben {ebenen.join(', ')}. Die echte
            Nachbarschaft ist nachweisbar bis zur Ebene „{weitesteEbene === '' ? '–' : weitesteEbene}“.
          </p>
          <VerdictMatrix
            rowHeader="Umgebung des Planungsraums = übrige Räume derselben …"
            columns={hyps.map((h) => human(h))}
            rows={ebenen.map((e) => ({
              label: e,
              sub: `${n0(num(nbFind(e, hyps[0] ?? ''), 'einheiten'))} Planungsräume`,
              cells: hyps.map((h) => <AnswerCell key={h} r={nbFind(e, h)} />),
            }))}
            caption="Antworten je Ebene und Vermutung. Der Vorhersagegewinn (in „nats“, einer Maßeinheit für Information) sagt, wie viel besser die Vermutung zurückgehaltene Zählungen vorhersagt."
          />
          <TableView summary="Alle Antworten mit Zufallstest und Trennschärfe als Tabelle">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Ebene</th>
                  <th scope="col">Vermutung</th>
                  <th scope="col">Antwort</th>
                  <th scope="col" className="num">Vorhersagegewinn</th>
                  <th scope="col" className="num">Zufallstest p</th>
                  <th scope="col" className="num">Trennschärfe</th>
                </tr>
              </thead>
              <tbody>
                {nachbarschaft.map((r, i) => (
                  <tr key={i}>
                    <td>{r['bezeichnung']}</td>
                    <td>{human(r['hypothese'] ?? '')}</td>
                    <td>
                      <Verdict value={r['verdict']} />
                    </td>
                    <td className="num">{gain(num(r, 'vorhersagegewinn'))}</td>
                    <td className="num">{n3(num(r, 'p'))}</td>
                    <td className="num">{pct(num(r, 'trennschaerfe'), 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="small muted">
              Zufallstest p: Wie oft dieselbe Rechnung mit absichtlich vertauschter Vermutung ebenso gut abschneidet.
              Trennschärfe: die Chance, einen Effekt dieser Größe zu finden, wenn es ihn gibt.
            </p>
          </TableView>
          <ul className="plain small" style={{ display: 'grid', gap: '.6rem' }}>
            <li>
              <strong>{human('nachbarprofil')}</strong> (<code>nachbarprofil</code>): das Altersprofil der Nachbarschaft
              ohne den Ort selbst.
            </li>
            <li>
              <strong>{human('fremdprofil')}</strong> (<code>fremdprofil</code>): die Gegenprobe – dasselbe
              Nachbarprofil, aber aus einem anderen Bezirk. Es darf <em>nicht</em> nachweisbar sein.
            </li>
            <li>
              <strong>{human('fremdprofil_im_bezirk')}</strong> (<code>fremdprofil_im_bezirk</code>): die zweite
              Gegenprobe – ein Nachbarprofil aus demselben Bezirk, aber vom falschen Ort.
            </li>
            <li>
              <strong>{human('bandbreite')}</strong> (<code>bandbreite</code>): ein Vergleichswert, der nicht von der
              Umgebung abhängt – er ist deshalb in jeder Zeile gleich.
            </li>
          </ul>
          <p>
            Eine Gegenprobe mit dem <em>höheren</em> Zahlenwert ist das klarere Nein: Sie erklärt viel, aber nicht den
            richtigen Ort. Auf Bezirksebene scheitern die Gegenproben <em>und</em> die echte Zuordnung. Die Umgebung
            sagt dort nur noch etwas über den Bezirk, nicht mehr über den einzelnen Ort.
          </p>
          <VerdictLegend />
        </More>

        <More summary="Wie sehr gleichen sich zwei Hälften einer Bezirksregion? Übereinstimmung nach Klassenbreite">
        <p className="small muted">Je kleiner die Klassenbreite, desto feiner die Altersachse. Beim Vergröbern nimmt die Übereinstimmung der beiden Hälften leicht ab.</p>
        <div className="card">
          <BarProfile
            data={aufData}
            format={(v) => pct(v, 0)}
            valueName="Übereinstimmung der beiden Hälften"
            height={200}
            caption="Je kleiner die Klassenbreite, desto feiner die Altersachse. Breite 1 ist die feinste Auflösung."
            table={
              <TableView summary="Übereinstimmung nach Klassenbreite als Tabelle">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col" className="num">Klassenbreite</th>
                      <th scope="col" className="num">Übereinstimmung</th>
                      <th scope="col" className="num">Vertrauensbereich</th>
                    </tr>
                  </thead>
                  <tbody>
                    {aufl.map((r, i) => (
                      <tr key={i}>
                        <td className="num">{n0(num(r, 'binbreite'))}</td>
                        <td className="num">{pct(num(r, 'uebereinstimmung'), 1)}</td>
                        <td className="num">
                          {pct(num(r, 'ci_lo'), 1)} bis {pct(num(r, 'ci_hi'), 1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableView>
            }
          />
        </div>
        </More>

        <More summary="Dieselben Vermutungen mit zwei Arten, Belege zurückzuhalten">
          <VerdictMatrix
            rowHeader="Vermutung"
            columns={['Belege aus zurückgehaltenen Bezirken', 'Belege aus der anderen Hälfte derselben Bezirksregion']}
            rows={hypsBeide.map((h) => ({
              label: human(h),
              cells: [
                <AnswerCell key="a" r={verdicts.find((r) => r['hypothese'] === h)} />,
                <AnswerCell key="b" r={regionen.find((r) => r['hypothese'] === h)} />,
              ],
            }))}
            caption="Die echte Zuordnung und der Vergleichswert bleiben in beiden Rechnungen nachweisbar. In der Hälften-Rechnung sind beide Gegenproben sicher nicht vorhanden – dort besteht die Gegenprobe vollständig. Mit zurückgehaltenen Bezirken ist die Gegenprobe aus einem anderen Bezirk noch nachweisbar."
          />
          <p className="small muted">
            Weil keine Person in beiden Hälften gezählt ist, misst die Streuung zwischen den Hälften (Kennzahl{' '}
            {n0(num(s, 'beta'))}, Vertrauensbereich {n0(num(s, 'ci_lo'))} bis {n0(num(s, 'ci_hi'))}, aus{' '}
            {n0(num(s, 'paare'))} Paaren) keine Messungenauigkeit, sondern wie stark die Planungsräume einer
            Bezirksregion in ihrem Altersaufbau voneinander abweichen.
          </p>
        </More>

        <More summary={`Rechenproben und nicht gemessene Räume: ${n0(heil)} von ${n0(summen.length)} Proben ohne Verletzung`}>
          <p className="small muted">
            Die veröffentlichten Zahlen sind in sich stimmig: Feine Klassen, grobe Klassen und Geschlechter
            summieren sich jeweils auf die Einwohnerzahl.
          </p>
          <Note k="Nicht gemessen heißt nicht null:">
            2 Planungsräume sind ohne jede Zahl veröffentlicht. Sie werden <strong>nicht mit Null und nicht mit einem
            Mittelwert gefüllt</strong> – was nicht gemessen wurde, wird gezählt und verworfen.
          </Note>
          <div className="tbl-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Prüfung</th>
                  <th scope="col" className="num">Verletzt von … Planungsräumen</th>
                </tr>
              </thead>
              <tbody>
                {summen.map((r, i) => (
                  <tr key={i}>
                    <td>{r['befund']}</td>
                    <td className="num">
                      {n0(num(r, 'verletzt_von'))}
                      {numOr(r, 'verletzt_von') === 0 ? ' (keine Verletzung)' : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </More>

        <GuessSummary prefix="uc5" gesamt={3} />
      </Section>
    </Page>
  );
}

createRoot(document.getElementById('root')!).render(<Uc5 />);
