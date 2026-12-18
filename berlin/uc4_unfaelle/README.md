# Use Case 4 — „Wen trifft es im Dunkeln?“

**Beitrag:** Das Stundenprofil von Unfällen ist zuerst das Stundenprofil des Verkehrs — nachmittags
passiert mehr, weil nachmittags mehr unterwegs ist. Eine Aussage über **Risiko** muss deshalb durch
die Exposition teilen, und genau die trägt der Unfallatlas selbst: Für jeden Unfall ist vermerkt,
wer beteiligt war. Die Unfälle **einer** Gruppe lassen sich damit gegen die Unfälle **aller
übrigen** in derselben Stunde, demselben Bezirk, demselben Monat rechnen. Die Frage lautet dann
nicht mehr „wann passieren Radunfälle?“, sondern: **Sagt die Dunkelheit vorher, wo im Tag die
Unfälle dieser Gruppe liegen — über das Stundenprofil aller anderen Unfälle hinaus?**

```
python -m uc4_unfaelle.run --out out/uc4_unfaelle
```

---

## 1. Datenquelle

| | |
| --- | --- |
| Datensatz | [Unfallatlas — Punktgenaue Daten zu Straßenverkehrsunfällen](https://unfallatlas.statistikportal.de/) |
| Herausgeber | Statistische Ämter des Bundes und der Länder |
| Lizenz | Datenlizenz Deutschland – Namensnennung – Version 2.0 (`dl-de/by-2-0`) |
| Bezogen über | `https://www.opengeodata.nrw.de/produkte/transport_verkehr/unfallatlas/Unfallorte<jahr>_EPSG25832_CSV.zip` |
| Umfang | eine Zeile je Unfall mit Personenschaden, bundesweit rund 270 000 im Jahr, davon rund 12 000 in Berlin |

**Zusatzquellen:** keine. Sonnenauf- und -untergang und damit die Dunkelheit werden gerechnet
(NOAA-Algorithmus in `berlinlib.solar`), die Nacht ist eine Definition, die Bezirke stehen in
`berlinlib.lor`. Dieser Use Case lädt genau eine Datei je Jahrgang.

### Drei Eigenschaften der Quelle, die jede Auswertung betreffen

**a) Es gibt keinen Tag des Monats.** Ein Unfall ist datiert nach Jahr, Monat, Wochentag und
Stunde — und nicht feiner, absichtlich: Ein Datum plus eine Straßenecke würde die Beteiligten oft
identifizierbar machen. Jedes Merkmal dieses Use Case lebt deshalb auf (Monat, Stunde) oder
(Wochentag, Stunde). Niederschlag eines bestimmten Tages, ein Feiertag oder die Schulferien lassen
sich **gar nicht** anspielen. Dunkelheit wird als Mittel über die Tage des Monats gerechnet.

**b) Berlin ist erst ab 2018 enthalten.** Die Jahrgänge 2016 und 2017 werden am selben Ort, im
selben Format veröffentlicht und enthalten **keinen einzigen** Berliner Unfall — das Land ist dem
Atlas später beigetreten. Ein Lauf, der diese Jahre bekommt, liest eine Viertelmillion Zeilen und
zählt keine; `sources.accidents` meldet das als Befund je Jahrgang (`ohne_berlin`) und bricht mit
einer Fehlermeldung ab, die das Jahr nennt, statt ein leeres Ergebnis zu liefern. Ohne
`--years` liest ein Lauf von vornherein nur die Jahrgänge, die Berlin enthalten können
(`sources.berlin_years`) — das sind derzeit acht, 2018 bis 2025.

**c) Die Spaltennamen wechseln zwischen den Jahrgängen.** Der Straßenzustand heißt bis 2020
`STRZUSTAND` und ab 2021 `IstStrassenzustand`; die sonstigen Beteiligten heißen 2018 `IstSonstig`
und danach `IstSonstige`; 2017 heißt die Lichtverhältnis-Spalte `LICHT`. Jedes Feld wird deshalb
unter **allen** Namen gelesen, die es je hatte (`sources.FIELDS`) — und ein Feld, das ein Jahrgang
unter keinem davon führt, wird gezählt und gemeldet (`fehlende_felder`), nie stillschweigend als
Null gelesen. Ein `network`-Test liest die drei Jahrgänge mit den drei Schreibweisen (2018, 2021,
2023) und prüft, dass kein Feld fehlt; ein Offline-Test prüft dasselbe an der Schreibweise von
2018, weil ein stillschweigend fehlender Straßenzustand eine nasse Fahrbahn zu einer trockenen
machen würde.

