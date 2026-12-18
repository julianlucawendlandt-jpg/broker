# Sechs kleine Frontends zu den sechs Use Cases

Dies ist die Anzeigeseite des Wettbewerbsbeitrags zum **Open-Data-Wettbewerb Berlin 2026/27**.
Jeder Use Case aus `berlin/` bekommt hier eine eigene, für sich lesbare Seite. Die Auswertung
selbst läuft in Python (`berlin/uc<n>_*/`); dieses Verzeichnis zeigt nur, was dabei herausgekommen
ist — ohne eine einzige Zahl nachzurechnen.

## Wie die Seiten aufgebaut sind

Jede Seite folgt derselben Dramaturgie, und zwar in dieser Reihenfolge:

1. **Das Bedienbare steht oben.** Über der Falz liegt kein Absatz, sondern ein Regler, eine
   Knopfreihe oder eine Auswahl — und daneben die Kennzahlen, die sich dabei ändern.
2. **Dann wird getippt.** Bevor die Auswertung ihre Antwort zeigt, wählt der Lesende selbst:
   „Ja, das steckt drin" / „Nein, den gibt es nicht" / „Dafür reichen die Daten nicht".
   Erst danach fällt der Vorhang. Das ist kein Beiwerk: Der Kernbefund dieses Beitrags ist, dass
   „nichts gefunden" und „sicher nicht vorhanden" zwei verschiedene Dinge sind — und das merkt
   man am eigenen Irrtum besser als an einem Absatz. Der Tippstand steht in `localStorage` und
   läuft über alle sechs Seiten mit.
3. **Erklärender Text wartet in Klappfächern.** Methodik, vollständige Antwortmatrizen und lange
   Tabellen sind vorhanden, stehen aber nicht im Weg.

Wo eine Kennzahl die Antwort einer Tipprunde verraten würde, bleibt sie verdeckt, bis getippt
wurde. Das betrifft uc3, uc4 und uc5.

| Seite | Use Case | Was man dort sieht |
| --- | --- | --- |
| `index.html` | Übersicht | Eine Tipprunde zum Aufwärmen, die sechs Fragen, die vier möglichen Antworten und der Tippstand über alle Seiten |
| `uc1.html` | Radverkehr | Ein Rechner: Welche Veränderung soll nachweisbar sein — wie viele Zählstellen, wie viele Wochen, wie viele Euro? |
| `uc2.html` | Feuerwehr | Was den Einsatzbedarf verschiebt; der Hilfsfristanteil neben seinem Nenner |
| `uc3.html` | Fahrraddiebstahl | Das Stundenprofil; und wie der Befund kippt, je nachdem wie scharf die Tatzeit erfasst ist |
| `uc4.html` | Unfälle | Wen die Dunkelheit trifft — über den Verkehr hinaus, der ohnehin da war |
| `uc5.html` | Einwohner | Wie weit die Ähnlichkeit eines Planungsraums mit seiner Umgebung reicht |
| `uc6.html` | Vornamen | Was die veröffentlichte Liste zeigt — und was sie gar nicht verraten kann |

## Woher die Zahlen kommen

Unter `public/data/<use case>/` liegt eine **unveränderte Kopie** dessen, was ein Lauf der
Auswertung geschrieben hat: die Tabellen (`*.tsv`), der deutsche Bericht (`bericht.txt`) und der
Herkunftsnachweis (`provenance.json`) mit SHA-256 jeder geladenen Datei, allen Einstellungen und
den Hashes, die der Kern über Datensatz und Spezifikation bildet.

Das ist Absicht: Was die Seite anzeigt, ist Byte für Byte das, was die Rechnung geliefert hat. Es
gibt keine Zwischenstufe, in der sich eine Zahl ändern könnte. Jede Seite verlinkt ihren eigenen
Bericht und Herkunftsnachweis direkt.

Die Kopie erneuern (nach einem neuen Lauf):

```bash
npm run data        # liest ../out/ und schreibt public/data/
```

## Bauen und ansehen

```bash
npm install
npm run data        # einmalig, falls public/data/ fehlt
npm run dev         # Entwicklungsserver auf http://localhost:5175
npm run build       # statische Dateien nach dist/
npm run preview     # das Gebaute ansehen, http://localhost:4175
```

`dist/` ist rein statisch und braucht keinen Server mit Logik — die Seiten laufen in jedem
Unterordner, auf jedem Webspace und auch von der Festplatte, weil alle Pfade relativ sind.

## Aufbau

