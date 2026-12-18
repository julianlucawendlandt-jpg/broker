# Use Case 5 — „Das Altersprofil eines Planungsraums — und ein Katalogverweis, der ins Leere führt“

Dieser Use Case hat zwei Hälften, die zusammengehören.

Die erste ist **Datenfeedback**: Der Katalogeintrag, den Berlin und der Bund für die
Einwohnerdaten der LOR-Planungsräume führen, verweist auf eine CSV-Datei, die es unter dieser
Adresse nicht gibt. Der Verweis ist nicht tot im Sinne von 404 — er antwortet mit **HTTP 200 und
der Startseite des Amtes**, 74 360 Bytes HTML. Ein Katalog-Harvester sieht einen lebenden Link,
eine Leserin bekommt eine Webseite. Der Lauf misst das selbst und schreibt es als Tabelle.

Die zweite ist die Analyse, die auf der Datei läuft, die das Amt an anderer Stelle doch
ausliefert: Das Amt veröffentlicht **dieselben Menschen zweimal** über die Altersachse — in 32
feinen und in 9 groben Klassen. Damit lässt sich die Frage, die dieses Framework beantworten
kann, präzise stellen: *Trägt die feinere Veröffentlichung Information über einen Ort, die die
gröbere nicht schon enthält — und wie weit reicht die Ähnlichkeit eines Ortes mit seiner
Umgebung?*

---

## 1. Datenquelle

