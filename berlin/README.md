# Berlin Open Data — Anwendungen des Recoverability-Frameworks

Dieser Ordner ist der Wettbewerbsbeitrag zum **Open-Data-Wettbewerb Berlin**. Er wendet das
Framework aus `src/core` (Recoverability) und `src/evalcore` (Evaluation) auf Berliner offene
Daten an — **ohne eine Zeile am Kern zu ändern**. Jeder Use Case liegt in einem eigenen
Unterordner, ist für sich lauffähig und importiert den Kern nur.

## Worum es geht

Ein Dashboard zeigt, was in den Daten steht. Es sagt nicht, **ob es das zeigt, weil es so ist,
oder weil zu wenig gemessen wurde**. Genau das ist die Frage dieses Frameworks:

| Antwort | Bedeutung |
| --- | --- |
| `++` nachweisbar | Der Effekt zeigt sich auf zurückgehaltenen Daten und hält dem Zufallstest stand. |
| `--` sicher nicht vorhanden | Der Effekt kommt nicht vor — **und die Datenmenge hätte gereicht**, ihn zu finden. |
| `?` zu wenig Daten | Diese Daten reichen nicht aus. Eine Aussage über die Datenmenge, nicht über die Stadt. |
| `x` nicht trennbar | Der Effekt ist grundsätzlich nicht von anderen Einflüssen zu trennen; mehr Daten derselben Art ändern das nicht. |

Der mittlere Fall ist der, den sonst niemand liefert: ein **belegbares Nein**. Und wo die
Antwort „zu wenig Daten“ lautet, rechnet das Framework aus, **wie viel mehr** es bräuchte — in
Zählstellenwochen, in Euro.

## Die Use Cases

| Ordner | Frage | Daten | Status |
| --- | --- | --- | --- |
| [`uc1_radverkehr/`](uc1_radverkehr/README.md) | Wie lange muss Berlin zählen, um eine Veränderung im Radverkehr zu belegen? | Radzähldaten der Dauerzählstellen (SenUMVK), DWD, Ferienkalender | **fertig** |
| [`uc2_feuerwehr/`](uc2_feuerwehr/README.md) | Wann und wo wird die Feuerwehr gebraucht — und hat sich die Hilfsfrist wirklich verbessert? | Open Data der Berliner Feuerwehr, LOR 2021, DWD | **fertig** |
| [`uc3_fahrraddiebstahl/`](uc3_fahrraddiebstahl/README.md) | Wann werden Fahrräder gestohlen — und hält der Befund, wenn man nur die scharf erfassten Tatzeiten zählt? | Fahrraddiebstahl (Polizei Berlin) | **fertig** |
| [`uc4_unfaelle/`](uc4_unfaelle/README.md) | Wen trifft es im Dunkeln — über den Verkehr hinaus, der ohnehin da war? | Unfallatlas (Statistische Ämter des Bundes und der Länder) | **fertig** |
| [`uc5_einwohner/`](uc5_einwohner/README.md) | Trägt die feine Alterseinteilung mehr über einen Ort als die grobe — und wie weit reicht die Ähnlichkeit mit der Umgebung? | Einwohner in LOR-Planungsräumen (AfS) — *der katalogisierte Link liefert HTML; der Befund ist Teil des Use Case* | **fertig** |
| [`uc6_vornamen/`](uc6_vornamen/README.md) | Was verrät ein Vorname über den Bezirk — und was kann die veröffentlichte Liste gar nicht verraten? | Häufige Vornamen in Berlin (Standesämter) | **fertig** |

## Was dabei herausgekommen ist

Je ein Satz pro Use Case; die Zahlen stehen in `out/<use case>/` und sind im jeweiligen README
mit Lauf und Einstellungen belegt.

