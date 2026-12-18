# Use Case 3 — „Wann werden Fahrräder gestohlen?“

**Beitrag:** Die ehrliche Antwort auf eine Frage, die so gar nicht beantwortbar ist. Die Polizei
erfasst keinen Tatzeit**punkt**, sondern einen Tatzeit**raum** — im Median neun Stunden breit.
Jede Aussage über „die Stunde“ beruht also auf einem Teil der Daten, und die eigentliche Frage
lautet: **Hält der Befund, wenn man nur die scharf erfassten Fälle zählt?** Dieser Use Case
beantwortet das mit demselben Kern wie die anderen — und kommt dabei zu einem Ergebnis, das
einem Dashboard entgeht.

```
python -m uc3_fahrraddiebstahl.run --max-hours 2 --out out/uc3_fahrraddiebstahl
```

---

## 1. Datenquelle

| | |
| --- | --- |
| Datensatz | [Fahrraddiebstahl in Berlin](https://daten.berlin.de/datensaetze/fahrraddiebstahl-in-berlin) |
| Herausgeber | Polizei Berlin, Landeskriminalamt St 14 |
| Lizenz | Creative Commons Namensnennung (CC BY) |
| Bezogen über | `https://www.polizei-berlin.eu/Fahrraddiebstahl/Fahrraddiebstahl.csv` |
| Umfang | eine Zeile je angezeigtem Fahrraddiebstahl, laufendes Jahr plus Vorjahr, Ort als LOR-Schlüssel, Zeit als Tatzeitraum |

Die Datei ist ein **rollierendes Fenster**: „die Daten des laufenden Jahres bis zum Vortag der
Aktualisierung sowie die Daten des gesamten Vorjahres, sofern sich die Tatzeit (bei
Tatzeiträumen) auf maximal drei Tage eingrenzen lässt“ (Katalogbeschreibung). Gemessen an der
Datei hält **kein** Datensatz beider Jahre einen Zeitraum über 72 Stunden — beide Jahre stehen
also unter derselben Grenze, und genau das macht den Jahresvergleich überhaupt zulässig. Ein
`network`-Test prüft das, statt es anzunehmen.

**Zusatzquellen:** keine. Sonnenauf- und -untergang und damit die Dunkelheit werden gerechnet
(NOAA-Algorithmus in `berlinlib.solar`); die Nacht ist eine Definition. Dieser Use Case lädt
genau eine Datei.

---

## 2. Abbildung auf das Framework

| Framework | Hier | Begründung |
| --- | --- | --- |
| Unit | Bezirk × Kalendermonat | Dunkelheit ist eine Eigenschaft eines Monats |
| Position (L = 24) | Stunde des Tages, 0 … 23 | das Feinste, was die Quelle hergibt |
| Gruppe | der Bezirk | zurückgehaltene Evidenz = zurückgehaltene Bezirke |
| Zählung `y` | ein angezeigter Diebstahl, platziert auf die **Mitte** seines Tatzeitraums | bei ≤ 2 h Breite höchstens eine Stunde daneben |
| Replikat | siehe § 3 | hängt vom Design ab |
| Baseline-Kovariate | `tagesabschnitt` (4 Stufen à 6 Stunden) | siehe unten |
| Hypothesen | `dunkel_anteil`, `dunkelheit`, `daemmerung`, `nacht` | Eigenschaften einer **Stunde eines Bezirksmonats** |
| Schichten | keine | die Achse hat 24 Positionen und keine innere Struktur, die zu erhalten wäre |

### Warum es keine Stunden-Kovariate gibt

Die Positionsachse **ist** die Uhrzeit. Eine kategoriale Kovariate über alle 24 Stunden würde die
Achse exakt ausfitten — das Modell wäre gesättigt und keine Hypothese könnte noch etwas erklären.
Die Baseline ist deshalb die **grobe** Einteilung in vier Sechs-Stunden-Blöcke. Sie nimmt das
Offensichtliche auf („abends mehr als um vier Uhr früh“), und eine Hypothese muss *das* schlagen.

### Warum Dunkelheit zwischen Einheiten und Nacht innerhalb geprüft wird

Das ist die Umkehrung von Use Case 1 — und der Grund, warum die Vorprüfung
`berlinlib.leverage` in diesem Projekt existiert:

* `nacht` ist in **jeder** Einheit dasselbe Array (22:00 ist im Januar wie im Juli Nacht). Der
  `UNITS`-Zufallstest, der ganze Arrays zwischen Einheiten tauscht, hat nichts zu tauschen —
  gemessene Beweglichkeit **0 %**. Der unstratifizierte `POSITIONS`-Test, der die Stunden
  innerhalb eines Monats tauscht, hat alles zu tauschen (100 %).
* `dunkel_anteil` wandert über das Jahr: im Dezember ist 17:00 dunkel, im Juni nicht. Unter dem
  `UNITS`-Test sagt **jedes** vertauschte Array weiterhin „mitten in der Nacht ist es dunkel“;
  zerstört wird nur die Ausrichtung auf *diesen* Monat. Das ist der schärfere und der ehrliche
  Test, und deshalb steht `dunkel_anteil` in `NULL_FOR` auf `UNITS`.

Dafür wurde `berlinlib.leverage` um die Beweglichkeit **innerhalb** einer Einheit erweitert:
ein unstratifizierter `POSITIONS`-Test hängt nicht an Schichten, sondern daran, ob das Merkmal
über die Positionen einer Einheit überhaupt variiert. `beweglichkeit.tsv` weist alle drei Zahlen
aus und markiert, welche davon für den gewählten Test maßgeblich ist.

---

## 3. Zwei Designs

### `MONTHS` — das Design, in dem geprüft wird

Unit = Bezirk × Kalendermonat, ein unabhängiges Replikat, Gruppe = Bezirk, `evidence = GROUPS`.
Tiefenprognose (T6) und Design (T11) sind damit `NOT_APPLICABLE`, die Auflösungsanalyse (T8)
`NO_CROSS_PAIR`.

### `YEARS` — das Design, das die Konstanten misst

Unit = Bezirk × Monatsnummer, ein Replikat je Jahr. Die beiden veröffentlichten Jahre sind dann
zwei Messungen desselben Monatsprofils: daraus kommen die Streuung β und die Auflösung der
Stundenachse. Die Baseline (`tagesabschnitt`) hängt nur an der Position und gilt deshalb in
beiden Designs unverändert — anders als in Use Case 2, wo der Wochentag vom Jahr abhängt.

---

## 4. Die Schärfekurve — der eigentliche Beitrag

`--max-hours` entscheidet, wie breit ein Tatzeitraum höchstens sein darf, damit die Tat
mitgezählt wird. Der Lauf wiederholt **dieselbe Analyse** für mehrere Werte (0, 1, 2, 6, 12, 24,
72 Stunden) und schreibt `schaerfekurve.tsv`:

> Ein Befund, der von der schärfsten bis zur unschärfsten Stufe hält, ist eine Aussage über die
> Stadt. Einer, der erst mit den unscharfen Akten auftaucht, ist eine Aussage über die Akten.

Gemessen an der Datei (2025/2026, Tatzeitraum ≤ 2 h): **25,9 %** der Diebstähle legen die Stunde
auf zwei Stunden genau fest, bei ≤ 6 h sind es 42,3 %, bei ≤ 24 h 84,4 %.

**Nichts wird verteilt.** Eine Tat mit breitem Zeitraum wird nicht über ihre Stunden verschmiert
und bekommt keine imputierte Stunde. Verschmieren würde genau das Nachtprofil erzeugen, das die
Analyse prüfen soll.

---

## 5. Was bewusst weggelassen oder offengelegt wird

* **Die letzten Tage fehlen mit Absicht.** Die Datei ist tagesaktuell; eine heute angezeigte Tat
  kann vor einer Woche passiert sein. `--cutoff-days` (Voreinstellung 14) lässt die jüngsten Tage
  weg und zählt sie als `zu_frisch`, statt einen künstlichen Einbruch am Rand zu zeigen.
* **Angezeigte Taten, nicht Taten.** Gezählt wird, was zur Anzeige kam. Ob die Anzeigequote über
  den Tag oder über die Bezirke schwankt, ist aus dieser Quelle nicht entscheidbar — es steht im
  Bericht, nicht im Kleingedruckten.
* **Keller- und Bodeneinbrüche bleiben draußen** (`--offences` wäre nötig, um sie zu zählen): Ein
  Diebstahl hinter einer Wohnungstür sagt nichts über die Stunde, in der ein Rad auf der Straße
  stand. Versuche bleiben ebenfalls draußen, weil nichts entwendet wurde. Beide Zahlen werden
  ausgewiesen.
* **Der Ort ist der Planungsraum, ausgewertet wird der Bezirk.** Die Quelle gibt nur den
  LOR-Schlüssel; auf Planungsraumebene wären die Monatsprofile zu dünn für eine Form. Der
  Schlüssel wird über `berlinlib.lor` auf den Bezirk verkürzt, nicht geografisch verortet.
* **Jede gelesene Zeile wird verbucht**, sowohl beim Lesen (`Reading.balanced`) als auch beim
  Aufbau des Panels (`BuildReport.balanced`): gezählt, zu unscharf, zu frisch, anderes Jahr,
  anderer Bezirk — die Summe muss die Zeilenzahl ergeben.

---

## 6. Laufzeit und Ausgabedateien

Eine Analyse über rund 170 Einheiten à 24 Positionen braucht mit `--quick` etwa eine halbe
Minute; die Schärfekurve wiederholt sie siebenmal. `--skip-sharpness` lässt sie weg.

| Datei | Inhalt |
| --- | --- |
| `verdicts.tsv` | je Hypothese: Verdict, Ampel, Vorhersagegewinn, p, Holm-p, Trennschärfe |
| `tasks.tsv` | je Pass und Kernaufgabe: gelaufen, übersprungen (mit Grund) oder gescheitert |
| `beweglichkeit.tsv` | alle drei Beweglichkeiten und die für den Test maßgebliche |
| `stundenprofil.tsv` | die 24 Stunden mit Fallzahl, Anteil und Tagesabschnitt |
| `streuung.tsv` | β mit Konfidenzintervall, aus dem Jahresvergleich |
| `aufloesung.tsv` | Übereinstimmung zweier Jahre je Binbreite und Tiefenanteil |
| `schaerfekurve.tsv` | je Tatzeitraum-Grenze: Fallzahl, Einheiten und Verdict je Hypothese |
| `provenance.json` | die geladene Datei mit SHA-256, alle Einstellungen, Kern-Hashes |
| `bericht.txt` | dieselben Befunde in deutschen Sätzen, Ampel mit Symbol **und** Text |

---

## 7. Ergebnis eines vollständigen Laufs (Daten bis 14.12.2026)

Ein Lauf ohne `--quick` über die ganze Datei (308 s, Stand `Fahrraddiebstahl.csv` vom
14.12.2026, 33 667 Zeilen → 31 837 Diebstähle mit auswertbarem Tatzeitraum).

**Nur jeder vierte Diebstahl hat eine brauchbare Tatzeit.** Bei einer Obergrenze von 2 h
Tatzeitraum bleiben 8 249 Taten (25,9 %) in 167 Einheiten aus 10 Bezirken übrig; 23 496
sind zu unscharf.

| Hypothese | Verdict | Vorhersagegewinn | p | Holm-p | Trennschärfe |
| --- | --- | ---: | ---: | ---: | ---: |
| `nacht` (22–04 Uhr) | **RECOVERABLE** | 1,65e-2 | 0,005 | 0,005 | 0,65 |
| `dunkel_anteil` | ABSENT_AT_ADEQUATE_POWER | 3,99e-3 | 1,00 | 1,00 | 1,00 |
| `dunkelheit` | ABSENT_AT_ADEQUATE_POWER | 1,93e-3 | 1,00 | 1,00 | 0,90 |
| `daemmerung` | ABSENT_AT_ADEQUATE_POWER | −3,11e-4 | 0,83 | 1,00 | 1,00 |

Die Kernaussage ist der Kontrast: **Die Uhrzeit sagt etwas, die Helligkeit nichts.** Die
feste Nachtspanne 22–04 Uhr ist nachweisbar, die astronomisch berechnete Dunkelheit
desselben Tages ist es bei voller Trennschärfe nicht — und `daemmerung` trägt sogar ein
negatives Vorzeichen, der Zusammenhang geht also in die andere Richtung als vermutet.
Fahrräder werden nicht gestohlen, *weil* es dunkel ist, sondern zu den Zeiten, zu denen
niemand mehr am Abstellort ist. Für `dunkelheit` und `daemmerung` steht zusätzlich
`TRANSFER_IMPRECISE`, für `daemmerung` auch `TRANSFER_INCONSISTENT`: der Effekt ist über
die Faltungen hinweg nicht einmal stabil geschätzt.

Stundenprofil: Spitze um **18 Uhr (638 Taten, 9,1 %)**, Tiefpunkt um **5 Uhr (35 Taten,
0,5 %)** — ein Faktor 18 zwischen bester und schlechtester Stunde.

Streuung zwischen den beiden Jahren: **β = 526** (KI 216 bis ∞, 68 Paare),
**multinomial kompatibel: TRUE**. Das heißt: die Stundenprofile zweier Jahre unterscheiden
sich nicht mehr, als reines Zählrauschen erklärt. Es gibt keine nachweisbare
Übersteuerung — mit zwei Jahren ist die obere Grenze aber offen.

Auflösung: die Übereinstimmung zweier Jahre steigt von 0,20 (Binbreite 1 h) über 0,30
(2 h) und 0,38 (3 h) auf 0,46 (4 h) und bricht bei 6 h wieder ein (0,19). **Keine
Binbreite erreicht die Schwelle 0,5**, es wird also keine wirksame Breite ausgewiesen: aus
zwei Jahren lässt sich noch nicht einmal ein Vier-Stunden-Block reproduzierbar
wiedererkennen.

### Die Schärfekurve

| max. Tatzeitraum | gezählt | Anteil scharf | Einheiten | Bezirke | `nacht` | Gewinn `nacht` |
| ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 0 h | 3 501 | 11,0 % | 56 | 6 | UNDERPOWERED | −2,4e-3 |
| 1 h | 5 928 | 18,6 % | 118 | 9 | RECOVERABLE | 7,7e-3 |
| 2 h | 8 249 | 25,9 % | 167 | 10 | RECOVERABLE | 1,65e-2 |
| 6 h | 13 471 | 42,3 % | 223 | 12 | RECOVERABLE | **2,41e-2** |
| 12 h | 20 019 | 62,9 % | 256 | 12 | RECOVERABLE | 4,6e-3 |
| 24 h | 26 855 | 84,4 % | 264 | 12 | ABSENT_AT_ADEQUATE_POWER | −1,1e-5 |
| 72 h | 31 462 | 98,8 % | 268 | 12 | RECOVERABLE | 2,3e-4 |

Das ist der Befund, den diese Analyse der Polizei Berlin zurückgibt. Die Kurve hat ein
**Maximum bei 6 h** und fällt danach um zwei Größenordnungen ab. Wer die Grenze weglässt
und alle 31 462 Taten in ein Stundenprofil wirft, bekommt zwar das beste Verdict
(RECOVERABLE bei Trennschärfe 0,90), aber einen Vorhersagegewinn von 2,3e-4 — hundertmal
weniger als bei 6 h. Bei 24 h verschwindet der Effekt vollständig. Der Grund ist die
Mittelpunktsregel: liegt zwischen „zuletzt gesehen“ und „Diebstahl bemerkt“ ein ganzer
Tag, dann ist die eingetragene Stunde keine Tatzeit mehr, sondern der halbe Abstand
zwischen zwei Terminen, die der Anzeigende frei gewählt hat. **Ein Stundenprofil aus dem
vollen Datensatz misst das Anzeigeverhalten, nicht die Tat.**

Gleichzeitig zeigt die linke Seite der Kurve die Gegenrichtung: bei 0 h (nur exakt
bekannte Tatzeiten) bleiben 11 % der Taten und 56 Einheiten übrig, und alle vier
Hypothesen sind UNDERPOWERED — zu wenig, um irgendetwas zu entscheiden. Das Fenster, in
dem diese Daten eine Aussage tragen, liegt bei **1 h bis 6 h Tatzeitraum**; der Lauf
verwendet standardmäßig 2 h.

### Was daraus folgt

Zwei Spalten würden den Datensatz deutlich wertvoller machen, und beide sind bereits
erhoben: ein Kennzeichen, ob die Tatzeit *bekannt* oder nur *eingegrenzt* ist, und die
Länge des Tatzeitraums als eigenes Feld, damit Auswertende nicht erst aus zwei Zeitstempeln
rekonstruieren müssen, wie scharf eine Zeile ist. Die hier gemessene Kurve ist das Argument
dafür: ohne diese Information liefert dieselbe Datei je nach Filter einen Effekt, keinen
Effekt oder einen hundertfach zu kleinen Effekt — bei identischem Verdict.
