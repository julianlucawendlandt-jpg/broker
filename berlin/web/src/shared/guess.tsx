/** Mitraten: Bevor die Auswertung ihre Antwort zeigt, tippt der Lesende selbst.
 *
 *  Das ist nicht Dekoration. Der Kernbefund dieses Beitrags lautet: „kein Effekt gefunden"
 *  und „sicher kein Effekt vorhanden" sind zwei verschiedene Dinge. Wer vorher tippt,
 *  merkt den Unterschied am eigenen Irrtum - und das bleibt haengen, wo ein Absatz es nicht tut.
 *
 *  Der Tippstand liegt im localStorage und laeuft ueber alle sechs Seiten mit.
 *  Jede Tipp-Kennung beginnt mit der Use-Case-Nummer, z. B. "uc3-nachtspanne". */
import { useState, useSyncExternalStore, type ReactNode } from 'react';
import { verdict, type VerdictKey } from './verdict';

const KEY = 'berlin-daten-tipps-v1';

export interface GuessRecord {
  guess: string;
  correct: boolean;
}
export type GuessStore = Record<string, GuessRecord>;

const read = (): GuessStore => {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw === null) return {};
    const parsed: unknown = JSON.parse(raw);
    return parsed !== null && typeof parsed === 'object' ? (parsed as GuessStore) : {};
  } catch {
    return {};
  }
};

let store: GuessStore = typeof localStorage === 'undefined' ? {} : read();
const subscribers = new Set<() => void>();

const commit = (next: GuessStore): void => {
  store = next;
  try {
    localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    /* privater Modus: der Stand gilt dann nur fuer diese Seite */
  }
  subscribers.forEach((f) => f());
};

export function useGuesses(): GuessStore {
  return useSyncExternalStore(
    (f) => {
      subscribers.add(f);
      return () => {
        subscribers.delete(f);
      };
    },
    () => store,
    () => store,
  );
}

export const recordGuess = (id: string, guess: string, correct: boolean): void =>
  commit({ ...store, [id]: { guess, correct } });

export const resetGuesses = (): void => commit({});

/** Zaehlt Tipps, wahlweise nur die einer Seite (Praefix "uc3"). */
export function tally(s: GuessStore, prefix?: string): { answered: number; correct: number } {
  let answered = 0;
  let correct = 0;
  for (const [id, rec] of Object.entries(s)) {
    if (prefix !== undefined && !id.startsWith(`${prefix}-`)) continue;
    answered += 1;
    if (rec.correct) correct += 1;
  }
  return { answered, correct };
}

/* ---------- Die drei Antworten, aus denen getippt wird ---------- */

interface Option {
  key: VerdictKey;
  label: string;
  sub: string;
}

const OPTIONS: Option[] = [
  { key: 'RECOVERABLE', label: 'Ja, das steckt drin', sub: 'Der Zusammenhang lässt sich belegen.' },
  {
    key: 'ABSENT_AT_ADEQUATE_POWER',
    label: 'Nein, den gibt es nicht',
    sub: 'Und die Daten hätten gereicht, ihn zu finden.',
  },
  { key: 'UNDERPOWERED', label: 'Dafür reichen die Daten nicht', sub: 'Weder belegen noch ausschließen.' },
];

/**
 * Eine Tipprunde.
 *
 * @param id        eindeutig, beginnt mit der Use-Case-Nummer: "uc4-dunkelheit-rad"
 * @param frage     die Frage in Alltagssprache, ohne Fachbegriff
 * @param antwort   die Antwort aus den Daten - Verdict-Schluessel oder deutsches Wort aus der TSV
 * @param aufloesung warum das so ist; erscheint erst nach dem Tipp
 */