| | |
| --- | --- |
| Datensatz | [Einwohnerinnen und Einwohner in Berlin in LOR-Planungsräumen am 31.12.2025](https://daten.berlin.de/datensaetze/einwohnerinnen-und-einwohner-in-berlin-in-lor-planungsraumen-am-31-12-2025) |
| Herausgeber | Amt für Statistik Berlin-Brandenburg |
| Lizenz | Creative Commons Namensnennung (CC BY; der Katalog nennt keine Version) |
| Katalogisierte Datei | `https://www.statistik-berlin-brandenburg.de/opendata/EWR_L21_202512E_Matrix.csv` — **liefert HTML** |
| Tatsächlich gelesen | `https://download.statistik-berlin-brandenburg.de/c9771e49e9b212b3/f6a9c1df6163/EWR_L21_202512E_Matrix.csv` |
| Umfang | 542 Zeilen (ein Planungsraum je Zeile), 117 296 Bytes |
| Datensatzbeschreibung | [`Beschreibung_EWR_Datenpool_202311.pdf`](https://www.statistik-berlin-brandenburg.de/opendata/Beschreibung_EWR_Datenpool_202311.pdf) |

Quellenvermerk, wie er in jedem Bericht steht:

> Einwohnerinnen und Einwohner in Berlin in LOR-Planungsräumen am 31.12.2025: Amt für Statistik
> Berlin-Brandenburg, Creative Commons Namensnennung (CC BY); Daten unverändert übernommen und je
> Planungsraum zu Altersprofilen zusammengefasst.

---

## 2. Der Befund zum Katalogverweis

`verfuegbarkeit.tsv` enthält, was jeder der beiden Verweise beim Lauf geantwortet hat:

| url | status | content_type | liefert |
| --- | ---: | --- | --- |
| `…/opendata/EWR_L21_202512E_Matrix.csv` | 200 | `text/html` | **HTML** |
| `…/c9771e49e9b212b3/f6a9c1df6163/EWR_L21_202512E_Matrix.csv` | 200 | `text/csv` | CSV |

Drei Dinge machen den Befund belastbar:

1. **Beide Kataloge nennen dieselbe Adresse.** Die CKAN-API von
   [daten.berlin.de](https://datenregister.berlin.de/api/3/action/package_show?id=einwohnerinnen-und-einwohner-in-berlin-in-lor-planungsraumen-am-31-12-2025)
   und die von [GovData](https://www.govdata.de/ckan/api/3/action/package_search) führen beide
   zweimal dieselbe CSV-Ressource unter `www.statistik-berlin-brandenburg.de/opendata/…`.
2. **Es ist kein Einzelfall dieses Jahrgangs.** Die älteren Katalogeinträge nennen dieselbe
   Adressform ohne `L21` (`EWR<jjjjmm>E_Matrix.csv`). Abgerufen wurden die Stichtage 201412,
   201612, 201912, 202012, 202212, 202312 und 202412: siebenmal HTTP 200, siebenmal `text/html`,
   jedes Mal dieselbe Startseite (rund 74 KB). Das Verzeichnis `…/opendata/` selbst antwortet mit
   404.
3. **Der Arbeitsweg ist nicht ableitbar.** Die funktionierende Adresse liegt auf dem
   Download-Server des Amtes unter zwei Hashes, die zum einzelnen Asset gehören; dieselben Hashes
   mit einem anderen Dateinamen antworten mit **403**. Deshalb steht in `sources.DIRECT` genau ein
   gemessener Eintrag je Stichtag und kein Muster.

Für jeden Stichtag ohne gemessenen Direktlink bricht der Lauf nicht ab, sondern sagt, was zu tun
ist: Datei von Hand holen, unter dem genannten Namen in den Cache legen — `Cache.adopt` nimmt sie
von dort auf, und die Herkunft wird als „manuell abgelegt“ protokolliert.

> Nebenbefund, unabhängig bestätigt: Ein fremdes Open-Data-Projekt
> ([`ohexel/berliner-wetter`](https://github.com/ohexel/berliner-wetter/blob/main/docs/data-sources.md))
> beschreibt denselben Sachverhalt mit denselben zwei Adressen und löst ihn ebenso — mit einer
> fest eingetragenen Direktadresse. Der Verweis ist also nicht an einem Tag oder an einem Client
> kaputt.

---

## 3. Was die Datei enthält

Eine Zeile je Planungsraum, mit dem LOR-Schlüssel (`RAUMID`, acht Ziffern), seiner Lage in der
Hierarchie (`BEZ`, `PGR`, `BZR`, `PLR`) und den Einwohnern **zweimal** über die Altersachse:

* 32 **feine** Klassen, `E_E00_01` … `E_E95_110`, jeweils „`lo` bis unter `hi`“;
* 9 **grobe** Klassen, `E_EU1` … `E_E80U110`, die dieselbe Achse überdecken;
* dazu die Gesamtzahl `E_E` und die Aufteilung `E_EM` / `E_EW`.

Keine dieser Einteilungen ist im Code fest verdrahtet. `sources.parse_bands` liest beide aus der
Kopfzeile, prüft, dass sie die Achse lückenlos und überschneidungsfrei von 0 an überdecken, und
`sources.coarse_index` bestimmt für jede feine Klasse die grobe, die sie enthält. Ein Jahrgang mit
anderen Klassen wird gelesen, wie er ist; ein Jahrgang mit einer Lücke wird abgelehnt, statt falsch
summiert zu werden.

### Die Datei wird gegen sich selbst geprüft, nicht geglaubt

`pruefsummen.tsv` prüft je Zeile vier veröffentlichte Identitäten:

| Prüfung | Inhalt |
| --- | --- |
| `feine_klassen_gegen_summe` | Summe der 32 feinen Klassen = `E_E` |
| `grobe_klassen_gegen_summe` | Summe der 9 groben Klassen = `E_E` |
| `geschlechter_gegen_summe` | `E_EM` + `E_EW` = `E_E` |
| `grobe_gegen_feine_klassen` | jede grobe Klasse = Summe ihrer feinen Klassen |

Am Stichtag 31.12.2025 ist **keine** dieser Identitäten verletzt: 540 Zeilen × 4 Prüfungen, 0
Abweichungen. Das ist ein Ergebnis und keine Selbstverständlichkeit — die grobe Einteilung ist eine
Aggregation derselben Zahlen und könnte ihnen widersprechen.

### Zwei Räume ohne Zahlen

Zwei Planungsräume sind mit `NA` in **jeder** Zählspalte veröffentlicht: `03400831` (Pankow) und
`06200418` (Steglitz-Zehlendorf). Sie werden als zurückgehalten gezählt und namentlich genannt. Sie
werden **nicht** mit Null gefüllt (das wäre die Behauptung, dort wohne niemand) und nicht mit einem
Mittelwert (das wäre eine Behauptung, die diese Datei nicht trägt).

---

## 4. Abbildung auf das Framework

| Framework | Hier | Begründung |
| --- | --- | --- |
| Unit | ein **Planungsraum** (`RAEUME`) bzw. eine **Bezirksregion** (`REGIONEN`) | die kleinste bzw. die nächstgrößere veröffentlichte Raumeinheit |
| Position (L = 32) | eine feine Altersklasse, in aufsteigender Ordnung | die Achse ist geordnet und ungleich breit (1 bis 92 Jahre) |
| Gruppe | der **Bezirk** | zurückgehaltene Evidenz = Bezirke, die die Anpassung nie gesehen hat |
| Zählung `y` | eine mit Hauptwohnsitz gemeldete Person | |
| Replikat | siehe unten | hängt vom Design ab |
| Baseline-Kovariate | `grobe_altersklasse` (kategorial, 9 Stufen) | die zweite Einteilung **derselben** Menschen, die das Amt selbst veröffentlicht |
| Hypothesen | `bandbreite`, `nachbarprofil`, `fremdprofil`, `fremdprofil_im_bezirk` | Eigenschaften einer **Altersklasse eines Ortes** |
| Schichten | keine | |

### Warum die Baseline die grobe Klasse ist

Die naheliegende Baseline — das städtische Altersprofil über alle 32 Positionen — wäre eine
kategoriale Kovariate mit so vielen Stufen wie die Achse Positionen hat. Sie sättigt das Modell:
Sie kann jedes Profil nachbilden, und es bleibt nichts zu erklären übrig. Dieselbe Erfahrung steht
in Use Case 4 hinter den groben Tagesabschnitten.

Die grobe Altersklasse ist die ehrlichere Baseline und zugleich die interessantere: Sie ist keine
Erfindung dieses Codes, sondern die Einteilung, die das Amt **neben** der feinen veröffentlicht.
Was eine Hypothese darüber hinaus erklärt, ist genau das, was die feinere Veröffentlichung wert
ist.

### Die vier Hypothesen

* **`bandbreite`** — der Logarithmus der Klassenbreite in Lebensjahren. In jeder Einheit dasselbe
  Array, deshalb `POSITIONS` als Nullhypothese: Enthalten breitere Klassen innerhalb einer groben
  Klasse schlicht proportional mehr Menschen? Wenn das alles ist, was die feinen Klassen sagen,
  sind sie die groben, über die Breite verteilt.
* **`nachbarprofil`** — das Altersprofil der **Nachbarn** unter demselben übergeordneten Raum
  (geglättet, logarithmiert, ohne die Einheit selbst). Nullhypothese `UNITS`: Das Vertauschen
  ganzer Arrays zwischen Einheiten zerstört genau die Zuordnung zwischen einem Ort und seiner
  Umgebung — ein vertauschtes Array sagt weiterhin „so sieht Berlin aus“.
* **`fremdprofil`** — die Gegenprobe: dasselbe Nachbarprofil, aber von einer Einheit aus einem
  **anderen Bezirk** mit fast gleicher Einwohnerzahl. Gleiche Form, gleicher Maßstab, gleiches
  Zählrauschen; zerstört ist nur die Zugehörigkeit.
* **`fremdprofil_im_bezirk`** — die zweite Gegenprobe, und die, die die erste erst ehrlich macht.

### Die Gegenprobe, die den offenen Einwand beantwortet

Die Nachbarn einer Einheit liegen in ihrem eigenen Bezirk. Unter `evidence = GROUPS` wird das
Merkmal eines zurückgehaltenen Planungsraums also aus Zahlen **dieses zurückgehaltenen Bezirks**
gebildet: Zurückgehalten ist die *Beziehung*, nicht das Material, aus dem das Merkmal besteht. Das
ist bei räumlichen Merkmalen unvermeidlich und muss benannt werden.

`fremdprofil_im_bezirk` behält diese Eigenschaft und zerstört nur die Zuordnung: Es ist das
Nachbarprofil einer **anderen** Einheit desselben Bezirks. Was `nachbarprofil` darüber hinaus
erklärt, kann nicht daran liegen, dass Zahlen aus der zurückgehaltenen Gruppe eingehen — es liegt
an der Zuordnung zwischen Ort und Umgebung.

### Zwei Designs

* **`RAEUME`** — eine Einheit ist ein Planungsraum, ein Replikat, Gruppe ist der Bezirk
  (`evidence = GROUPS`). Die Vorhersagetiefe (T6) und die Entwurfsaufgabe (T11) sind damit
  `NOT_APPLICABLE`, die Auflösungskurve (T8) hat kein Replikatpaar.
* **`REGIONEN`** — eine Einheit ist eine Bezirksregion; ihre Planungsräume werden nach Größe
  sortiert und abwechselnd auf zwei Hälften verteilt, die als zwei Messungen derselben Region
  gelten. Nur dieses Design hat ein Replikatpaar, also Streuung (T3) und Auflösung (T8).

Was die Streuung in diesem Design bedeutet, muss klar gesagt werden: Die beiden Hälften sind
**unabhängig** in dem Sinn, der für die Streuungsaufgabe zählt — keine Person ist in beiden
gezählt. Zwei Wiederholungen derselben Messung sind sie nicht. Die gemessene Überstreuung ist
deshalb kein Messrauschen, sondern die **Heterogenität innerhalb einer Bezirksregion**: das Maß, in
dem ihre Planungsräume über den Altersaufbau uneins sind. Der Bericht schreibt genau das dazu.

---

## 5. Die Ablation — wie weit die Ähnlichkeit reicht

`nachbarschaft.tsv` wiederholt die ganze Analyse mit der Umgebung auf je einer Ebene der
LOR-Hierarchie: **Bezirksregion** (6 Ziffern), **Prognoseraum** (4), **Bezirk** (2). Zählungen,
Einheiten und Baseline bleiben gleich; nur die Definition von „Nachbar“ ändert sich.

Die Frage ist nicht, ob Altersprofile ihrer Umgebung ähneln — das tun sie. Die Frage ist, **wie
weit** diese Ähnlichkeit trägt. Ein Befund, der aus der Bezirksregion nachweisbar ist und auf
Bezirksebene verschwindet, sagt: Die Nachbarschaft ist klein, und eine Auswertung, die Altersdaten
über ganze Bezirke mittelt, mittelt sie weg.

---

## 6. Was bewusst weggelassen oder offengelegt wird

* **Keine Zeitreihe.** Es wird genau ein Stichtag ausgewertet, weil genau für einen eine Datei
  erreichbar ist. Mehrere Stichtage würden echte Replikate liefern (und damit Streuung und
  Auflösung ohne den Hilfskonstrukt-Charakter der Regionshälften); die Datei dafür liefert der
  Katalog nicht aus. Das ist eine Folge des Befunds aus § 2, keine Entwurfsentscheidung.
* **Keine Migrations- oder Staatsangehörigkeitsmerkmale.** Das Amt veröffentlicht dafür eigene
  Matrizen (`…A_Matrix.csv`, Herkunftsgebiete). Für sie ist keine funktionierende Direktadresse
  gemessen; sie werden deshalb nicht verarbeitet, statt mit einer geratenen Adresse zu arbeiten.
* **Keine Geometrie.** Nachbarschaft ist hier die LOR-Hierarchie, nicht die gemeinsame Grenze. Die
  Hierarchie steht in der Datei selbst; Geometrien kämen aus einer zweiten Quelle und wären eine
  zweite Fehlerquelle.
* **Die Räume ohne Zahlen bleiben leer** (§ 3) und die Räume unter der Mindestgröße werden gezählt
  und genannt, nicht stillschweigend entfernt.
* **Die Hierarchie-Nachbarschaft nutzt Material der zurückgehaltenen Gruppe** (§ 4). Dafür gibt es
  die zweite Gegenprobe, und der Bericht nennt den Punkt.

---

## 7. Laufzeit und Ausgabedateien

```
python -m uc5_einwohner.run --out out/uc5_einwohner
```

| Datei | Inhalt |
| --- | --- |
| `verfuegbarkeit.tsv` | je geprüftem Verweis: Status, Content-Type, was er liefert, Befund |
| `pruefsummen.tsv` | je veröffentlichter Identität: wie viele Planungsräume sie verletzen |
| `altersprofil.tsv` | je Altersklasse: Grenzen, Breite, grobe Klasse, Einwohner, Anteil, Einwohner je Lebensjahr |
| `verdicts.tsv` | je Hypothese: Verdict, Ampel, Vorhersagegewinn, p, Holm-p, Trennschärfe (Entwurf `RAEUME`) |
| `verdicts_regionen.tsv` | dieselben Hypothesen im Entwurf `REGIONEN` |
| `tasks.tsv` | je Entwurf, Pass und Kernaufgabe: gelaufen, übersprungen (mit Grund) oder gescheitert |
| `beweglichkeit.tsv` | alle drei Beweglichkeiten und die für den Test maßgebliche |
| `streuung.tsv` | β mit Konfidenzintervall, aus dem Vergleich der Regionshälften |
| `aufloesung.tsv` | Übereinstimmung der beiden Hälften je Klassenbreite |
| `nachbarschaft.tsv` | je Hierarchieebene: Verdict und Vorhersagegewinn jeder Hypothese |
| `provenance.json` | die geladenen Dateien mit SHA-256, alle Einstellungen, Kern-Hashes |
| `bericht.txt` | dieselben Befunde in deutschen Sätzen, Ampel mit Symbol **und** Text |

---

## 8. Ergebnis eines vollständigen Laufs (Stichtag 31.12.2025)

```
python -m uc5_einwohner.run
```

945 Sekunden, Voreinstellungen unverändert. **3.913.644 Einwohnerinnen und Einwohner in 540
Planungsräumen**, 32 feine und 9 grobe Altersklassen; `RAEUME` prüft 537 Planungsräume aus
12 Bezirken, `REGIONEN` 135 Bezirksregionen (3.838.924 Einwohner). Alle 540 veröffentlichten
Zeilen bestehen alle vier Prüfsummen.

### Dieselbe Frage, zwei zurückgehaltene Mengen

Die p-Werte sind die Holm-korrigierten.

| Hypothese | `RAEUME` (zurückgehaltene Bezirke) | `REGIONEN` (zwei Hälften je Region) |
| --- | --- | --- |
| `nachbarprofil` | **++ nachweisbar** (+0,0880 nats/Zählung, p = 0,015, Trennschärfe 1,00) | **++ nachweisbar** (+0,0876, p = 0,015, 1,00) |
| `bandbreite` | **++ nachweisbar** (+0,0215, p = 0,005, 1,00) | **++ nachweisbar** (+0,0215, p = 0,005, 1,00) |
| `fremdprofil` (Gegenprobe, anderer Bezirk) | ++ nachweisbar (+0,0438, p = 0,050, 1,00) | **–– sicher nicht vorhanden** (+0,0448, p = 0,49, 1,00) |
| `fremdprofil_im_bezirk` (Gegenprobe, gleicher Bezirk) | **–– sicher nicht vorhanden** (+0,0630, p = 0,76, 1,00) | **––** (+0,0705, p = 0,16, 1,00) |

**Der Vorhersagegewinn allein ist wertlos.** Das ist der methodische Kern dieses Laufs und an den
beiden Gegenproben direkt ablesbar: `fremdprofil_im_bezirk` sagt zurückgehaltene Zählungen
**besser** vorher als `fremdprofil` (+0,063 gegen +0,044) — und ist trotzdem das klarere Nein
(p = 0,76 gegen 0,05). Beide Zahlen messen Verschiedenes. Der Gewinn sagt, wie gut sich mit dem
Merkmal vorhersagen lässt; der Zufallstest sagt, ob dafür die **Zuordnung** zur jeweiligen
Einheit nötig war. Ein Nachbarprofil irgendeines Ortes desselben Bezirks sagt viel über Berlin
und nichts über *diesen* Ort: Vertauscht man die Arrays, ändert sich nichts.

Wer nur den Gewinn zeigt — und das tut jede Karte, jedes Modellgütemaß, jedes Dashboard —, hält
`fremdprofil_im_bezirk` für den zweitbesten Befund des Laufs.

**Die Gegenprobe ist kein sauberer Nullpunkt, und das steht hier.** `fremdprofil` liegt im
Entwurf `RAEUME` mit p = 0,050 exakt auf der Schwelle und ist im Entwurf `REGIONEN` mit p = 0,49
klar nicht nachweisbar. Die Erklärung liegt in der Bauform: Die Partner werden nach
Einwohnerzahl gepaart, und die Einwohnerzahl hängt selbst mit dem Altersaufbau zusammen (große
Neubaugebiete sind jünger). Ein Rest Zuordnung bleibt also in der Gegenprobe. Der Beleg für
`nachbarprofil` ist deshalb nicht „die Gegenprobe ist null“, sondern der **Abstand**: doppelter
Gewinn, p = 0,015 statt 0,050, und in beiden Entwürfen dasselbe Ergebnis statt in einem von
zweien.

### Die Ablation — wie weit die Ähnlichkeit reicht

| Nachbarschaft ist … | `nachbarprofil` | Gewinn | p |
| --- | --- | ---: | ---: |
| die **Bezirksregion** (6 Ziffern, 143 davon in Berlin) | **++ nachweisbar** | +0,0880 | 0,005 |
| der **Prognoseraum** (4 Ziffern, 58 davon) | **++ nachweisbar** | +0,0901 | 0,005 |
| der **Bezirk** (2 Ziffern, 12 davon) | **–– sicher nicht vorhanden** | +0,0798 | 1,00 |

Das ist der Befund, für den dieser Use Case gebaut ist — und er ist in beide Richtungen
belastbar: Auf den beiden unteren Ebenen ist die Ähnlichkeit zwischen einem Planungsraum und
seiner Umgebung nachweisbar, auf Bezirksebene ist sie es **nicht**, bei voller Trennschärfe. Der
Vorhersagegewinn bleibt dabei fast gleich (+0,080), nur der Zufallstest kippt: Auf Bezirksebene
ist das „Nachbarprofil“ für alle Räume eines Bezirks praktisch dasselbe Array; es ist dann keine
Eigenschaft des Ortes mehr, sondern eine des Bezirks, und das Vertauschen innerhalb eines Bezirks
kostet nichts.

Praktisch heißt das: Eine Auswertung, die Altersdaten über ganze Bezirke mittelt, mittelt genau
das weg, was an ihnen kleinräumig ist. Die Grenze liegt zwischen Prognoseraum und Bezirk, und sie
ist gemessen, nicht geschätzt.

### Die Konstanten, die nur der Regionsentwurf hergibt

* **Streuung zwischen den beiden Hälften einer Bezirksregion:** β = 1.135 (95 %: 897 … 1.429, 135
  Paare), **multinomial kompatibel: FALSE**. Die Planungsräume einer Bezirksregion sind über
  ihren Altersaufbau nachweislich uneins — deutlich stärker, als reiner Zählzufall erklärt. Das
  ist kein Messfehler (§ 4): Keine Person ist in beiden Hälften gezählt. Es ist die
  Heterogenität innerhalb der Region, und sie ist der quantitative Grund dafür, dass die
  Bezirksregion als Analyseeinheit nicht ausreicht.
* **Auflösung der Altersachse: 0,88 bei Klassenbreite 1 — wirksame Breite 1.** Das ist der
  Gegensatz zu jedem anderen Use Case dieses Ordners: Bei Unfallstunden, Diebstahlszeiten und
  Vornamen erreicht **keine** Rasterbreite die geforderten 50 % Übereinstimmung. Hier liegt sie
  bei 88 %, und selbst bei einem Zehntel der Zähltiefe noch bei 79 %. Mit 3,9 Millionen
  Zählungen auf 32 Positionen ist das Altersprofil eines Ortes in voller Feinheit
  reproduzierbar — die feine Einteilung ist also keine Scheingenauigkeit.

### Was daraus folgt

**1. Die feine Alterseinteilung trägt mehr als die grobe — aber ein Teil davon ist Arithmetik.**
`bandbreite` ist mit +0,0215 nachweisbar: Innerhalb einer groben Klasse enthalten breitere feine
Klassen proportional mehr Menschen. Dieser Teil der feinen Veröffentlichung ließe sich aus der
groben plus den Klassengrenzen rekonstruieren. Was `nachbarprofil` darüber hinaus zeigt
(+0,0880, das Vierfache), ist echte Ortsinformation.

**2. Das Altersprofil eines Ortes ist kleinräumig und reproduzierbar zugleich.** Beides zusammen
— nachweisbare Ähnlichkeit bis zum Prognoseraum, 88 % Übereinstimmung zwischen zwei Hälften
derselben Region, und zugleich β = 1.135 Überstreuung zwischen diesen Hälften — heißt: Die Daten
tragen kleinräumige Aussagen, aber nur auf der Ebene, auf der sie veröffentlicht sind. Der
Planungsraum ist nicht zu fein gewählt.

**3. Der Katalogverweis bleibt der teuerste Befund.** Jede dieser Aussagen hängt an einer Datei,
die über die katalogisierte Adresse nicht zu bekommen ist (§ 2). Ein Verweis, der mit HTTP 200
und einer Webseite antwortet, ist für eine automatisierte Auswertung schlechter als ein 404: Er
sieht gesund aus. Die Abhilfe ist klein — die Katalogressource auf die Adresse zeigen lassen, die
die Datei ausliefert.