### Warum nicht der Berliner Datensatz?

Berlin veröffentlicht unter [Verkehrsunfallsituation
Berlin](https://daten.berlin.de/datensaetze/verkehrsunfallsituation-berlin) (Polizei Berlin,
CC BY 4.0) eine eigene CSV. Sie wird hier **nicht** verwendet, und zwar wegen ihres Inhalts: Sie
führt eine Zeile je **beteiligter Person** eines **einzelnen Jahres** (Spalten `polabschnitt`,
`datum`, `uhrzeit`, `kategorie`, `artvkstala`, `alterjahre`, `unfallfolgen`, `ursache1…3`) — also
mit Straße und Stunde, aber **ohne Lichtangabe** und ohne unfallbezogene
Beteiligungskennzeichen. Genau diese beiden Felder sind hier die Analyse: `ULICHTVERH` ist die
Hypothese `polizei_dunkelheit`, und `IstRad`/`IstFuss`/… ist die Gruppenbildung. Der bundesweite
Unfallatlas liefert beides, für acht Jahrgänge.

Die **Abrufbarkeit** derselben Datei ist trotzdem ein Datenfeedback-Befund, und ein unschöner:
Dieselbe URL, abgerufen mit derselben generischen Kennung, antwortete am **15.12.2026 mit HTTP
403** und am **16.12.2026 mit HTTP 200** und 27 MB `text/csv`. Eine Quelle, die automatisierte
Abrufe mal abweist und mal bedient, ist für eine reproduzierbare Auswertung schlechter als eine,
die dauerhaft das eine oder das andere tut. Beides — der fehlende Inhalt und die wechselnde
Erreichbarkeit — steht als `network`-Test in der Suite, nicht als Fußnote.

---

## 2. Abbildung auf das Framework

| Framework | Hier | Begründung |
| --- | --- | --- |
| Unit | Bezirk × Kalendermonat (`MONATE`) bzw. Bezirk × Monatsnummer (`JAHRE`) | Dunkelheit ist eine Eigenschaft eines Monats |
| Position (L = 24) | Stunde des Tages, 0 … 23 | das Feinste, was die Quelle hergibt |
| Gruppe | der Bezirk | zurückgehaltene Evidenz = zurückgehaltene Bezirke |
| Zählung `y` | ein Unfall mit Personenschaden **der gezählten Gruppe** | die Quelle kennt keine Unfälle ohne Personenschaden |
| Replikat | siehe § 3 | hängt vom Design ab |
| Baseline-Kovariaten | `tagesabschnitt` (4 Stufen à 6 Stunden), `vergleichsprofil` | siehe unten |
| Hypothesen | `dunkel_anteil`, `daemmerung_anteil`, `nachtstunden`, `polizei_dunkelheit` | Eigenschaften einer **Stunde eines Bezirksmonats** |
| Schichten | keine | die Achse hat 24 Positionen und keine innere Struktur, die zu erhalten wäre |

### Warum es keine Stunden-Kovariate gibt

Die Positionsachse **ist** die Uhrzeit. Eine kategoriale Kovariate über alle 24 Stunden würde die
Achse exakt ausfitten — das Modell wäre gesättigt und keine Hypothese könnte noch etwas erklären.
Die Baseline ist deshalb die **grobe** Einteilung in vier Sechs-Stunden-Blöcke.

### Warum die Vergleichsgruppe als Kovariate eingeht — und nicht als zweite Zählung

`vergleichsprofil` ist das Stundenprofil **aller Unfälle, die nicht zur gezählten Gruppe gehören**,
als Log-Anteil. Es nimmt den schlichten Umstand auf, dass mehr passiert, wenn mehr unterwegs ist.
Eine Hypothese muss darüber hinaus erklären, wo die Unfälle *dieser* Gruppe liegen — das ist so
nah an „je gefahrenem Kilometer“, wie ein Datensatz ohne Verkehrsmengen kommt.

Das ist bewusst **keine** zweite Zählung: Der Kern zählt eine Größe je Position, und die
Vergleichsgruppe ist keine Messwiederholung derselben Sache, sondern der Nenner. Als Kovariate
steht sie in der Baseline, gegen die jede Hypothese antreten muss.

Mit `--outcome alle` gibt es keine Vergleichsgruppe, die Expositionskovariate entfällt — und damit
stellt der Lauf genau die Frage, die ein Dashboard stellt. Der Unterschied zwischen beiden
Läufen ist in § 7 zu sehen.

