/** Die vier moeglichen Antworten des Verfahrens - in Zeichen, Wort und Erklaerung. */
export type VerdictKey =
  | 'RECOVERABLE'
  | 'ABSENT_AT_ADEQUATE_POWER'
  | 'UNDERPOWERED'
  | 'NOT_SEPARABLE'
  | 'NOT_EVALUATED';

export interface VerdictInfo {
  key: VerdictKey;
  symbol: string;
  /** Kurzwort fuer Abzeichen und Tabellen. */
  label: string;
  /** Ein Satz fuer Leserinnen und Leser ohne Vorwissen. */
  meaning: string;
  /** CSS-Klasse; die Farbe ist Zugabe, nie der einzige Traeger. */
  css: string;
  /** Ist es ueberhaupt eine Antwort ueber die Stadt? */
  isAnswer: boolean;
}

const table: Record<VerdictKey, VerdictInfo> = {
  RECOVERABLE: {
    key: 'RECOVERABLE',
    symbol: '++',
    label: 'nachweisbar',
    meaning:
      'Der Zusammenhang zeigt sich auf Daten, die die Rechnung vorher nicht gesehen hat, und hält dem Zufallstest stand.',
    css: 'v-ja',
    isAnswer: true,
  },
  ABSENT_AT_ADEQUATE_POWER: {
    key: 'ABSENT_AT_ADEQUATE_POWER',
    symbol: '--',
    label: 'sicher nicht vorhanden',
    meaning:
      'Der Zusammenhang kommt in diesen Daten nicht vor – und die Datenmenge hätte gereicht, ihn zu finden, wenn es ihn gäbe. Ein belegtes Nein.',
    css: 'v-nein',
    isAnswer: true,
  },
  UNDERPOWERED: {
    key: 'UNDERPOWERED',
    symbol: '?',
    label: 'zu wenig Daten',
    meaning:
      'Diese Daten reichen nicht aus, um den Zusammenhang zu belegen oder auszuschließen. Das ist eine Aussage über die Datenmenge, nicht über die Stadt.',
    css: 'v-offen',
    isAnswer: false,
  },
  NOT_EVALUATED: {
    key: 'NOT_EVALUATED',
    symbol: '·',
    label: 'nicht geprüft',
    meaning:
      'Diese Frage wurde hier gar nicht gestellt – meist, weil die Voraussetzung dafür fehlt. Keine Aussage, in keine Richtung.',
    css: 'v-untrennbar',
    isAnswer: false,
  },
  NOT_SEPARABLE: {
    key: 'NOT_SEPARABLE',
    symbol: '×',
    label: 'nicht trennbar',
    meaning:
      'Der Zusammenhang lässt sich grundsätzlich nicht von anderen Einflüssen trennen; mehr Daten derselben Art ändern das nicht.',
    css: 'v-untrennbar',
    isAnswer: false,
  },
};

/** Nimmt den Schluessel des Kerns (RECOVERABLE …) oder die deutsche Ampel ("nachweisbar" …). */
export function verdict(raw: string | undefined): VerdictInfo {
  const v = (raw ?? '').trim();
  if (v in table) return table[v as VerdictKey];
  switch (v.toLowerCase()) {
    case 'nachweisbar':
      return table.RECOVERABLE;
    case 'sicher nicht vorhanden':
      return table.ABSENT_AT_ADEQUATE_POWER;
    case 'zu wenig daten':
      return table.UNDERPOWERED;
    case 'nicht trennbar':
      return table.NOT_SEPARABLE;
    case 'nicht geprüft':
    case 'nicht geprueft':
      return table.NOT_EVALUATED;
    default:
      return table.UNDERPOWERED;
  }
}

export const allVerdicts: VerdictInfo[] = [
  table.RECOVERABLE,
  table.ABSENT_AT_ADEQUATE_POWER,
  table.UNDERPOWERED,
  table.NOT_SEPARABLE,
];