| Use Case | Befund |
| --- | --- |
| **uc1** Radverkehr | Regen, Feiertag, Ferientag und Dunkelheit sind alle vier **nachweisbar** — und die Frage „wie lange muss Berlin zählen?“ bekommt eine Zahl: für Trennschärfe 80 % beim Zieleffekt genügen **10 Zählstellenwochen**, der günstigste Entwurf im Raster sind 6 Zählstellen über 1 Woche für **8 100 EUR**. |
| **uc2** Feuerwehr | Hitze, Jahreswechsel und Schulferien verschieben den Einsatzbedarf, ein **gesetzlicher Feiertag nicht** (belegtes Nein bei Trennschärfe 1,00). Der einzelne Kalendertag wiederholt sich nicht (Übereinstimmung 0,21): Für die Planung taugt die Jahreszeit, nicht das Datum. |
| **uc3** Fahrraddiebstahl | **Die Uhrzeit sagt etwas, die Helligkeit nichts**: Die feste Nachtspanne 22–04 Uhr ist nachweisbar, die berechnete Dunkelheit desselben Tages bei voller Trennschärfe nicht. Und: Der Befund hängt daran, wie scharf die Tatzeit erfasst ist — über die ganze Datei gerechnet misst ein Stundenprofil das Anzeigeverhalten, nicht die Tat. |
| **uc4** Unfälle | Für Rad- und Fußgängerunfälle sagt der Dunkelheitsanteil der Stunde vorher, wo im Tag sie liegen — **über alle übrigen Unfälle derselben Stunde hinaus**. Für Kraftradunfälle ist derselbe Effekt **sicher nicht vorhanden**. Ohne Vergleichsgruppe kippt die Antwort: Die gepoolte Frage beantwortet sich anders als jede ihrer Teilfragen. |
| **uc5** Einwohner | Die Ähnlichkeit eines Planungsraums mit seiner Umgebung ist bis zum **Prognoseraum** nachweisbar und auf **Bezirksebene sicher nicht vorhanden**: Wer Altersdaten über Bezirke mittelt, mittelt das Kleinräumige weg. Dazu der methodische Kern: Die Gegenprobe mit dem *höheren* Vorhersagegewinn ist das klarere Nein. |
| **uc6** Vornamen | Das Vorjahresprofil eines Namens sagt vorher, in welchen Standesämtern er beurkundet wird; die Gegenprobe hält (belegtes Nein). Aber: **Jede der drei Auffüllungen der zensierten Zellen macht die Gegenprobe nachweisbar** — die Lücke zu schließen erzeugt genau den Befund, den sie verdeckt. |

### Datenfeedback — was den Quellen fehlt

Jeder dieser Punkte ist gemessen, nicht vermutet, und steht im jeweiligen README mit Datum und
Antwort des Servers:

* **uc5 — ein Katalogverweis, der mit HTTP 200 eine Webseite liefert.** Berlins Katalog *und*
  GovData nennen für die Einwohnerdaten der LOR-Planungsräume dieselbe CSV-Adresse; sie antwortet
  mit `text/html` und der Startseite des Amtes. Für eine automatisierte Auswertung ist das
  schlechter als ein 404: Der Link sieht gesund aus. Die Datei selbst liegt auf dem
  Download-Server des Amtes unter einer Adresse, die der Katalog nicht nennt.
* **uc1 — ein katalogisierter Link, der automatisierte Abrufe mit HTTP 403 abweist.** Die
  `gesamtdatei-stundenwerte.xlsx` der Senatsverwaltung antwortet einem Abruf ohne Browser mit
  **HTTP 403** (gemessen mit generischer Kennung; nichts daran wird umgangen). Die Zähldaten
  werden deshalb aus der Spiegelung des bürgerwissenschaftlichen Projekts „Berlin zählt
  Mobilität“ gelesen, die zusätzlich die Sensor-Metadaten mitliefert.
* **uc4 — eine Datei, die mal abgewiesen und mal ausgeliefert wird.** Dieselbe URL der
  Unfall-CSV der Polizei Berlin, mit derselben generischen Kennung abgerufen, antwortete am
  **15.12.2026 mit HTTP 403** und am **16.12.2026 mit HTTP 200** (27 MB `text/csv`). Für eine
  reproduzierbare Auswertung ist eine schwankende Erreichbarkeit schlechter als ein dauerhaftes
  Nein. (Inhaltlich wird hier ohnehin der bundesweite Unfallatlas gebraucht: Die Berliner Datei
  führt eine Zeile je beteiligter Person eines einzelnen Jahres, ohne Lichtangabe.)
* **uc1 — ein fehlendes Ausfallkennzeichen.** Eine leere Richtungsspalte heißt einmal „diese
  Richtung existiert nicht“ und einmal „keine Messung“; welche von beiden, steht nur in den
  Metadaten. Ein Kennzeichen in der Datei selbst würde 17 % verworfener Wochen erklärbar machen.
* **uc2 — ein Anteil ohne seinen Nenner.** Der veröffentlichte Hilfsfristanteil steigt genau dann,
  wenn die Zahl der gemessenen Einsätze fällt (zwischen 2024 und 2025 um −30 %). Ohne den Nenner
  daneben ist der Anteil nicht lesbar.
* **uc3 und uc6 — Unschärfe und Zensur, die in der Datei nicht markiert sind.** Drei von vier
  Fahrraddiebstählen haben keine brauchbare Tatzeit, und 43 % aller Namensnennungen sind auf
  Bezirksebene unsichtbar. Beides ist korrekt und dokumentiert — aber es steht nicht in der Datei,
  sondern in einer PDF daneben.

## Die Seiten dazu