### Warum die Lichtangabe der Polizei *nach* der berechneten Sonne geprüft wird

`polizei_dunkelheit` ist ein **erfasstes** Feld, kein gerechnetes: Es kann enthalten, was die Sonne
nicht hergibt — Straßenbeleuchtung, Nebel, eine tiefe Wintersonne. Seine Baseline enthält deshalb
`dunkel_anteil`, und das Verdict beantwortet die enge Frage: *Sagt das Lichtfeld der Polizei
etwas, das die gerechnete Sonne nicht schon sagt?* Gebaut wird es ausschließlich aus den Unfällen
der **Vergleichsgruppe**, nie aus den gezählten — sonst wäre es eine Funktion der Zählungen, die
es vorhersagen soll. Ohne Vergleichsgruppe (`--outcome alle`) entfällt die Hypothese mit genau
dieser Begründung.

Weil Baseline und Null zusammen eine Rechnung bestimmen, läuft der Kern **einmal je Null und
Baseline** (`analysis.passes`); Holm korrigiert innerhalb eines Laufs über die Hypothesen, die sich
beides teilen.

### Warum Dunkelheit zwischen Einheiten und Nacht innerhalb geprüft wird

`nachtstunden` ist in jeder Einheit dasselbe Array (22:00–04:59) — zwischen Einheiten gibt es
nichts zu vertauschen, der Zufallstest muss die Stunden **innerhalb** eines Monats vertauschen
(`POSITIONS`). `dunkel_anteil` wandert über das Jahr und wird deshalb zwischen ganzen
Bezirksmonaten vertauscht (`UNITS`): Jedes vertauschte Array sagt weiterhin „nachts ist es
dunkel“, zerstört wird nur die Ausrichtung auf *diesen* Monat. `berlinlib.leverage` misst beides,
bevor gerechnet wird, und schreibt es nach `beweglichkeit.tsv`.

---

## 3. Zwei Designs

### `MONATE` — zurückgehaltene Bezirke

Eine Einheit ist ein Bezirk in einem Kalendermonat, ein unabhängiges Replikat. Die Evidenz kommt
aus zurückgehaltenen **Bezirken** (`evidence = GROUPS`): angepasst wird auf neun Bezirken,
bewertet auf dreien. Der Kern markiert damit die Vorhersage der Lesetiefe (T6) und die
Versuchsplanung (T11) als `NOT_APPLICABLE` und findet für den Auflösungs-Sweep (T8) kein
Replikatpaar.

### `JAHRE` — zurückgehaltene Jahrgänge

Eine Einheit ist ein Bezirk in einer **Monatsnummer**, und jeder veröffentlichte Jahrgang ist eine
Wiederholung derselben Einheit. Acht Jahrgänge derselben zwölf Bezirke sind dann acht Messungen
desselben Profils — daher kommen die Streuung zwischen Wiederholungen (T3) und die Auflösung der
Stundenachse (T8), und die Evidenz kommt aus zurückgehaltenen Jahrgängen
(`evidence = REPLICATES`). Auch die Vorhersage der Lesetiefe (T6), die im `MONATE`-Entwurf
`NOT_APPLICABLE` bleibt, läuft hier — `tasks.tsv` führt für beide Entwürfe jeden Knoten mit Status
und Grund.

Der Preis dieses Designs steht in seinem eigenen Bericht: Eine Einheit zählt nur mit, wenn sie in
**jedem** Jahrgang genug Unfälle hat (`complete_units`). Aus 144 möglichen Bezirksmonaten werden
so für die Radgruppe 67 Einheiten aus 10 Bezirken — zwei Bezirke haben in mindestens einem
Jahrgang zu wenige Radunfälle, um zurückgehalten werden zu können. Das ist keine Schwäche der
Rechnung, sondern eine Eigenschaft der Datenmenge, und der Lauf sagt es.

Ein Befund, der **beide** Entwürfe übersteht, hängt weder am Bezirk noch am Jahrgang. Beide
Entwürfe laufen standardmäßig, und `bericht.txt` stellt ihre Verdicts nebeneinander.

---

## 4. Die Gruppenkurve — der eigentliche Beitrag

`analysis.group_curve` wiederholt die **ganze** Analyse je Gruppe von Verkehrsteilnehmern
(`sources.GROUPS`):

