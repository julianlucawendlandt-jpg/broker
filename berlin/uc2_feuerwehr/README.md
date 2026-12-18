# Use Case 2 — „Wann und wo die Feuerwehr gebraucht wird“

**Beitrag:** Zwei Fragen, zwei Kerne, eine Datenquelle.

* **Teil A** fragt mit dem Recoverability-Kern, ob sich der **Einsatzbedarf** an Kalender und
  Wetter festmachen lässt — und zwar nachweisbar, auf zurückgehaltenen Bezirken, mit der
  richtigen Nullhypothese. Nicht „an Hitzetagen waren es mehr“, sondern „dieser Zusammenhang
  trägt auch in Bezirken, die das Modell nie gesehen hat“.
* **Teil B** fragt mit dem Evaluations-Kern, ob sich die **Hilfsfrist** wirklich verbessert hat
  und wo sie systematisch verfehlt wird. Die Feuerwehr veröffentlicht die Zahlen selbst; was
  fehlt, ist die Antwort auf „ist der Unterschied echt, und hätte man ihn überhaupt finden
  können?“

```
python -m uc2_feuerwehr.run --years 2024 2025 --out out/uc2_feuerwehr
```

---

## 1. Datenquelle

| | |
| --- | --- |
| Datensatz | [Open Data der Berliner Feuerwehr](https://daten.berlin.de/datensaetze/open-data-der-berliner-feuerwehr) |
| Herausgeber | Berliner Feuerwehr |
| Lizenz | Creative Commons Namensnennung 4.0 International (CC BY 4.0) |
| Bezogen über | `https://github.com/Berliner-Feuerwehr/BF-Open-Data` |
| Umfang | Teil A: `Mission_Data/mission_data_set_open_data_<Jahr>.csv`, eine Zeile je Einsatz, 2018–2026, rund 600 000 Zeilen und 80 MB je Jahr. Teil B: `Regional_Data/<Jahr>/BFw_planning_room_data_<Jahr>.csv`, 542 Planungsräume je Jahr, 2018–2026 |

Die Einsatzdatei nennt **Tag, Einsatzart und Bezirk** — keine Uhrzeit. Deshalb ist die
Positionsachse dieses Use Case der Kalendertag und nicht die Stunde.

**Zusatzquellen** (nach Ziffer 3.1 benannt):

* Höchsttemperatur und Niederschlag täglich: DWD Climate Data Center, Station Berlin-Tempelhof
  (00433) – frei nutzbar mit Quellenangabe.
* Schulferien: OpenHolidays API (`openholidaysapi.org`), amtlicher Ferienkalender der Länder.
* LOR-Planungsräume 2021 und Standorte der Feuerwehr: Geoportal Berlin (WFS `gdi.berlin.de`),
  `dl-de/by-2-0`.
* Gesetzliche Feiertage und Jahreswechsel: **berechnet**, keine externe Quelle.

**Eigener Hinweis der Feuerwehr**, der im Bericht mitläuft: zum Jahreswechsel 2024/25 liefen
Notrufe zeitweise über das Rückfallsystem, die **Notrufzahlen** dieser Nacht sind unvollständig.
Gezählt werden hier **Einsätze**, die laut Quelle vollständig verarbeitet wurden.

---

## 2. Teil A — Abbildung auf den Recoverability-Kern

| Framework | Hier | Begründung |
| --- | --- | --- |
| Unit | Bezirk × Jahr × Einsatzart | ein Kalendermerkmal existiert nur, wenn die Unit ein Jahr benennt |
| Position (L = 365) | Kalendertag, 1. Januar … 31. Dezember, **ohne 29. Februar** | jede Position meint in jedem Jahr dasselbe Datum |
| Gruppe | der Bezirk | zurückgehaltene Evidenz = zurückgehaltene Bezirke |
| Zählung `y` | Einsätze dieses Bezirks an diesem Tag | eine Zeile der Einsatzdatei |
| Replikat | siehe § 3 | hängt vom Design ab |
| Baseline-Kovariaten | `wochentag` (7 Stufen), `monat_des_jahres` (12 Stufen) | additiver Wochenrhythmus + Jahreszeit |
| Hypothesen | `hitzetag`, `hoechsttemperatur`, `niederschlag_mm`, `jahreswechsel`, `feiertag`, `ferientag` | Eigenschaften eines **Tages eines Bezirksjahres** |
| Schichten | `monat` | ein Hitzetag wird nur gegen andere Tage desselben Monats getauscht |

Der Kern konditioniert auf die Gesamtzahl je Unit und fragt, **wo innerhalb** der Unit die
Einsätze fallen. Für die Feuerwehr ist das die richtige Frage: Wie viele Einsätze ein Bezirk
im Jahr hat, hängt an Einwohnerzahl, Altersstruktur und Kliniken — das rechnet sich heraus.
Getestet wird nur die **Form des Jahresverlaufs**, weshalb Mitte und Treptow-Köpenick überhaupt
gemeinsam auswertbar sind.

**Einsatzarten.** Die Quelle kennt sechs Bezeichnungen; `uc2_feuerwehr.sources.KINDS` fasst sie
zu fünf Schlüsseln zusammen (`Rettungsdienst` und `Rettungsdienst mit Technischer
Hilfeleistung` sind derselbe Bedarf: es fährt ein Rettungswagen). Voreingestellt sind
`rettungsdienst`, `brand` und `hilfeleistung`; `notverlegung` (Verlegung zwischen Kliniken)
bleibt draußen, weil sie dem Kliniksystem folgt und nicht der Stadt.

---

## 3. Zwei Designs — und warum es zwei sein müssen

Ein Merkmal gehört im Kern zur **Unit** und ist in jedem Replikat dasselbe. Ein Kalender- oder
Wettermerkmal kann es also nur geben, wenn die Unit ein Jahr benennt. Daraus folgen zwei
Designs — dieselbe Konstruktion wie in Use Case 1.

### `SEASON` — das Design, in dem geprüft wird

Unit = Bezirk × Jahr × Einsatzart, ein unabhängiges Replikat (`gesamt`), Gruppe = Bezirk,
`evidence = GROUPS`. Die Folds halten ganze Bezirke zurück: das Modell wird auf neun Bezirken
gefittet und auf dreien bewertet. Zwei Kernaufgaben, die eine zweite Messung derselben Unit
brauchen — Tiefenprognose (T6) und Design (T11) —, melden hier korrekt `NOT_APPLICABLE`, die
Auflösungsanalyse (T8) `NO_CROSS_PAIR`.

### `YEARS` — das Design, das die Konstanten misst

Unit = Bezirk × Einsatzart, **ein Replikat je Jahr**, `evidence = REPLICATES`. Hier sind die
Jahre echte Wiederholungen derselben 365 Positionen; daraus kommen die Streuung β zwischen
Wiederholungen und die Auflösung der Tagesachse.

**Was dieses Design nicht kann:** Der **Wochentag** einer Position hängt vom Jahr ab (der
15. März ist nicht in jedem Jahr ein Freitag). Eine Unit, die mehrere Jahre bündelt, kann
deshalb keine Wochentags-Kovariate tragen. Der **Monat** kann sie (ohne 29. Februar meint eine
Position in jedem Jahr dasselbe Datum), und die Jahreszeit ist der Teil der Form, auf den es
für die Streuung ankommt. `features.reference_baseline` baut genau diese eine Kovariate; der
Lauf übergibt sie als `baseline` an die Analyse, statt stillschweigend ein falsches Jahr
anzunehmen.

---

## 4. Der Zufallstest je Hypothese — die Umkehrung von Use Case 1

In Use Case 1 war das Problem, dass Dunkelheit **innerhalb** einer Woche zu jeder Uhrzeit
gleich ist: der geschichtete `POSITIONS`-Test hatte nichts zu vertauschen, und die Hypothese
musste gegen `UNITS` geprüft werden. Hier ist es genau umgekehrt:

* Das Wetter kommt aus **einer** Station. Innerhalb eines Jahres tragen damit alle zwölf
  Bezirke **dasselbe** Merkmalsarray — der `UNITS`-Test, der ganze Arrays zwischen Units
  tauscht, ist leer.
* Innerhalb eines Monats dagegen unterscheiden sich die Tage erheblich. Der geschichtete
  `POSITIONS`-Test hat also reichlich zu vertauschen, und er lässt die Jahreszeit stehen: Was
  übrig bleibt, ist genau „dieser Julitag hatte 31 Grad und jener 22“.

Deshalb weist `features.NULL_FOR` **jede** Hypothese dieses Use Case dem geschichteten
`POSITIONS`-Test zu. Dass das stimmt, prüft `berlinlib.leverage` vor jeder Rechnung und schreibt
es nach `beweglichkeit.tsv` — für `jahreswechsel` steht dort eine exakte `0` zwischen den
Einheiten, und das ist kein Rundungsartefakt, sondern der Beweis, dass der andere Test leer
gewesen wäre.

`berlinlib.leverage` ist dieselbe Vorprüfung wie in Use Case 1; sie liegt in der gemeinsamen
Bibliothek, weil sie von keiner Datenquelle etwas weiß.

---

## 5. Teil B — Abbildung auf den Evaluations-Kern

| `evalcore` | Hier |
| --- | --- |
| Fall (`case`) | einer der 542 LOR-Planungsräume |
| Version | ein Jahr der veröffentlichten Hilfsfristzahlen |
| Durchgang (`run`) | der Jahresdurchgang über alle Räume |
| Datensatz (`record`) | ein kritischer Rettungsdiensteinsatz, für den die Hilfsfrist berechnet wurde |
| Erfolg | dieser Einsatz hat das Zeitziel erreicht |
| Schicht (`slice`) | `aussenstadt`, `weite_anfahrt`, `grosse_flaeche` — Eigenschaften des Raums, nicht des Jahres |

Die Feuerwehr veröffentlicht je Raum und Jahr `..._timegoal_computed` (Nenner) und
`..._timegoal_reached` (Zähler). Das sind **genau die hinreichenden Statistiken** für ein
Bernoulli-Ergebnis je Einsatz, deshalb rechnet `zeitziel.build` sie in Datensätze zurück: nur
mit den echten Nennern ist entscheidbar, wie belastbar ein Unterschied zwischen zwei Jahren ist.
(Etwa 300 000 bis 400 000 Datensätze je Jahr; der Kern aggregiert sie intern wieder je Fall, die
Rechenzeit hängt an den 542 Fällen, nicht an den Datensätzen.)

**Zwei Zahlen, die man richtig lesen muss.** `flaky_share` ist hier keine Flakiness eines
Tests, sondern der Anteil der Räume, die das Ziel *manchmal* erreichen und manchmal nicht — bei
hunderten Einsätzen im Jahr praktisch alle. Die aussagekräftige Zahl daneben ist `icc`: der
Anteil der Streuung in „Ziel erreicht“, der zum **Raum** gehört und nicht zum einzelnen Einsatz.

**Die Schichten** kommen aus der Geometrie, nicht aus der Einsatzdatei: `aussenstadt` aus
`stadtraum_name` der LOR 2021 (186 Räume Innere, 356 Äußere Stadt), `weite_anfahrt` aus der
Luftlinie zum nächsten der 102 Feuerwehrstandorte (Median 1 070 m), `grosse_flaeche` aus
`finhalt`. Ist eine Quelle nicht erreichbar, entfällt die Schicht mit Begründung, statt den
Lauf abzubrechen.

---

## 6. Was bewusst weggelassen oder offengelegt wird

* **Der 29. Februar ist kein Tag der Achse.** Er wird gezählt und dann verworfen, damit jede
  Position in jedem Jahr dasselbe Datum meint. Die Zahl steht im Bericht (2024: 1 389 Einsätze).
* **Jede gelesene Zeile wird verbucht.** `MissionYear.balanced` prüft, dass gezählte Einsätze
  plus jeder genannte Grund (andere Einsatzart, unbekannte Einsatzart, unbekannter Bezirk,
  anderes Jahr, 29. Februar, ohne Datum) die Zeilenzahl ergeben. 2025 tragen drei Zeilen eine
  Einsatzart, die die Quelle sonst nicht verwendet; sie erscheinen als
  `unbekannte_einsatzart`, nicht als stilles Minus.
* **Ein Tag ohne Einsatz ist eine Null, keine Lücke** — anders als eine Stunde ohne Sensorwert
  in Use Case 1. Die Einsatzdaten decken jeden Tag ab.
* **Das Wetter einer Station steht für die ganze Stadt.** Für Hitzetage ist das vertretbar
  (eine Hitzewelle ist großräumig), für Starkregen deutlich weniger. Deshalb ist
  `niederschlag_mm` als Hypothese verfügbar, wird aber nicht als Hauptbefund verkauft.
* **Der Bezirk ist nicht der Einsatzort.** Die Einsatzdatei nennt den Bezirk, Teil B arbeitet
  auf Planungsräumen. Beide Ebenen werden nicht vermischt: Teil A zählt Bezirke, Teil B wertet
  Räume aus.
* **Ein Anteilsvergleich ist kein Qualitätsvergleich.** Ändert sich die Zahl der gemessenen
  Einsätze zwischen zwei Jahren um mehr als 10 %, schreibt der Lauf das neben den Vergleich.
  Zwischen 2024 und 2025 sind es **−30 %** — der Anteil steigt genau dann, wenn der Nenner
  fällt. Das ist der zentrale Datenfeedback-Punkt dieses Use Case.

---

## 7. Ergebnis eines vollständigen Laufs

Gemessen mit

```
python -m uc2_feuerwehr.run --years 2024 2025 --reference-years 2024 2025
```

Laufzeit 535 s (9 Minuten), Voreinstellungen unverändert: Teil A über alle zwölf Bezirke und
drei Einsatzarten (72 Einheiten, 1 062 621 Einsätze), Teil B über alle neun veröffentlichten
Jahre (542 Planungsräume, 3 012 766 Einsätze mit gemessener Hilfsfrist).

### Teil A — der Einsatzbedarf

| Hypothese | Verdict | Vorhersagegewinn (nats/Zählung) | p | p (Holm) |
| --- | --- | --- | --- | --- |
| `hoechsttemperatur` | `RECOVERABLE` | 4,52 · 10⁻⁴ | 0,005 | 0,030 |
| `jahreswechsel` | `RECOVERABLE` | 2,90 · 10⁻⁴ | 0,005 | 0,030 |
| `hitzetag` | `RECOVERABLE` | 1,39 · 10⁻⁴ | 0,005 | 0,030 |
| `ferientag` | `RECOVERABLE` | 2,98 · 10⁻⁵ | 0,005 | 0,030 |
| `feiertag` | **`ABSENT_AT_ADEQUATE_POWER`** | −1,10 · 10⁻⁶ | 0,520 | 0,870 |
| `niederschlag_mm` | **`ABSENT_AT_ADEQUATE_POWER`** | −3,58 · 10⁻⁷ | 0,435 | 0,870 |

Die Trennschärfe beträgt in allen sechs Fällen 1,00, die beiden Nein-Befunde sind also keine
Datenlücke: **ein gesetzlicher Feiertag verschiebt den Einsatzbedarf nicht**, der Jahreswechsel
und die Schulferien dagegen schon. Die Temperatur erklärt dabei mehr als ihr Schwellenwert —
`hoechsttemperatur` (stetig) gewinnt das Dreifache von `hitzetag` (ab 30 °C), was dafür spricht,
die Hitze nicht als Schwelle zu modellieren.

**Streuung und Auflösung.** β = 935 (95 %: 448 … 2 807, 36 Paare), `multinomial_kompatibel =
FALSE`: zwei Jahre desselben Bezirks streuen nachweislich stärker als reiner Zählzufall. Die
Auflösungsanalyse ist der deutlichste Befund dieses Teils: die Übereinstimmung zweier Jahre über
die Lage der Einsätze liegt bei **0,21 auf Tagesebene** und steigt bis 14-Tage-Blöcken nur auf
0,32 — **keine** Binbreite erreicht die Schwelle 0,5. Der einzelne Kalendertag wiederholt sich
also nicht: Für eine Personalplanung taugt die Jahreszeit, nicht das Datum.

### Teil B — die Hilfsfrist

| Jahr | gemessene Einsätze | Anteil erreicht (veröffentlicht) | Anteil erreicht (Fallmittel) |
| --- | --- | --- | --- |
| 2018 | 335 051 | 56,8 % | 54,6 % |
| 2019 | 345 429 | 58,6 % | 56,4 % |
| 2020 | 309 176 | 55,3 % | 53,3 % |
| 2021 | 330 491 | 51,8 % | 49,6 % |
| 2022 | 375 761 | 45,7 % | 43,8 % |
| 2023 | 386 706 | 47,8 % | 46,3 % |
| 2024 | 414 638 | 47,3 % | 45,4 % |
| 2025 | 290 464 | 60,1 % | 58,2 % |
| 2026 | 225 050 | 67,3 % | 65,2 % |

(Das Fallmittel gewichtet jeden Planungsraum gleich, der veröffentlichte Anteil jeden Einsatz;
der Unterschied von rund zwei Punkten ist genau die Ungleichverteilung zwischen den Räumen.)

**Alle acht Jahresvergleiche sind `RECOVERABLE`** — die Änderungen sind real und nicht Rauschen.
Der Sprung 2024 → 2025 beträgt **+12,8 Punkte**. Und genau daneben steht die Warnung, die dieser
Use Case liefert: die Zahl der gemessenen Einsätze fällt im selben Schritt um **−30 %** und
danach um weitere **−23 %**. Der Anteil steigt, seit der Nenner fällt. Ob das eine schnellere
Feuerwehr ist oder eine andere Zählweise, ist aus diesen Daten **nicht** entscheidbar — und das
ist die Aussage, die ein Dashboard mit zwei Prozentzahlen nicht macht.

**Wo die Hilfsfrist verfehlt wird, ist dagegen über alle neun Jahre stabil:**

| Schicht | 2018 innen/außen | 2024 innen/außen | 2026 innen/außen | Verdict (alle Jahre) |
| --- | --- | --- | --- | --- |
| `aussenstadt` | 49,7 % / 63,9 % | 40,0 % / 55,7 % | 59,9 % / 75,4 % | `RECOVERABLE`, p = 0,001 |
| `weite_anfahrt` | 48,0 % / 61,2 % | 38,6 % / 52,3 % | 58,8 % / 71,6 % | `RECOVERABLE`, p = 0,001 |
| `grosse_flaeche` | 49,4 % / 59,7 % | 40,1 % / 50,7 % | 59,5 % / 70,9 % | `RECOVERABLE`, p = 0,001 |

In jedem einzelnen Jahr wird das Zeitziel in der Äußeren Stadt um 13 bis 16 Prozentpunkte
seltener erreicht, mit Holm-korrigiertem p = 0,003 und einer Trennschärfe von 0,72 bis 0,96. Die
`icc` liegt über alle Jahre zwischen 0,064 und 0,091: Rund sieben bis neun Prozent der Streuung
in „Ziel erreicht“ gehören dem Raum, der Rest dem einzelnen Einsatz. Beides zusammen ist die
Antwort auf die eigentliche Frage — **wo** man wohnt, verschiebt die Chance systematisch, aber
der einzelne Einsatz bleibt überwiegend Einzelfall.

---

## 8. Laufzeit und Ausgabedateien

Teil A: eine Unit hat 365 Positionen, ein Lauf über zwölf Bezirke und zwei Jahre (72 Einheiten)
braucht mit `--quick` etwa eine halbe Minute je Hypothese. Teil B: die Rechenzeit hängt an den
542 Fällen und an `n_perm`; der Vergleich aller neun Jahre sind 27 Schichtbefunde und 32
Vergleiche.

| Datei | Inhalt |
| --- | --- |
| `verdicts.tsv` | Teil A, je Hypothese: Verdict, Ampel, Vorhersagegewinn, p, Holm-p, Trennschärfe |
| `tasks.tsv` | Teil A, je Pass und Kernaufgabe: gelaufen, übersprungen (mit Grund) oder gescheitert |
| `beweglichkeit.tsv` | kann der gewählte Zufallstest die Hypothese bewegen? |
| `einsatzzahlen.tsv` | je Einheit: Bezirk, Jahr, Einsatzart, gezählte Einsätze |
| `streuung.tsv` | β mit Konfidenzintervall, aus dem Jahresvergleich |
| `aufloesung.tsv` | Übereinstimmung zweier Jahre je Binbreite und Tiefenanteil |
| `zeitziel_basis.tsv` | je Jahr: gemessene Einsätze, erreichte, Anteil — die Grundgesamtheit |
| `zeitziel_versionen.tsv` | je Jahr: Anteil mit Intervall, gemischte Fälle, ICC |
| `zeitziel_schichten.tsv` | je Jahr und Schicht: Anteil innen/außen mit Intervallen |
| `zeitziel_befunde.tsv` | je Jahr und Schicht: Verdict, Ampel, Hinweise, p, Trennschärfe |
| `zeitziel_vergleiche.tsv` | je Jahrespaar und Bereich: Verdict, Differenz, Intervall, p |
| `provenance.json` | jede geladene Datei mit SHA-256, alle Einstellungen, Kern-Hashes |
| `bericht.txt` | dieselben Befunde in deutschen Sätzen, Ampel mit Symbol **und** Text |
