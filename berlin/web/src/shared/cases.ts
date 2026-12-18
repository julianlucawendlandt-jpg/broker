/** Die sechs Use Cases: was auf jeder Seite im Kopf und im Menue steht. */
export interface CaseMeta {
  id: 'uc1' | 'uc2' | 'uc3' | 'uc4' | 'uc5' | 'uc6';
  /** Ordnername in public/data/ */
  dir: string;
  nav: string;
  title: string;
  question: string;
  /** Ein Satz Ergebnis - das, was man mitnimmt. */
  takeaway: string;
  datasets: { label: string; href: string }[];
  license: string;
}

export const cases: CaseMeta[] = [
  {
    id: 'uc1',
    dir: 'uc1_radverkehr',
    nav: 'Radverkehr',
    title: 'Wie lange muss Berlin zählen?',
    question:
      'Berlin zählt Radverkehr an 24 Dauerzählstellen. Wie viele Zählstellenwochen braucht es, um eine Veränderung wirklich zu belegen – und was kostet das?',
    takeaway:
      'Für Trennschärfe 80 % genügen 10 Zählstellenwochen; der günstigste Entwurf im Raster sind 6 Zählstellen über 1 Woche für 8.100 Euro.',
    datasets: [
      { label: 'Radzähldaten in Berlin (Dauerzählstellen, Stundenwerte)', href: 'https://daten.berlin.de/datensaetze/radzahldaten-in-berlin' },
      { label: 'Wetter: DWD Climate Data Center, Station Berlin-Tempelhof (00433)', href: 'https://opendata.dwd.de/climate_environment/CDC/' },
      { label: 'Schulferien: OpenHolidays API', href: 'https://www.openholidaysapi.org/' },
    ],
    license: 'dl-de/by-2-0',
  },
  {
    id: 'uc2',
    dir: 'uc2_feuerwehr',
    nav: 'Feuerwehr',
    title: 'Wann und wo die Feuerwehr gebraucht wird',
    question:
      'Verschieben Hitze, Feiertage und Ferien den Einsatzbedarf? Und hat sich die Hilfsfrist wirklich verbessert, wenn der veröffentlichte Anteil steigt?',
    takeaway:
      'Hitze, Jahreswechsel und Schulferien verschieben den Bedarf, ein gesetzlicher Feiertag nicht. Und der steigende Hilfsfristanteil fällt mit einem um 30 % kleineren Nenner zusammen.',
    datasets: [
      { label: 'Open Data der Berliner Feuerwehr', href: 'https://daten.berlin.de/datensaetze/open-data-der-berliner-feuerwehr' },
      { label: 'Lebensweltlich orientierte Räume (LOR) 2021', href: 'https://daten.berlin.de/datensaetze/lor-planungsraeume-2021' },
      { label: 'Wetter: DWD Climate Data Center, Station Berlin-Tempelhof (00433)', href: 'https://opendata.dwd.de/climate_environment/CDC/' },
    ],
    license: 'CC BY 3.0 DE / dl-de/by-2-0',
  },
  {
    id: 'uc3',
    dir: 'uc3_fahrraddiebstahl',
    nav: 'Fahrraddiebstahl',
    title: 'Wann werden Fahrräder gestohlen?',
    question:
      'Sagt die Uhrzeit etwas über Fahrraddiebstahl – oder ist es die Dunkelheit? Und hält der Befund, wenn man nur die scharf erfassten Tatzeiten zählt?',
    takeaway:
      'Die Uhrzeit sagt etwas, die Helligkeit nichts. Drei von vier Diebstählen haben keine brauchbare Tatzeit – wer sie mitzählt, misst das Anzeigeverhalten statt der Tat.',
    datasets: [
      { label: 'Fahrraddiebstahl in Berlin (Polizei Berlin)', href: 'https://daten.berlin.de/datensaetze/fahrraddiebstahl-berlin' },
    ],
    license: 'dl-de/by-2-0',
  },
  {
    id: 'uc4',
    dir: 'uc4_unfaelle',
    nav: 'Unfälle',
    title: 'Wen trifft es im Dunkeln?',
    question:
      'Sagt die Dunkelheit vorher, wann Unfälle passieren – über den Verkehr hinaus, der ohnehin da war? Und gilt die Antwort für alle Verkehrsarten gleich?',
    takeaway:
      'Für Rad- und Fußgängerunfälle ja, für Kraftradunfälle sicher nicht. Die gepoolte Frage beantwortet sich anders als jede ihrer Teilfragen.',
    datasets: [
      { label: 'Unfallatlas (Statistische Ämter des Bundes und der Länder)', href: 'https://unfallatlas.statistikportal.de/' },
      { label: 'Straßenverkehrsunfälle in Berlin (Katalogeintrag)', href: 'https://daten.berlin.de/datensaetze/strassenverkehrsunfalle-in-berlin' },
    ],
    license: 'dl-de/by-2-0',
  },
  {
    id: 'uc5',
    dir: 'uc5_einwohner',
    nav: 'Einwohner',
    title: 'Wie weit reicht die Nachbarschaft?',
    question:
      'Trägt die feine Alterseinteilung mehr über einen Ort als die grobe – und wie weit reicht die Ähnlichkeit eines Planungsraums mit seiner Umgebung?',
    takeaway:
      'Bis zum Prognoseraum nachweisbar, auf Bezirksebene sicher nicht vorhanden: Wer Altersdaten über Bezirke mittelt, mittelt das Kleinräumige weg.',
    datasets: [
      {
        label: 'Einwohnerinnen und Einwohner in LOR-Planungsräumen am 31.12.2025 (AfS)',
        href: 'https://daten.berlin.de/datensaetze/einwohnerinnen-und-einwohner-in-berlin-in-lor-planungsraumen-am-31-12-2025',
      },
    ],
    license: 'CC BY',
  },
  {
    id: 'uc6',
    dir: 'uc6_vornamen',
    nav: 'Vornamen',
    title: 'Was verrät ein Vorname über den Bezirk?',
    question:
      'Sagt das Vorjahresprofil eines Namens vorher, wo er beurkundet wird? Und was kann die veröffentlichte Liste gar nicht verraten, weil kleine Zellen entfernt sind?',
    takeaway:
      'Der Befund hält – aber jede der drei Auffüllungen der entfernten Zellen macht die Gegenprobe nachweisbar: Die Lücke zu schließen erzeugt genau den Befund, den sie verdeckt.',
    datasets: [
      { label: 'Liste der häufigen Vornamen in Berlin (Standesämter)', href: 'https://daten.berlin.de/datensaetze/liste-der-haufigen-vornamen-in-berlin' },
      { label: 'Aufbereitung: BerlinOnline GmbH', href: 'https://github.com/berlin/haeufige-vornamen-berlin' },
    ],
    license: 'CC BY 3.0 DE',
  },
];

export const caseById = (id: CaseMeta['id']): CaseMeta => {
  const c = cases.find((x) => x.id === id);
  if (!c) throw new Error(`Unbekannter Use Case: ${id}`);
  return c;
};