| `--outcome` | gezählt werden | Vergleichsgruppe |
| --- | --- | --- |
| `rad` | Unfälle mit Fahrradbeteiligung | alle übrigen |
| `fuss` | Unfälle mit Fußgängerbeteiligung | alle übrigen |
| `krad` | Unfälle mit Kraftradbeteiligung | alle übrigen |
| `schwer` | Unfälle mit Getöteten oder Schwerverletzten | alle übrigen |
| `alle` | alle Unfälle mit Personenschaden | **keine** |

Jede Gruppe wird gegen die Unfälle gezählt, zu denen sie *nicht* gehört. Dadurch sind die Zeilen
vergleichbar: Ein `++` heißt nicht „in dieser Gruppe passiert nachts viel“, sondern „die Dunkelheit
sagt vorher, wo im Tag die Unfälle dieser Gruppe liegen — über das Stundenprofil aller übrigen
hinaus“. Die Gruppe mit den meisten Unfällen hat dabei keinen Vorteil; `alle` steht in der Kurve,
weil dort die Exposition fehlt und man sieht, was die gepoolte Frage daraus macht.

---

## 5. Was bewusst weggelassen oder offengelegt wird

* **Keine Koordinaten.** Der Atlas ist punktgenau; dieser Use Case rechnet auf Bezirken. Eine
  Auswertung auf Straßenabschnitten wäre möglich, hätte aber je Einheit zu wenige Unfälle für
  ein Stundenprofil — und die Frage dieses Use Case ist die Zeit, nicht der Ort.
* **Keine Unfälle ohne Personenschaden.** Die Quelle kennt sie nicht. Jede Aussage gilt für
  Unfälle mit Personenschaden.
* **Die Schwere ist eine Gruppe, kein Gewicht.** `schwer` zählt Unfälle mit Getöteten oder
  Schwerverletzten als eigene Gruppe gegen die übrigen. Getötete werden nicht höher gewichtet als
  Schwerverletzte — eine Gewichtung wäre eine Wertung, die nicht aus den Daten kommt.
* **Kein Tag, also kein Wetter und kein Kalender.** Siehe § 1a. `berlinlib.dwd` und
  `berlinlib.calendar_de` sind vorhanden und werden hier nicht benutzt, weil sie sich nicht
  anspielen lassen.
* **Keine Verkehrsmengen.** Es gibt keine stündlichen Verkehrsmengen je Bezirk für Berlin. Die
  Vergleichsgruppe ist der Ersatz dafür, und sie ist ein Ersatz: Sie misst, wie sich die Unfälle
  *einer* Gruppe von denen aller anderen unterscheiden, nicht das Risiko je Kilometer.
* **Das Lichtfeld wird geprüft, nicht geglaubt.** `lichtvergleich.tsv` stellt die erfasste
  Dunkelheit je (Monat, Stunde) der gerechneten gegenüber. Die Hypothese `polizei_dunkelheit`
  muss über die gerechnete Sonne hinaus etwas erklären, sonst bleibt sie ohne Verdict.
* **Nichts wird aufgefüllt.** Eine Einheit unterhalb der Schwelle (`--min-total`, Standard 20)
  wird verworfen und gezählt, nie mit Nullen gefüllt. Jede gelesene Zeile ist verbucht: gezählt,
  anderes Bundesland, unbekannter Bezirk oder unlesbar — die Summe muss stimmen (`balanced`).

---

## 6. Laufzeit und Ausgabedateien

Der erste Lauf lädt je Jahrgang rund 12 MB (acht Jahrgänge ≈ 100 MB) und streamt sie zeilenweise;
nur Berlins Zeilen werden gehalten. Spätere Läufe lesen aus `cache/`.

| Datei | Inhalt |
| --- | --- |
| `verdicts.tsv` | ein Verdict je Hypothese im `MONATE`-Entwurf, mit Ampel, Grund und Zahlen |
| `verdicts_jahre.tsv` | dasselbe im `JAHRE`-Entwurf |
| `tasks.tsv` | jeder Planerknoten beider Entwürfe mit Status und Grund |
| `beweglichkeit.tsv` | kann der gewählte Zufallstest die Hypothese überhaupt bewegen? |
| `stundenprofil.tsv` | je Stunde: gezählte Gruppe, Vergleichsgruppe, Anteil, gerechnete und erfasste Dunkelheit |
| `lichtvergleich.tsv` | je (Monat, Stunde): erfasste gegen gerechnete Dunkelheit, mit Differenz |
| `streuung.tsv` | Streuung zwischen den Jahrgängen derselben Einheit (T3) |
| `aufloesung.tsv` | Auflösungs-Sweep über Stundenraster (T8) |
| `gruppenkurve.tsv` | dieselbe Analyse je Gruppe von Verkehrsteilnehmern |
| `provenance.json` | SHA-256 jeder gelesenen Datei, alle Einstellungen, Dataset- und Spec-Hashes des Kerns |
| `bericht.txt` | dieselben Befunde in deutschen Sätzen |

