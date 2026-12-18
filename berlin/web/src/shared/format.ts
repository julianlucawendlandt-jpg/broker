/** Zahlen in deutscher Schreibweise - alles, was auf den Seiten steht, geht hierdurch. */
const de = (opts: Intl.NumberFormatOptions) => new Intl.NumberFormat('de-DE', opts);

const f0 = de({ maximumFractionDigits: 0 });
const f1 = de({ minimumFractionDigits: 1, maximumFractionDigits: 1 });
const f2 = de({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
const f3 = de({ minimumFractionDigits: 3, maximumFractionDigits: 3 });
const eur = de({ style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });

export const n0 = (v: number | null): string => (v === null ? '–' : f0.format(v));
export const n1 = (v: number | null): string => (v === null ? '–' : f1.format(v));
export const n2 = (v: number | null): string => (v === null ? '–' : f2.format(v));
export const n3 = (v: number | null): string => (v === null ? '–' : f3.format(v));
export const euro = (v: number | null): string => (v === null ? '–' : eur.format(v));

/** Anteil 0…1 als Prozent. */
export const pct = (v: number | null, digits = 1): string =>
  v === null ? '–' : de({ minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v * 100) + ' %';

/** Prozentpunkte mit Vorzeichen, fuer Differenzen zweier Anteile. */
export const pp = (v: number | null, digits = 1): string =>
  v === null ? '–' : (v > 0 ? '+' : v < 0 ? '−' : '±') + f(Math.abs(v * 100), digits) + ' Pp.';

const f = (v: number, digits: number): string =>
  de({ minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v);

/** Vorhersagegewinn: kleine Zahlen, aber das Vorzeichen zaehlt. */
export const gain = (v: number | null): string => {
  if (v === null) return '–';
  const s = v < 0 ? '−' : '+';
  const a = Math.abs(v);
  if (a === 0) return '0';
  if (a < 0.0001) return s + a.toExponential(2).replace('.', ',').replace('e-', '·10⁻');
  return s + f(a, a < 0.01 ? 4 : 3);
};

/** Stunde als Uhrzeitspanne, z. B. 18 -> "18–19 Uhr". */
export const hourLabel = (h: number): string => `${String(h).padStart(2, '0')}–${String((h + 1) % 24).padStart(2, '0')} Uhr`;

export const monthName = (m: number): string =>
  ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'][m - 1] ?? String(m);

/** Technische Kurznamen der Hypothesen in lesbares Deutsch. */
const words: Record<string, string> = {
  regen: 'Regen',
  dunkelheit: 'Dunkelheit',
  feiertag: 'gesetzlicher Feiertag',
  ferientag: 'Schulferientag',
  hitzetag: 'Hitzetag (über 30 °C)',
  hoechsttemperatur: 'Höchsttemperatur',
  niederschlag_mm: 'Niederschlag (mm)',
  jahreswechsel: 'Jahreswechsel',
  dunkel_anteil: 'Dunkelheit (Anteil der Stunde)',
  daemmerung: 'Dämmerung',
  daemmerung_anteil: 'Dämmerung (Anteil der Stunde)',
  nacht: 'feste Nachtspanne 22–04 Uhr',
  nachtstunden: 'feste Nachtspanne',
  polizei_dunkelheit: 'Lichtangabe der Polizei',
  bandbreite: 'Bandbreite der Altersklasse',
  nachbarprofil: 'Profil der Nachbarschaft',
  fremdprofil: 'Gegenprobe: Profil aus anderem Bezirk',
  fremdprofil_im_bezirk: 'Gegenprobe: falscher Ort im selben Bezirk',
  vorjahresprofil: 'Profil desselben Namens im Vorjahr',
  selten_x_vorjahresprofil: 'seltener Name × Vorjahresprofil',
  aussenstadt: 'Außenstadt',
  grosse_flaeche: 'große Fläche',
  weite_anfahrt: 'weite Anfahrt',
  insgesamt: 'insgesamt',
};
export const human = (key: string): string => words[key] ?? key.replace(/_/g, ' ');
