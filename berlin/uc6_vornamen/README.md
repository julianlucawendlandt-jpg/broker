# Use Case 6 — „Was verrät ein Vorname über den Bezirk?“

**Beitrag:** Ein Datensatz, der eine Frage nahelegt, die er nicht beantworten kann — und die
Messung dessen, was er stattdessen beantwortet. Die Vornamenslisten nennen zu jedem Namen einen
*Bezirk*. Das ist aber der **Bezirk des Standesamts**, also faktisch der der Geburtsklinik, und
jede Zelle mit höchstens einem Kind ist aus den Bezirkslisten **entfernt**: 2023 sind das 43 %
aller Namensnennungen. Dieser Use Case prüft deshalb die Frage, die die Daten tragen — *wiederholt
sich das Standesamtsprofil eines Namens im nächsten Jahrgang?* — gegen eine **Gegenprobe** und
unter **vier Lesarten der entfernten Zellen**.

```
python -m uc6_vornamen.run --out out/uc6_vornamen
```

---

## 1. Datenquelle

| | |
| --- | --- |
| Datensatz | [Liste der häufigen Vornamen](https://daten.berlin.de/datensaetze/liste-der-h-ufigen-vornamen-2023) (ein Datensatz je Jahr, 2012–2023) |
| Herausgeber | BerlinOnline GmbH, auf Basis von Daten des Landesamtes für Bürger- und Ordnungsangelegenheiten (Standesämter) |
| Lizenz | Creative Commons Namensnennung 3.0 Deutschland (CC BY 3.0 DE) |
| Bezogen über | `https://raw.githubusercontent.com/berlin/haeufige-vornamen-berlin/main/data/<jahr>/all_names.json` |
| Umfang | je Jahr: Anzahl je Standesamt × Name × Geschlecht × Namensstelle, dazu `rare_names` und `unique_names` |

Die Datei beschreibt sich selbst, und dieser Satz ist der Angelpunkt des ganzen Use Case:

> `'common_names'` contains the counts for all names with more than 1 occurrences per
> district+gender+position […] `'rare_names'` containes the counts for all names with less or
> equal than 1 occurrences per district+gender+position, but more than 1 occurrences across all
> districts. `'unique_names'` is the count for all names with less or equal than 1 occurrences
> across all disctricts.

**Zusatzquellen:** keine. Dieser Use Case lädt eine Datei je Jahrgang und sonst nichts.

---

## 2. Drei Eigenschaften, die jede Auswertung betreffen

### a) Der Bezirk ist das Standesamt, nicht der Wohnort

Beurkundet wird dort, wo die Geburt stattgefunden hat. Die Spalte bildet also die Geburtskliniken
ab. Gemessen am Jahrgang 2023: das Standesamt Tempelhof-Schöneberg beurkundete 6 178
Namensnennungen (19,4 %), das von Reinickendorf 251 (0,8 %) — **Faktor 25** zwischen zwei
Bezirken ähnlicher Größe, und Steglitz-Zehlendorf (573) liegt weit unter Spandau (2 796). Wer
diese Achse als Wohnort liest, misst Kliniken.

Deshalb heißt die Hypothese hier nicht „Marie wohnt in Pankow“, sondern: *Verteilt sich ein Name
über die Standesämter so, wie er sich im Jahr davor verteilt hat?* Das ist eine Aussage über
**Beurkundung** — und als solche ist sie sauber prüfbar.

### b) Die Bezirkslisten sind zensiert, nicht lückenhaft

Eine fehlende Zelle bedeutet „niemand **oder ein** Kind“. Die entfernte Masse ist dabei nicht
verloren, sondern in ihrer Summe bekannt: `rare_names` nennt sie je Name berlinweit,
`unique_names` als eine einzige Zahl. Für 2023:

| | Namensnennungen | Anteil |
| --- | ---: | ---: |
| sichtbar je Standesamt (`common_names`) | 31 812 | 56,9 % |
| nur berlinweit, mit Namen (`rare_names`) | 12 117 | 21,7 % |
| nur als Zahl, ohne Namen (`unique_names`) | 11 976 | 21,4 % |
| **gesamt** | **55 905** | 100 % |

Das ist der Grund für die vier Szenarien in § 4. Eine Auswertung, die die fehlenden Zellen als
Nullen liest, behauptet etwas über 43 % der Daten, ohne es zu prüfen.

### c) Gezählt werden Namensnennungen, nicht Kinder

Ab 2017 enthält die Datei die Namensstelle. Ein Kind mit drei Vornamen erscheint dreimal. Die
Zähleinheit dieses Use Case ist deshalb ausdrücklich die **Namensnennung**; die Jahrgänge vor 2017
sind ohne Aufsummieren über die Stellen nicht vergleichbar, weshalb der Standardlauf bei 2017
beginnt.

---

## 3. Abbildung auf das Framework

| Framework | Hier | Begründung |
| --- | --- | --- |
| Unit | ein Vorname mit einem Geschlecht (`Marie/w`) | dieselbe Schreibweise kommt für Mädchen und Jungen vor |
| Position (L = 12) | das Standesamt der Beurkundung | die einzige Ortsangabe der Quelle |
| Gruppe | der **Anfangsbuchstabe** des Namens | zurückgehaltene Evidenz = Buchstaben, die die Anpassung nie gesehen hat |
| Zählung `y` | eine Namensnennung | siehe § 2c |
| Replikat | siehe unten | hängt vom Design ab |
| Baseline-Kovariate | `standesamtanteil` (log-Anteil des Amts an allen Nennungen) | nimmt die Klinikgröße vorweg, die fast jedes Profil erklärt |
| Hypothesen | `vorjahresprofil`, `fremdprofil`, `selten_x_vorjahresprofil` | Eigenschaften eines **Standesamts eines Namens** |
| Schichten | keine | zwölf Ämter ohne innere Struktur |

### Die Achse hat keine Ordnung

Standesämter sind nominal. Benachbarte Positionen zu bündeln — was die Auflösungsaufgabe auf einer
Uhr oder einem Kalender tut — würde hier alphabetische Nachbarn verschmelzen
(Friedrichshain-Kreuzberg mit Lichtenberg) und wäre bedeutungslos. Die Aufgabe läuft deshalb nur
bei Binbreite 1, wo sie eine echte Frage beantwortet: *landet derselbe Name im nächsten Jahrgang
wieder in denselben Ämtern?*

### Warum der Zufallstest `UNITS` ist

Jede Einheit trägt ein eigenes Array — ihr eigenes Profil des Vorjahrgangs. Geprüft wird die
**Ausrichtung** zwischen einem Namen und seiner eigenen Vergangenheit. Der `UNITS`-Test vertauscht
ganze Profile zwischen Namen und zerstört genau diese Ausrichtung; ein vertauschtes Profil sagt
weiterhin „große Ämter beurkunden mehr Kinder“. Der `POSITIONS`-Test würde stattdessen die
Amtsgrößen zerstören, die die Baseline-Kovariate bereits enthält, und damit eine Frage prüfen, die
niemand gestellt hat. `berlinlib.leverage` misst beide Beweglichkeiten, bevor gerechnet wird.

### Die Gegenprobe macht den Test widerlegbar

`fremdprofil` ist genauso gebaut wie `vorjahresprofil`, stammt aber von einem **anderen** Namen
nahezu gleicher Häufigkeit: die Einheiten werden nach ihrer Vorjahressumme sortiert und
benachbarte Einheiten getauscht. Es trägt dieselbe Form, dieselbe Größenordnung und dasselbe
Zählrauschen — kaputt ist nur das eine, worauf es ankommt: der Name, zu dem es gehört.

> Ein Befund, der für `vorjahresprofil` auftritt und für `fremdprofil` nicht, ist eine Aussage über
> Namen. Einer, der für beide auftritt, ist eine Aussage über die Konstruktion.

### Zwei Designs

**`KOHORTE`** — hier wird geprüft. Eine Einheit ist ein Name in *einem* Jahrgang, mit einem
unabhängigen Replikat; die Evidenz kommt aus zurückgehaltenen Anfangsbuchstaben
(`evidence = GROUPS`). Vorhersagetiefe (T6) und Designaufgabe (T11) sind dort
`NOT_APPLICABLE`.

**`JAHRGAENGE`** — hier werden die Konstanten gemessen. Eine Einheit ist ein Name, jeder Jahrgang
ein Replikat davon. Daraus kommen die Streuung zwischen Wiederholungen (T3) und die
Reproduzierbarkeit der Achse (T8).

---

## 4. Die vier Lesarten der entfernten Zellen — der eigentliche Beitrag

`--scenarios` steuert, was über die unterdrückten Zellen angenommen wird. Die entfernte Masse
eines Namens kann nur in Ämtern liegen, aus denen er **fehlt** — ein Amt mit zwei oder mehr
Kindern wurde dort nicht unterdrückt:

| Szenario | Annahme |
| --- | --- |
| `IGNORIEREN` | nichts wird ergänzt; die Datei wird gelesen, wie sie veröffentlicht ist (Standard) |
| `PROPORTIONAL` | die entfernte Masse wird auf die fehlenden Ämter verteilt, im Verhältnis ihrer Gesamtzahlen |
| `KLEINSTE` | alles in das *kleinste* dieser Ämter |
| `GROESSTE` | alles in das *größte* dieser Ämter |

`KLEINSTE` und `GROESSTE` sind die beiden Extreme, die die Unterdrückung überhaupt zulässt. Keines
der vier Szenarien ist die Wahrheit; der Sinn liegt im Vergleich. Ein Verdict, das unter allen
vieren gleich ausfällt, hängt nicht an der Unterdrückung. Eines, das wechselt, ist eine Aussage
über die Unterdrückung — und da niemand außerhalb der Standesämter wissen kann, welche Lesart
richtig ist, ist eine solche Aussage am Ende keine.

Wichtig: ein Szenario wirkt auf die **Zählungen und den Referenzjahrgang gleichermaßen**
(`dataset.applied`). Es wäre ein stiller Fehler, die ergänzte Masse in die Zählungen zu schreiben
und sie bei den Merkmalen zu vergessen.

---

## 5. Was bewusst weggelassen oder offengelegt wird

- **Keine Aussage über Wohnorte.** Weder im Code noch im Bericht wird die Standesamtsachse als
  Wohnort gelesen. `namen.tsv` stellt deshalb neben jeden Namen die Spalte `erwartet_dort`: was
  allein die Größe des Amts vorhersagen würde.
- **Keine Zensurmodellierung.** Der Kern hat kein Modell für links-zensierte Zählungen, und es
  wird auch keines in diesen Use Case hineingeschrieben. Stattdessen werden die Grenzen des
  Möglichen abgefahren (§ 4) — das ist weniger elegant und deutlich ehrlicher.
- **Keine Namen unter `--min-total`.** Ein Name mit zwölf Nennungen über zwölf Ämter hat kein
  Profil, sondern Rauschen. Der Standardwert ist 20 Nennungen; genau dort liegt auch die
  Zensurgrenze am dichtesten, weshalb der Wert eine Einstellung ist und keine Konstante.
- **Keine Kinder.** Gezählt werden Namensnennungen (§ 2c).
- **Vollständige Buchführung.** Jede Nennung landet in einer Einheit oder in einem Zähler:
  `zensur.tsv` listet je Jahrgang sichtbar / nur berlinweit / nur als Zahl, und die Summe muss die
  Gesamtzahl ergeben; `provenance.json` enthält zusätzlich die Zuordnung des Panels.

---

## 6. Laufzeit und Ausgabedateien

Eine Analyse über rund 380 Namen à 12 Positionen braucht mit `--quick` etwa zehn Sekunden; die
vier Szenarien wiederholen sie viermal. `--skip-censoring` lässt sie weg.

| Datei | Inhalt |
| --- | --- |
| `zensur.tsv` | je Jahrgang: sichtbare, nur berlinweit und nur als Zahl veröffentlichte Nennungen |
| `standesaemter.tsv` | je Standesamt und Jahrgang: Nennungen und Anteil |
| `verdicts.tsv` | je Hypothese: Verdict, Ampel, Vorhersagegewinn, p, Holm-p, Trennschärfe |
| `tasks.tsv` | je Pass und Kernaufgabe: gelaufen, übersprungen (mit Grund) oder gescheitert |
| `beweglichkeit.tsv` | alle drei Beweglichkeiten und die für den Test maßgebliche |
| `namen.tsv` | die häufigsten Namen mit ihrem stärksten Standesamt und dem allein aus dessen Größe erwarteten Anteil |
| `streuung.tsv` | β mit Konfidenzintervall, aus dem Jahrgangsvergleich |
| `aufloesung.tsv` | Übereinstimmung zweier Jahrgänge bei Binbreite 1 |
| `zensurszenarien.tsv` | je Lesart: ergänzte Nennungen, Einheiten und Verdict je Hypothese |
| `provenance.json` | die geladenen Dateien mit SHA-256, alle Einstellungen, Kern-Hashes |
| `bericht.txt` | dieselben Befunde in deutschen Sätzen, Ampel mit Symbol **und** Text |

---

## 7. Ergebnis eines vollständigen Laufs (Jahrgänge 2017–2023)

Ein Lauf ohne `--quick` über alle sieben Jahrgänge (278 s). Geprüft wird der Jahrgang **2023**
gegen den Referenzjahrgang **2022**: 383 Namen mit mindestens 20 Nennungen, aus 24
Anfangsbuchstaben.

| Hypothese | Verdict | Vorhersagegewinn | p | Holm-p | Trennschärfe |
| --- | --- | ---: | ---: | ---: | ---: |
| `vorjahresprofil` | **RECOVERABLE** | 1,11e-2 | 0,005 | 0,010 | 1,00 |
| `fremdprofil` (Gegenprobe) | ABSENT_AT_ADEQUATE_POWER | −7,5e-5 | 0,600 | 0,600 | 1,00 |
| `selten_x_vorjahresprofil` | RECOVERABLE | 3,88e-4 | 0,005 | 0,005 | 1,00 |

**Die Gegenprobe hält.** Das eigene Vorjahresprofil eines Namens sagt vorher, in welchen
Standesämtern er dieses Jahr beurkundet wird — auf Namen, deren Anfangsbuchstaben die Anpassung
nie gesehen hat. Das Profil eines **anderen**, nahezu gleich häufigen Namens sagt nichts vorher:
Vorhersagegewinn −7,5e-5 bei Trennschärfe 1,00, also ein belegbares Nein und kein
Datenmangel. Damit ist ausgeschlossen, dass der Befund an der Bauform des Merkmals liegt.

Der Zusatzbefund `selten_x_vorjahresprofil` ist zwar nachweisbar, aber mit 3,88e-4 um den Faktor
29 kleiner als der Haupteffekt und trägt `TRANSFER_IMPRECISE`: seltenere Namen tragen etwas mehr
Standesamtsinformation als häufige, aber die Schätzung ist über die Faltungen hinweg unscharf.

### Was das *nicht* heißt

Das Profil ist reproduzierbar, aber grob. Die Auflösungsaufgabe vergleicht zwei Jahrgänge
derselben Namen: die Übereinstimmung liegt bei **0,32** (volle Tiefe), bei halber Zähltiefe 0,23,
bei einem Viertel 0,13 — die Schwelle 0,5 wird **nie erreicht**, es gibt also keine wirksame
Breite. Und die Streuung zwischen den Jahrgängen ist **β = 149** (KI 131–172, 6 258 Paare,
multinomial kompatibel: **FALSE**): dieselben Namen verteilen sich von Jahrgang zu Jahrgang
nachweislich unruhiger, als reines Zählrauschen erlaubt. Es gibt ein stabiles Signal *und* eine
echte Übersteuerung darüber. Wer aus einer einzelnen Jahresliste eine Bezirkskarte der Vornamen
baut, zeichnet zu einem erheblichen Teil Rauschen.

Die größten Ausschläge im Jahrgang 2023 (`namen.tsv`, Spalte `erwartet_dort` ist der allein aus
der Amtsgröße erwartete Anteil):

| Name | Nennungen | stärkstes Standesamt | Anteil dort | allein nach Amtsgröße erwartet |
| --- | ---: | --- | ---: | ---: |
| Ali | 175 | Mitte | 22,9 % | 13,3 % |
| Charlotte | 285 | Charlottenburg-Wilmersdorf | 24,6 % | 15,3 % |
| Adam | 228 | Mitte | 19,3 % | 13,3 % |
| Sophie | 330 | Tempelhof-Schöneberg | 17,0 % | 19,4 % |

Auch hier gilt § 2a: „Charlotte in Charlottenburg“ ist eine Aussage über die Geburtsklinik und
über die Familien, die dort entbinden — nicht darüber, wo Charlotte aufwächst.

### Die Zensur wächst mit sinkenden Geburtenzahlen

| Jahrgang | sichtbar | nur berlinweit | nur als Zahl | gesamt | sichtbar |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 2017 | 42 449 | 13 273 | 12 497 | 68 219 | 62,2 % |
| 2018 | 42 615 | 13 508 | 12 305 | 68 428 | 62,3 % |
| 2019 | 40 863 | 12 994 | 12 375 | 66 232 | 61,7 % |
| 2020 | 39 621 | 13 331 | 12 295 | 65 247 | 60,7 % |
| 2021 | 39 085 | 13 359 | 12 368 | 64 812 | 60,3 % |
| 2022 | 35 675 | 12 709 | 12 495 | 60 879 | 58,6 % |
| 2023 | 31 812 | 12 117 | 11 976 | 55 905 | **56,9 %** |

Die zurückgehaltene Masse bleibt fast konstant (rund 25 000 Nennungen pro Jahr), während die
Gesamtzahl fällt. Der auf Bezirksebene sichtbare Anteil sinkt dadurch in sieben Jahren von
62,2 % auf 56,9 %. **Der Bezirksdetailgrad dieser Veröffentlichung verschlechtert sich von Jahr
zu Jahr**, ohne dass sich an der Veröffentlichungspraxis etwas geändert hätte — die Geburtenzahl
fällt, und damit fallen immer mehr Zellen unter die Schwelle.

### Die vier Lesarten — und warum man die Zensur nicht wegrechnen kann

| Szenario | ergänzt | Namen | `vorjahresprofil` | Gewinn | `fremdprofil` (Gegenprobe) | Gewinn |
| --- | ---: | ---: | --- | ---: | --- | ---: |
| `IGNORIEREN` | 0 | 383 | RECOVERABLE | 1,11e-2 | **ABSENT_AT_ADEQUATE_POWER** | −7,5e-5 |
| `PROPORTIONAL` | 12 034 | 479 | RECOVERABLE | 7,6e-3 | RECOVERABLE | 2,8e-4 |
| `KLEINSTE` | 12 034 | 479 | RECOVERABLE | 6,6e-2 | RECOVERABLE | 3,5e-2 |
| `GROESSTE` | 12 034 | 479 | RECOVERABLE | 1,1e-2 | RECOVERABLE | 3,0e-3 |

Der Haupteffekt überlebt jede Lesart — soweit die gute Nachricht. Entscheidend ist aber die
letzte Spalte: **unter jeder Lesart, die die entfernten Zellen auffüllt, wird die Gegenprobe
nachweisbar.** Unter `KLEINSTE` erreicht das Profil eines *fremden* Namens einen
Vorhersagegewinn von 3,5e-2 — mehr als der echte Effekt in der veröffentlichten Lesart.

Der Mechanismus ist nachvollziehbar: die entfernte Masse darf nur dorthin, wo ein Name fehlt, und
sie füllt damit systematisch genau die Lücken jedes Profils. Alle Namen werden einander dadurch
ähnlicher — und sobald alle Profile ähnlich sind, sagt jedes beliebige Profil jedes andere
vorher. Ohne Gegenprobe wäre dieser Artefakt nicht von einem Befund zu unterscheiden; er fällt
mit 3,5e-2 sogar deutlich größer aus als das, was man messen wollte.

> **Befund für die herausgebende Stelle:** Die Unterdrückung bei `anzahl ≤ 1` lässt sich nicht
> durch Imputation reparieren, auch nicht durch eine „neutrale“. Was hilft, ist die Angabe, die
> heute fehlt: je Standesamt und Jahrgang die **Zahl der entfernten Zellen** (nicht nur die
> berlinweite Summe). Damit ließe sich die Unsicherheit beziffern, statt sie, wie hier, nur zu
> umklammern.

**Eine Einschränkung der Szenarien selbst**, offen gesagt: unterdrückt wird je *Namensstelle*,
dieser Use Case zählt aber über die Stellen hinweg (§ 2c). Ein Name, der in allen zwölf Ämtern an
erster Stelle sichtbar ist, kann an zweiter Stelle trotzdem unterdrückt worden sein. Da die
Szenarien die ergänzte Masse nur in Ämter legen, aus denen der Name *in Summe* fehlt, bleiben im
Jahrgang 2023 **83 Nennungen** übrig, für die kein Amt in Frage kommt; sie werden als
`nicht_platzierbar` ausgewiesen statt irgendwohin verteilt. Das ist eine Folge der Aggregation
über die Stellen und kein Widerspruch in den Daten.