Nützliche Schalter: `--outcome` (gezählte Gruppe), `--years`, `--districts`, `--group-design JAHRE`
(Gruppenkurve im Jahresentwurf), `--skip-groups`, `--skip-years-design`, `--quick`.

---

## 7. Ergebnis eines vollständigen Laufs (Jahrgänge 2018–2025)

```
python -m uc4_unfaelle.run
```

514 Sekunden, 8 Jahrgänge aus dem Cache: **100.546 Berliner Unfälle mit Personenschaden aus
2.024.124 bundesweiten Zeilen**, jede Zeile verbucht. Gezählt wird die Gruppe `rad`: 37.948
Unfälle mit Fahrradbeteiligung (37,7 %) gegen 62.598 übrige, 781 Einheiten aus 12 Bezirken.

### Dieselbe Frage, zwei zurückgehaltene Mengen

Die p-Werte sind die **Holm-korrigierten**, wie `verdicts.tsv` sie führt; der unkorrigierte Wert
steht in derselben Datei daneben.

| Hypothese | `MONATE` (zurückgehaltene Bezirke) | `JAHRE` (zurückgehaltene Jahrgänge) |
| --- | --- | --- |
| `dunkel_anteil` | **++ nachweisbar** (+0,0183 nats/Zählung, p = 0,01, Trennschärfe 1,00) | **++ nachweisbar** (+0,0083, p = 0,01, 0,60) |
| `nachtstunden` | **++ nachweisbar** (+0,0163, p = 0,005, 0,60) | **++ nachweisbar** (+0,0048, p = 0,005, 0,55) |
| `daemmerung_anteil` | ++ nachweisbar (+0,00016, p = 0,01, 1,00) | **?** zu wenig Daten (p = 0,075, 0,35) |
| `polizei_dunkelheit` | **?** zu wenig Daten (p = 1,00, 0,45) | **?** zu wenig Daten (p = 0,98, 0,10) |

Dass der Anteil der dunklen Stunde vorhersagt, wo im Tag die Radunfälle liegen, hält also
**sowohl** auf Bezirken, die die Anpassung nie gesehen hat, **als auch** auf Jahrgängen, die sie
nie gesehen hat — und zwar über das Stundenprofil aller übrigen Unfälle hinaus. Der
Vorhersagegewinn ist im Jahresentwurf kleiner, die Trennschärfe niedriger: 67 Einheiten aus 10
Bezirken statt 781 aus 12 ist der Preis dafür, dass jede Einheit in *jedem* Jahrgang genug Unfälle
haben muss.

`daemmerung_anteil` ist der Fall, in dem die beiden Entwürfe auseinandergehen. Der
Vorhersagegewinn ist mit +0,00016 nats/Zählung winzig, sein Schätzbereich schließt die Null ein
(`TRANSFER_IMPRECISE`), und sobald Jahrgänge statt Bezirken zurückgehalten werden, bleibt nur noch
„zu wenig Daten“. Das ist kein Widerspruch, sondern die ehrliche Lesart eines Effekts an der
Nachweisgrenze — und genau der Unterschied, den ein Dashboard nicht zeigen kann.

### Die Konstanten, die nur der Jahresentwurf hergibt

* **Streuung zwischen zwei Jahrgängen derselben Einheit:** beta = 4096 (95 %: 892 … ∞, 1876
  Paare), **multinomial kompatibel**. Zwei Jahrgänge desselben Bezirksmonats unterscheiden sich
  nicht stärker, als reiner Zählzufall erklärt. Für eine Prognose heißt das: Mehr Jahrgänge
  derselben Art helfen, weil sie keine zusätzliche Streuung mitbringen.
* **Auflösung der Stundenachse:** keine Rasterbreite — nicht 1, nicht 2, 3, 4 oder 6 Stunden —
  erreicht die geforderte Übereinstimmung von 50 % zwischen zwei Jahrgängen (gemessen 13 % bis
  22 %). Alle Verdicts des Jahresentwurfs tragen deshalb den Hinweis `RESOLUTION_LIMITED`: Das
  *Profil* eines einzelnen Bezirksmonats wiederholt sich auf Stundenebene nur schwach, auch wenn
  der **Zusammenhang** mit der Dunkelheit beide Male nachweisbar ist. Das ist der Unterschied
  zwischen „diese Stunde ist verlässlich die schlimmste“ (nein) und „Dunkelheit sagt etwas über
  die Verteilung über den Tag“ (ja).

