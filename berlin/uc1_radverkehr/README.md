# Use Case 1 — „Wie lange muss Berlin zählen?“

**Beitrag:** Nicht *was* die Radzähldaten zeigen, sondern **wie viel Zählen nötig ist, um etwas
zu zeigen**. Wer wissen will, ob eine neue Radspur das Stundenprofil verändert hat, muss vorher
entscheiden, wie viele Zählgeräte wie lange laufen. Dieser Use Case beantwortet das mit den
Planungsmodulen des Frameworks – auf Berlins eigenen Dauerzählstellen.

```
python -m uc1_radverkehr.run --years 2024 --out out/uc1_radverkehr
```

---

## 1. Datenquelle

| | |
| --- | --- |
| Datensatz | [Radzähldaten in Berlin](https://daten.berlin.de/datensaetze/radzahldaten-in-berlin) (Dauerzählstellen, Stundenwerte) |
| Herausgeber | Senatsverwaltung für Umwelt, Mobilität, Verbraucher- und Klimaschutz Berlin |
| Lizenz | Datenlizenz Deutschland – Namensnennung – Version 2.0 (`dl-de/by-2-0`) |
| Bezogen über | `https://berlin-zaehlt.de/csv/segments/` (Projekt „Berlin zählt Mobilität“, ADFC Berlin / Telraam / DLR) |
| Umfang | 24 Zählstellen, Stundenwerte ab 2015, beide Fahrtrichtungen getrennt |

**Warum nicht die XLSX?** Der katalogisierte Link auf `gesamtdatei-stundenwerte.xlsx` beantwortet
einen Abruf ohne Browser mit **HTTP 403**. Dieselben Daten stellt das bürgerwissenschaftliche
Projekt „Berlin zählt Mobilität“ im Langformat bereit – ausdrücklich als „historische Daten der
Eco-Counter-Zähler der Senatsverwaltung … wie sie unter `gesamtdatei-stundenwerte.xlsx` zu
finden sind“ (`berlin-zaehlt.de/csv/READ_ME`), unter derselben Lizenz. Diese Spiegelung liefert
zusätzlich die **Sensor-Metadaten** (Name, Bezirk, Koordinaten und vor allem: welche
Fahrtrichtungen eine Zählstelle überhaupt zählt), die die XLSX nicht enthält. Beide Quellen
werden in jedem Ergebnis genannt.

**Zusatzquellen** (nach Ziffer 3.1 benannt):

* Niederschlag stündlich: DWD Climate Data Center, Station Berlin-Tempelhof (00433) – frei
  nutzbar mit Quellenangabe.
* Schulferien: OpenHolidays API (`openholidaysapi.org`), amtlicher Ferienkalender der Länder.
* Dunkelheit und gesetzliche Feiertage: **berechnet**, keine externe Quelle.

---

## 2. Abbildung auf das Framework

| Framework | Hier | Begründung |
| --- | --- | --- |
| Unit | Zählstelle × Kalenderwoche | eine Woche ist eine Auslesung einer Zählstelle |
| Position (L = 168) | Stunde der Woche, Montag 00:00 … Sonntag 23:00 | Tagesgang **und** Wochentag bleiben sichtbar |
| Gruppe | die Zählstelle | zurückgehaltene Evidenz = zurückgehaltene Zählstellen |
| Zählung `y` | gezählte Fahrräder in dieser Stunde | das, was der Sensor produziert |
| Replikat | siehe § 3 | hängt vom Design ab |
| Baseline-Kovariaten | `stunde` (24 Stufen), `wochentag` (7 Stufen) | additiver Tagesgang + Wochentagsniveau |
| Hypothesen | `regen`, `regen_mm`, `dunkelheit`, `feiertag`, `ferientag` | Eigenschaften einer **Stunde einer Zählstellenwoche** |
| Schichten | `stunde_des_tages` | Regen wird nur zwischen gleichen Uhrzeiten getauscht |

Der Kern konditioniert auf die Gesamtzahl je Unit und fragt, **wo innerhalb** der Unit die
Zählungen fallen. Für eine Zählstelle ist das genau die richtige Frage: Das Niveau des
Radverkehrs an diesem Ort (Lage, Jahreszeit, Wetter der ganzen Woche) rechnet sich heraus,
getestet wird nur die **Form des Wochenprofils**. Deshalb lassen sich eine ruhige Nebenstraße
und die Jannowitzbrücke überhaupt gemeinsam auswerten.

---

## 3. Zwei Designs — und warum es zwei sein müssen

Ein Merkmal gehört im Kern zu einer **Unit** und ist in jedem Replikat gleich. Wetter ist das
nicht: Der Regen in Woche 20 des Jahres 2023 ist nicht der Regen in Woche 20 des Jahres 2024.
Das erzwingt eine Entscheidung, und dieser Use Case baut beide Hälften:

### `WEATHER` — das Design, in dem geprüft wird
* Unit = Zählstelle × **datierte** Woche (`100024661/2024-W20`)
* ein unabhängiges Replikat (`gesamt`), Evidenz aus **zurückgehaltenen Zählstellen**
  (`evidence = GROUPS`)
* Wetter, Feiertage und Ferien sind echte Eigenschaften der Unit
* Preis dafür: Die beiden Aufgaben, die eine zweite Bibliothek brauchen – Tiefenprognose (T6)
  und Bibliotheksdesign (T11) – sind `NOT_APPLICABLE`, die Auflösungsanalyse (T8)
  `NO_CROSS_PAIR`. Das ist keine Lücke, sondern der Grund für das zweite Design.

### `YEARS` — das Design, das die Konstanten misst
* Unit = Zählstelle × **Wochennummer** (`100024661/W20`), ein unabhängiges Replikat **je Jahr**
* Dieselbe Kalenderwoche verschiedener Jahre ist eine echte unabhängige Wiederholung derselben
  Messung, also `evidence = REPLICATES`
* Liefert die zwei Zahlen, die die Kampagnenplanung braucht: die **Streuung zwischen
  Wiederholungen (β)** und das **feinste tragfähige Stundenraster**
* Trägt bauartbedingt keine Wetterhypothese

Die Prognose benutzt β aus `YEARS`, nicht aus `WEATHER`, und jedes Ergebnis nennt die Quelle.

---

## 4. Der Zufallstest je Hypothese — ein eigener Befund

Eine Hypothese frei über alle 168 Stunden zu mischen würde den Tagesgang mitzerstören; der Test
„fände“ dann den Tagesgang. Dafür gibt es die Schichten: Mit `stunde_des_tages` wird Regen
**nur zwischen derselben Uhrzeit verschiedener Tage derselben Woche** getauscht. Zu erklären
bleibt dann genau: „an diesem Dienstag um 17 Uhr regnete es, an jenem Donnerstag um 17 Uhr
nicht.“

Das funktioniert für ein Merkmal, das zwischen den Tagen einer Woche wechselt. Für **Dunkelheit**
funktioniert es nicht: Zu einer festen Uhrzeit ist sie an allen sieben Tagen einer Woche
praktisch gleich — innerhalb einer Schicht gibt es nichts zu tauschen, der Test wäre leer.

`features.leverage` misst das **vor** jeder Rechnung und `run.py` schreibt es nach
`beweglichkeit.tsv`. Gemessen (2024, alle Zählstellen):

| Hypothese | Null | beweglich in Schichten | verschieden zwischen Einheiten |
| --- | --- | --- | --- |
| `regen` | POSITIONS + Schichten | 41 % | 98 % |
| `feiertag` | POSITIONS + Schichten | 18 % | 94 % |
| `dunkelheit` | **UNITS** | **0 %** | 79 % |
| `ferientag` | **UNITS** | **0 %** | 93 % |

Deshalb läuft die Analyse in **Pässen**: ein Kernlauf je Null, jeder mit den Hypothesen, die zu
ihr gehören (`analysis.passes`). Die Holm-Korrektur gilt innerhalb eines Passes, also über die
Hypothesen, die gegen dieselbe Null getestet werden — genau die Familie, für die sie gedacht ist.

---

## 5. Die Kampagnenplanung

Zwei unabhängige Wege, beide aus dem Kern:

**Gemessen** (`campaign.depth_curve`, Flag `--depth-curve`): Die echten Zählungen werden auf
einen Bruchteil ihrer Tiefe ausgedünnt (`core.thinning.thin_nested`, geschachtelte
Teilstichproben) und die ganze Analyse läuft erneut. Der Anteil, bei dem das Verdict aufhört
„nachweisbar“ zu sein, ist der Zählaufwand, den die Antwort wirklich braucht — ohne jedes
Rauschmodell.

**Prognostiziert** (`campaign.forecast`, `campaign.frontier`): `core.prospective` berechnet das
Signal je Zählung einmal und beantwortet danach jedes „was wäre wenn“ durch Arithmetik. Erst das
macht eine ganze Kostenfrontier bezahlbar.

### Die zwei Achsen einer Zählkampagne

| Kampagne | Kern |
| --- | --- |
| mehr Zählstellen | mehr Units |
| länger je Standort zählen | mehr Units (eine Unit **ist** eine Zählstellenwoche) |
| nur einen Teil der Woche zählen | Tiefenfaktor `m` |
| die ganze Kampagne wiederholen | Replikate `R` |

Die letzte Zeile gehört ausgesprochen: Eine Kampagne zu wiederholen kostet Geld und erhöht die
Trennschärfe dieses Tests **nicht** (Designregel D-7 des Kerns). Was sie erhöht, ist Zählen an
mehr Orten oder längeres Zählen. Ein Plan, der das sagt, ist nützlicher als einer, der
Wiederholungen stillschweigend mitberechnet.

### Preise
`CampaignPrices(per_site, per_week)` rechnet die Budgetgrößen eines Planers exakt auf die zwei
Preisschlüssel des Kerns um (`core_prices`), sodass `core.design.choose` dieselben Kosten
ausgibt wie `prices.cost(sites, weeks)`. Voreinstellung: 1200 € je Zählstelle, 150 € je
Zählstellenwoche — beide über die Kommandozeile zu ändern.

### K und die Blöcke
Die Prognose hängt von der Zahl der zurückgehaltenen Blöcke K ab. Die Analyse hält Zählstellen
in `n_folds` Blöcken zurück, deshalb wird die Planungsvorlage vorher **auf genau diese Blöcke
umgruppiert** (`campaign.planning_template`). Ohne diesen Schritt würde der Plan stillschweigend
einen Block je Zählstelle annehmen und eine andere Trennschärfe melden, als die Analyse gemessen
hat.

---

## 6. Was bewusst weggelassen oder offengelegt wird

* **Sensorausfall ist keine ruhige Stunde.** Eine Woche wird nur verwendet, wenn **alle** 168
  Stunden für jede gezählte Richtung vorliegen. 2024 sind das 1006 von 1215 Wochen (82,8 %).
  Unvollständige Wochen werden gezählt und verworfen, nie mit Nullen gefüllt. Genau deshalb
  bittet das Datenfeedback um ein Ausfallkennzeichen in der veröffentlichten Datei.
* **Leere Richtungsspalte heißt zweierlei.** Bei einer Zählstelle, die nur eine Richtung zählt,
  heißt sie „diese Richtung existiert nicht“; bei einer, die beide zählt, „keine Messung“. Die
  Metadaten entscheiden, welches von beidem — und nur der zweite Fall gilt als fehlend.
* **Fahrtrichtungen sind Teilmessungen, keine Wiederholungen.** `--directions pseudo` führt sie
  als `PSEUDO`-Replikate und beschränkt den Lauf dadurch auf die 20 Zählstellen, die beide
  Richtungen zählen. Voreinstellung ist `total` (beide summiert), weil vier zusätzliche Gruppen
  für die zurückgehaltene Evidenz mehr wert sind als eine Teilmessung, die zur Evidenz ohnehin
  nichts beiträgt.
* **Die Ausdünnung setzt voraus**, dass sich das Stundenprofil einer Zählstelle über die
  Kampagne nicht ändert. Das steht im Bericht, nicht im Anhang.
* **Die Jahre sind nur unabhängig**, solange sich die Infrastruktur am Standort nicht geändert
  hat. Die gemessene Streuung β fängt einen Teil davon auf; Baustellenjahre müsste man markieren.

---

## 7. Ergebnis eines vollständigen Laufs (2024)

Gemessen mit

```
python -m uc1_radverkehr.run --years 2024 --reference-years 2023 2024
```

auf allen 24 Zählstellen, Laufzeit 1 297 s (22 Minuten), Voreinstellungen unverändert.

**Datenlage.** `WEATHER`: 1 001 Einheiten aus 24 Zählstellen, 1 006 von 1 215 Wochen
vollständig (82,8 %), 22 356 625 Fahrräder. `YEARS` (2023 gegen 2024): 847 Einheiten,
2 040 von 2 272 Wochen vollständig (89,8 %), 46 821 998 Fahrräder.

**Befunde.** Alle vier Hypothesen sind nachweisbar, jede mit dem feinsten p-Wert, den
199 Permutationen hergeben:

| Hypothese | Verdict | Vorhersagegewinn (nats/Zählung) | p | p (Holm) | Trennschärfe |
| --- | --- | --- | --- | --- | --- |
| `regen` | `RECOVERABLE` | 2,23 · 10⁻³ | 0,005 | 0,010 | 1,00 |
| `feiertag` | `RECOVERABLE` | 1,94 · 10⁻³ | 0,005 | 0,010 | 1,00 |
| `ferientag` | `RECOVERABLE` | 3,69 · 10⁻⁴ | 0,005 | 0,010 | 1,00 |
| `dunkelheit` | `RECOVERABLE` | 2,21 · 10⁻⁴ | 0,005 | 0,010 | 1,00 |

Der Vorhersagegewinn ordnet die Hypothesen: Regen und Feiertag erklären je etwa das Zehnfache
dessen, was Dunkelheit und Ferientag zur Vorhersage einer zurückgehaltenen Zählstelle beitragen
— und zwar **zusätzlich** zu Uhrzeit und Wochentag, die beide ohnehin im Modell stehen.

**Beweglichkeit.** Die Vorprüfung bestätigt die Zuordnung der Nullhypothesen an echten Daten:

| Hypothese | Zufallstest | beweglich in Schichten | Einheiten unterscheiden sich |
| --- | --- | --- | --- |
| `regen` | `POSITIONS` | 41 % | 98 % |
| `feiertag` | `POSITIONS` | 18 % | 94 % |
| `dunkelheit` | `UNITS` | **0 %** | 79 % |
| `ferientag` | `UNITS` | **0 %** | 93 % |

Die 0 % sind exakt und kein Rundungsartefakt: zu einer festen Uhrzeit ist innerhalb einer Woche
jeder Tag gleich hell und gleich Ferientag. Ohne diese Vorprüfung hätte der geschichtete
Zufallstest für beide Hypothesen einen leeren Test gerechnet.

**Streuung und Auflösung.** β = 1 749 (95 %-Intervall 1 550 … 1 957) aus 847 Paaren derselben
Kalenderwoche in zwei Jahren; `multinomial_kompatibel = FALSE`, zwei Jahre streuen also
nachweislich stärker als reiner Zählzufall. Die Auflösungsanalyse trägt das in Binbreiten:
bei voller Tiefe stimmen zwei Jahre zu 54 % über die Lage der Zählungen überein, was die
**Stundenauflösung trägt** (wirksame Breite 1 h); bei halber Tiefe reicht es für 2 h, bei einem
Viertel und einem Zehntel der Zählungen erreicht keine Binbreite mehr die Schwelle 0,5. Wer
weniger zählt, bekommt also nicht ein ungenaueres Stundenprofil, sondern gar keines mehr.

**Kampagne.** Mit den vorhandenen 1 001 Zählstellenwochen liegt der kleinste nachweisbare
Effekt bei 0,012 (Faktor 1,01); für Trennschärfe 80 % beim geplanten Effekt 0,25 genügen
**10 Zählstellenwochen**. Der günstigste Entwurf im Raster, der das Ziel erreicht, sind
**6 Zählstellen über 1 Woche für 8 100 EUR** (erreichte Trennschärfe 0,97, nachweisbar ab 0,160);
sechs Zählstellen über 13 Wochen kosten 18 900 EUR und drücken die Nachweisgrenze auf 0,044.

---

## 8. Laufzeit und Einstellungen

Gemessen auf 1006 Zählstellenwochen (2024, alle Zählstellen): rund **1,3 s je Permutation** und
**2,8 s je Trennschärfe-Simulation**, also etwa fünf Minuten je Hypothese mit den
Voreinstellungen (`n_perm = 199`, `n_sim = 20`). `--quick` (`n_perm = 59`, `n_sim = 10`) braucht
rund anderthalb Minuten je Hypothese und liefert gröbere p-Werte — gut zum Entwickeln, nicht für
ein veröffentlichtes Ergebnis.

| Datei | Inhalt |
| --- | --- |
| `verdicts.tsv` | je Hypothese: Verdict, Ampel, Vorhersagegewinn, p, Holm-p, Trennschärfe |
| `tasks.tsv` | je Pass und Kernaufgabe: gelaufen, übersprungen (mit Grund) oder gescheitert |
| `beweglichkeit.tsv` | kann der gewählte Zufallstest die Hypothese bewegen? |
| `streuung.tsv` | β mit Konfidenzintervall, aus dem Jahresvergleich |
| `aufloesung.tsv` | Übereinstimmung zweier Jahre je Binbreite und Tiefenanteil |
| `prognose.tsv` | Signal je Zählung, Trennschärfe, kleinster nachweisbarer Effekt, nötige Einheiten |
| `frontier.tsv` | je Kampagne (Zählstellen × Wochen): Trennschärfe, kleinster nachweisbarer Effekt, Kosten |
| `tiefenkurve.tsv` | Verdict bei ausgedünnter Tiefe (nur mit `--depth-curve`) |
| `zaehlstellen.tsv` | die verwendeten Zählstellen mit Bezirk und Richtungen |
| `provenance.json` | jede geladene Datei mit SHA-256, alle Einstellungen, Kern-Hashes |
| `bericht.txt` | dieselben Befunde in deutschen Sätzen, Ampel mit Symbol **und** Text |