```
web/
  index.html, uc1.html … uc6.html   je ein eigenständiger Einstiegspunkt
  src/
    shared/        von allen Seiten geteilt
      cases.ts     Titel, Frage, Ergebnis und Datensatzlinks je Use Case
      data.ts      Laden der TSV- und JSON-Dateien
      tsv.ts       TSV lesen; eine leere Zelle wird nie heimlich zu einer Null
      format.ts    deutsche Zahlen, Prozente, Uhrzeiten, lesbare Hypothesennamen
      verdict.ts   die vier Antworten mit Zeichen, Wort und Erklärung
      guess.tsx    die Tipprunden und der Tippstand über alle Seiten
      motion.ts    Zahlen zählen hoch, Balken wachsen — stumm bei prefers-reduced-motion
      ui.tsx       Seitenrahmen, Abschnitte, Kennzahlen, Ampel-Abzeichen, Quellen
      charts.tsx   Balken, Linien, Streudiagramm, Hantel, Antwortmatrix
      styles.css   ein Stylesheet, hell und dunkel
    pages/         je Use Case eine Datei, sonst nichts
  public/data/     unveränderte Kopie eines Laufs
  scripts/sync-data.mjs
```

## Barrierearmut

Die Teilnahmebedingungen bitten ausdrücklich darum; hier ist, was umgesetzt ist:

* **Information nie allein über Farbe.** Jede Antwort trägt ein Zeichen (`++`, `--`, `?`, `×`)
  *und* das deutsche Wort; hervorgehobene Balken sind zusätzlich schraffiert.
* **Bedienbar per Tastatur.** Jedes Diagramm ist ein eigener Tabstopp; mit den Pfeiltasten geht
  man durch die Werte, `Pos1`/`Ende` an den Anfang und ans Ende, `Esc` schließt den Hinweis.
  Sichtbare Fokusringe überall, ein „Zum Inhalt springen"-Link am Seitenanfang.
* **Zu jedem Diagramm die Zahlen als Tabelle**, ausklappbar unter der Grafik.
* **Kontraste** sind nachgerechnet, nicht geschätzt. Für Text und kleine Bedienmarken gelten
  eigene, dunklere Varianten der Signalfarben (`--ink-link`, `--ink-ok`, `--ink-miss`), weil die
  Markenpalette auf Weiß nur 4,1 : 1 (Blau), 2,9 : 1 (Orange) und 4,1 : 1 (Grün auf getöntem
  Grund) erreicht. Die Textvarianten liegen bei 5,1 bis 5,8 : 1, also über der AA-Schwelle von
  4,5 : 1. Die Farben der Diagrammmarken bleiben davon unberührt — dort gilt 3 : 1 gegen die
  Nachbarfläche. Heller und dunkler Modus haben je eigene Werte; `prefers-color-scheme` und
  `forced-colors` werden beachtet.
* **Bewegung ist abschaltbar.** Zählende Zahlen, wachsende Balken und das Aufblenden der
  Auflösung entfallen vollständig bei `prefers-reduced-motion`; die Werte springen dann sofort
  auf ihren Stand.
* **Die Tipprunden sind echte `<button>`-Elemente** in einer `role="group"`, die Auflösung ist
  ein `role="status"`, und ihr Ergebnis steht als Wort da („✓ So sagen es die Daten"), nicht nur
  als Farbe oder Rahmen.
* **Semantisches HTML**: echte Überschriftenhierarchie, `<table>` mit `<caption>` und
  `scope`-Attributen, Diagramme mit `role="img"` und beschreibendem `aria-label`, Sprache
  `lang="de"`.
* **Ohne JavaScript** steht in jeder Seite ein Hinweis, wo dieselben Zahlen als Bericht und
  Tabelle liegen.

## Lizenz

Quellcode: **MIT**. Darstellungen und Texte: **CC BY 4.0**.
Die zugrunde liegenden Daten stehen unter ihren eigenen Lizenzen; sie sind auf jeder Seite
einzeln mit Link, Lizenz und Quellenvermerk genannt.

## Eingesetzte Werkzeuge

React 19, TypeScript, Vite. Keine Diagrammbibliothek — alle Grafiken sind handgeschriebenes SVG,
damit Tastaturbedienung, Tabellenansicht und Kontraste nicht von einer fremden Vorgabe abhängen.
Beim Schreiben von Code und Text wurde Claude (Anthropic) eingesetzt; die inhaltliche
Verantwortung liegt bei den Einreichenden. Die Zahlen stammen ausschließlich aus dem
Auswertungslauf, nicht aus einem Sprachmodell.