Zu jedem Use Case gehört eine eigene kleine Webseite, die sein Ergebnis ohne Vorwissen lesbar
macht — der eigentliche Wettbewerbsbeitrag zum Ansehen. Sie liegen in
[`web/`](web/README.md): sieben eigenständige Einstiegspunkte (eine Übersicht und sechs Use
Cases), React + TypeScript, rein statisch, ohne Diagrammbibliothek.

```bash
cd berlin/web
npm install
npm run data     # kopiert out/ unverändert nach public/data/
npm run dev      # http://localhost:5175
npm run build    # statische Dateien nach dist/
```

Die Seiten rechnen nichts nach: Sie zeigen die Tabellen, Berichte und Herkunftsnachweise eines
Laufs, Byte für Byte so, wie `out/` sie geschrieben hat.

## Aufbau

```
berlin/
  berlinlib/            gemeinsame Infrastruktur, von keinem Datensatz abhängig
    cache.py            Download einmal, mit SHA-256 und Herkunftsnachweis
    tables.py           CSV/ZIP/GZ lesen, Kodierung erkennen, Zahlen robust parsen
    timeaxis.py         Stunde der Woche (168), Stunde des Tages (24), Tag des Jahres (365)
    calendar_de.py      Feiertage (berechnet) und Schulferien (OpenHolidays)
    solar.py            Sonnenauf- und -untergang für Berlin (berechnet)
    dwd.py              Niederschlag stündlich, Temperatur und Niederschlag täglich
    geo.py              WFS-Layer des Geoportals, Repräsentativpunkt, Entfernungen
    panel.py            die Brücke zum Kern: Zählungen -> ReplicatedCounts
    leverage.py         kann der gewählte Zufallstest die Hypothese überhaupt bewegen?
    lor.py              die zwölf Bezirke und der LOR-Schlüssel als Referenzdaten
    numbers_de.py       Zahlen in deutscher Schreibweise, für alles Lesbare
    verdicts.py         die Verdicts des Kerns auf Deutsch, Ampel mit Symbol und Text
    report.py           Tabellen, Berichte, Herkunftsnachweis
    evalreport.py       dasselbe für den Evaluations-Kern
  uc<n>_<thema>/        je Use Case: sources, dataset, features, analysis, run, README
  tests/                Offline-Tests (ohne Netz) plus Tests mit Marker `network`/`slow`
  cache/                heruntergeladene Daten (nicht im Repository)
  out/                  Ergebnisse eines Laufs (nicht im Repository)
```

**Am Kern wird nichts geändert.** Was ein Use Case zusätzlich braucht, steht in seinem eigenen
Ordner oder in `berlinlib/`. Der Kern wird ausschließlich importiert.

## Ausführen

```bash
# die Testsuite dieses Ordners (ohne Netz, Sekunden)
.venv/Scripts/python.exe -m pytest berlin -q

# zusätzlich die Tests, die wirklich herunterladen
.venv/Scripts/python.exe -m pytest berlin -q -m "network or slow"

# ein Use Case, vollständig
cd berlin
../.venv/Scripts/python.exe -m uc1_radverkehr.run --years 2024
../.venv/Scripts/python.exe -m uc2_feuerwehr.run --years 2024 2025
../.venv/Scripts/python.exe -m uc3_fahrraddiebstahl.run --max-hours 2
../.venv/Scripts/python.exe -m uc4_unfaelle.run --years 2023 2024 2025
../.venv/Scripts/python.exe -m uc5_einwohner.run
../.venv/Scripts/python.exe -m uc6_vornamen.run
```

Jeder Lauf schreibt Tabellen (TSV), einen deutschen Bericht (`bericht.txt`) und
`provenance.json` mit SHA-256 jeder geladenen Datei, allen Einstellungen und den Hashes, die der
Kern selbst über Datensatz und Spezifikation bildet — ein Dritter kann denselben Lauf
nachrechnen.

## Umgang mit den Quellen

* **Heruntergeladene Daten sind Eingabe, kein Code.** Sie liegen in `cache/`, getrennt von allem
  Ausführbaren, und werden ausschließlich als Daten geparst.
* **Ein Link, der nicht hält, was der Katalog verspricht**, wird als solcher gemeldet
  (`SourceUnavailable` mit URL, Befund und Abhilfe) — und ist selbst ein Datenfeedback-Befund,
  kein stiller Abbruch. Dasselbe gilt für eine Quelle, die eine Hypothese nicht abdeckt: sie
  entfällt mit Begründung, der Lauf prüft die übrigen.
* **Jede Zeile wird verbucht.** Jeder Aufbau führt Zähler mit: gelesen, gezählt, und für jede
  verworfene Zeile einen genannten Grund. Die Summe muss stimmen (`balanced`).
* **Nichts wird aufgefüllt.** Eine fehlende Messung wird nie zu einer Null. Was nicht gemessen
  wurde, wird gezählt und verworfen.