### Die Gruppenkurve — dieselbe Analyse, fünfmal

| Gruppe | gezählt | Einheiten / Bezirke | `dunkel_anteil` | `daemmerung_anteil` | `nachtstunden` | `polizei_dunkelheit` |
| --- | --- | --- | --- | --- | --- | --- |
| `rad` | 37.948 (37,7 %) | 781 / 12 | **++** | ++ | **++** | ? |
| `fuss` | 13.745 (13,7 %) | 115 / 10 | **++** | **––** | **++** | ? |
| `krad` | 15.266 (15,2 %) | 240 / 11 | **––** | **––** | **++** | ? |
| `schwer` | 14.709 (14,6 %) | 144 / 11 | ? | ++ | ? | **++** |
| `alle` | 100.546 (100 %) | 1151 / 12 | **––** | ++ | **++** | entfällt |

(`++` nachweisbar, `––` sicher nicht vorhanden und die Datenmenge hätte gereicht, `?` zu wenig
Daten.)

### Was daraus folgt

**1. Dunkelheit trifft nicht alle gleich — und das ist belegbar, in beide Richtungen.** Für
Radunfälle und Fußgängerunfälle sagt der Anteil der dunklen Stunde vorher, wo im Tag sie liegen,
über alle übrigen Unfälle hinaus. Für Kraftradunfälle ist derselbe Effekt **sicher nicht
vorhanden** — und die Datenmenge hätte gereicht, ihn zu finden. Das ist ein belegtes Nein, kein
Achselzucken.

**2. Die gepoolte Frage beantwortet sich selbst anders als jede ihrer Teilfragen.** In der Gruppe
`alle` gibt es keine Vergleichsgruppe und damit keine Exposition: Die Hypothese muss dort nur die
vier Tagesabschnitte schlagen, und der Dunkelheitsanteil eines Monats schafft das nachweislich
nicht (`––`, bei ausreichender Datenmenge). Dieselben Daten, dieselbe Hypothese, dieselbe Null —
und sobald durch die Exposition geteilt wird, ist der Effekt für Radfahrende nachweisbar. Der
Unterschied liegt nicht in der Rechenschärfe, sondern in der Frage: *Wann passiert viel?* ist
nicht *wen trifft es, gemessen an denen, die zur selben Stunde unterwegs waren?* Ein Dashboard
beantwortet die erste Frage und sieht aus, als beantworte es die zweite.

**3. Das Lichtfeld der Polizei verdient sich seine Existenz genau einmal.** In drei der vier
Gruppen, in denen es überhaupt geprüft werden kann, fügt `polizei_dunkelheit` der gerechneten
Sonne nichts hinzu, das in diesen Daten nachweisbar wäre. Bei den **schweren** Unfällen ist es
umgekehrt: Dort ist die erfasste
Dunkelheit nachweisbar und der gerechnete Sonnenstand „zu wenig Daten“. Eine naheliegende
Erklärung — Straßenbeleuchtung, Nebel, tiefe Wintersonne, also genau das, was ein Mensch sieht und
eine Formel nicht — bleibt eine Erklärung; nachgewiesen ist zunächst nur, dass das erfasste Feld
dort etwas trägt, was die Sonne nicht sagt.

**4. Die Uhr ist grober als die Sonne und hält trotzdem überall.** `nachtstunden` (22:00–04:59) ist
in vier von fünf Gruppen nachweisbar und in beiden Entwürfen. Eine Definition, die keinen
Sonnenstand braucht, ist für die Praxis oft genug — nur erklärt sie nicht dasselbe: Sie trennt
Tageszeiten, nicht Lichtverhältnisse.

**5. Was `?` heißt und was es nicht heißt.** Fünf Zellen der Gruppenkurve stehen auf „zu wenig
Daten“. Das ist eine Aussage über die Datenmenge, nicht über Berlin: Bei `schwer` sind es 144
Einheiten statt 781, weil ein Bezirksmonat selten 20 schwere Unfälle hat. Wer diese Frage
beantworten will, braucht mehr Jahrgänge — und weil die Streuung multinomial kompatibel ist,
helfen sie auch.