export function Guess({
  id,
  frage,
  hinweis,
  antwort,
  aufloesung,
}: {
  id: string;
  frage: ReactNode;
  hinweis?: ReactNode;
  antwort: string | undefined;
  aufloesung: ReactNode;
}) {
  const guesses = useGuesses();
  const mine = guesses[id];
  const truth = verdict(antwort);
  const done = mine !== undefined;
  const right = mine?.correct === true;

  return (
    <section className="guess" data-done={done ? 'ja' : 'nein'} aria-labelledby={`${id}-f`}>
      <p className="guess-kicker">
        <span aria-hidden="true">●</span> Tippen Sie mit
      </p>
      <h3 className="guess-frage" id={`${id}-f`}>
        {frage}
      </h3>
      {hinweis ? <p className="guess-hinweis">{hinweis}</p> : null}

      <div className="guess-opts" role="group" aria-labelledby={`${id}-f`}>
        {OPTIONS.map((o) => {
          const chosen = mine?.guess === o.key;
          const isTruth = done && truth.key === o.key;
          return (
            <button
              key={o.key}
              type="button"
              className="guess-opt"
              data-chosen={chosen ? 'ja' : undefined}
              data-truth={isTruth ? 'ja' : undefined}
              aria-pressed={done ? chosen : undefined}
              disabled={done}
              onClick={() => {
                if (!done) recordGuess(id, o.key, o.key === truth.key);
              }}
            >
              <span className="guess-opt-label">{o.label}</span>
              <span className="guess-opt-sub">{o.sub}</span>
              {done ? (
                <span className="guess-opt-mark">
                  {isTruth ? <strong>✓ So sagen es die Daten</strong> : null}
                  {chosen && !isTruth ? <em>✗ Ihr Tipp</em> : null}
                  {chosen && isTruth ? <em> – und Ihr Tipp</em> : null}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>

      {done ? (
        <div className="guess-reveal" role="status">
          <p className="guess-urteil">
            <span className={`verdict big ${truth.css}`}>
              <span className="sym" aria-hidden="true">
                {truth.symbol}
              </span>
              <span>{truth.label}</span>
            </span>
            <span className={`guess-score ${right ? 'ok' : 'miss'}`}>
              {right ? 'Richtig getippt.' : 'Daneben – und genau das ist der Punkt.'}
            </span>
          </p>
          <p className="guess-text">{aufloesung}</p>
        </div>
      ) : (
        <p className="guess-wait">Die Auswertung verrät ihre Antwort, sobald Sie getippt haben.</p>
      )}
    </section>
  );
}

/** Tippstand einer Seite, gehoert ans Seitenende. */
export function GuessSummary({ prefix, gesamt }: { prefix: string; gesamt: number }) {
  const { answered, correct } = tally(useGuesses(), prefix);
  if (answered === 0) return null;
  return (
    <p className="guess-summary" role="status">
      Ihr Tippstand auf dieser Seite: <strong>{correct} von {answered}</strong> richtig
      {answered < gesamt ? <> – {gesamt - answered} Frage{gesamt - answered === 1 ? '' : 'n'} warten noch.</> : '.'}
    </p>
  );
}

/** Kompakter Stand fuer die Kopfzeile. */
export function ScoreChip({ prefix }: { prefix?: string }) {
  const { answered, correct } = tally(useGuesses(), prefix);
  if (answered === 0) return null;
  return (
    <span className="scorechip" title="Ihre richtigen Tipps">
      <span aria-hidden="true">◆</span> {correct}/{answered} richtig
    </span>
  );
}

/* ---------- Zahlen schaetzen ---------- */

/**
 * Eine Schaetzrunde: Der Lesende zieht einen Regler auf seine Vermutung, dann faellt der Vorhang.
 * Trifft er die Groessenordnung (Standard: Faktor 2), gilt der Tipp als richtig.
 */
export function GuessNumber({
  id,
  frage,
  hinweis,
  min,
  max,
  step = 1,
  start,
  antwort,
  einheit,
  format,
  faktor = 2,
  aufloesung,
}: {
  id: string;
  frage: ReactNode;
  hinweis?: ReactNode;
  min: number;
  max: number;
  step?: number;
  start: number;
  antwort: number;
  einheit: string;
  format: (v: number) => string;
  faktor?: number;
  aufloesung: ReactNode;
}) {
  const guesses = useGuesses();
  const mine = guesses[id];
  const done = mine !== undefined;
  const getippt = done ? Number(mine.guess) : null;
  const [wert, setWert] = useState(start);

  const pos = (v: number): string => `${Math.max(0, Math.min(100, ((v - min) / (max - min || 1)) * 100))}%`;
  const right = mine?.correct === true;
  const faktorAb =
    getippt === null || antwort === 0 ? null : getippt >= antwort ? getippt / antwort : antwort / Math.max(getippt, 1e-9);

  return (
    <section className="guess" data-done={done ? 'ja' : 'nein'} aria-labelledby={`${id}-f`}>
      <p className="guess-kicker">
        <span aria-hidden="true">●</span> Schätzen Sie
      </p>
      <h3 className="guess-frage" id={`${id}-f`}>
        {frage}
      </h3>
      {hinweis ? <p className="guess-hinweis">{hinweis}</p> : null}

      {done ? (
        <div className="scale" role="img" aria-label={`Ihr Tipp: ${format(getippt ?? 0)} ${einheit}. Tatsächlich: ${format(antwort)} ${einheit}.`}>
          <div className="scale-bar">
            <span className="scale-pin guess-pin" style={{ left: pos(getippt ?? min) }}>
              <span className="scale-lab">Ihr Tipp<br />
                <b>{format(getippt ?? 0)}</b>
              </span>
            </span>
            <span className="scale-pin truth-pin" style={{ left: pos(antwort) }}>
              <span className="scale-lab">Tatsächlich<br />
                <b>{format(antwort)}</b>
              </span>
            </span>
          </div>
          <div className="scale-ends">
            <span>{format(min)}</span>
            <span>{format(max)} {einheit}</span>
          </div>
        </div>
      ) : (
        <div className="controls" style={{ marginTop: '0.9rem' }}>
          <label className="control" style={{ flex: '1 1 22rem' }}>
            <span>Ihre Schätzung</span>
            <input
              type="range"
              min={min}
              max={max}
              step={step}
              value={wert}
              onChange={(e) => setWert(Number(e.target.value))}
              aria-valuetext={`${format(wert)} ${einheit}`}
              style={{ width: '100%' }}
            />
          </label>
          <output className="tabular" style={{ fontSize: '1.5rem', fontWeight: 700 }}>
            {format(wert)} <span className="small muted">{einheit}</span>
          </output>
          <button
            type="button"
            className="guess-go"
            onClick={() => recordGuess(id, String(wert), Math.max(wert, antwort) / Math.max(Math.min(wert, antwort), 1e-9) <= faktor)}
          >
            Vorhang auf
          </button>
        </div>
      )}

      {done ? (
        <div className="guess-reveal" role="status">
          <p className="guess-urteil">
            <span className={`guess-score ${right ? 'ok' : 'miss'}`}>
              {right
                ? '✓ Größenordnung getroffen.'
                : faktorAb === null
                  ? '✗ Daneben.'
                  : `✗ Um das ${format(Math.round(faktorAb * 10) / 10)}-Fache daneben – und genau das ist der Punkt.`}
            </span>
          </p>
          <p className="guess-text">{aufloesung}</p>
        </div>
      ) : null}
    </section>
  );
}
