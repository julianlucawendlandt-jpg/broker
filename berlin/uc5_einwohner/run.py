"""Run use case 5 end to end and write its results.

    python -m uc5_einwohner.run --out out/uc5_einwohner

What it does, in order, and what each step writes:

1. measures what the catalogued link serves and reads the file -> verfuegbarkeit.tsv,
   that the agency's download host serves instead               pruefsummen.tsv,
                                                                altersprofil.tsv
2. tests the hypotheses on held-out districts (`RAEUME`)       -> verdicts.tsv, tasks.tsv,
                                                                beweglichkeit.tsv
3. tests the same hypotheses on the two halves of every
   Bezirksregion (`REGIONEN`), which is the only design here
   with a replicate pair                                       -> verdicts_regionen.tsv,
                                                                streuung.tsv, aufloesung.tsv
4. repeats the analysis with the neighbourhood read at one
   level of the LOR hierarchy after another                    -> nachbarschaft.tsv
5. writes the provenance and the findings as German sentences  -> provenance.json, bericht.txt

Step 1 is the data feedback: it reports, with status and content type, that the resource URL in
both catalogues answers with a web page. Step 4 is the analysis this use case is for: how far up
the hierarchy the resemblance between a place and its surroundings still carries.
"""
from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from pathlib import Path

from berlinlib import numbers_de, report, verdicts
from berlinlib.cache import Cache
from berlinlib.errors import BerlinError
from berlinlib.leverage import USABLE

from . import analysis, dataset, features, sources

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "cache"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out" / "uc5_einwohner"

#: What the framework's words mean in this use case, added to the shared glossary.
GLOSSARY = (
    ("Einheit hier: ein Planungsraum (RAEUME) bzw. eine Bezirksregion, deren Planungsräume in "
     "zwei Hälften geteilt sind (REGIONEN)"),
    "Position hier: eine der 32 feinen Altersklassen, von 0 bis unter 1 bis 95 bis unter 110",
    ("Grobe Altersklasse: die zweite, neunteilige Einteilung derselben Menschen, die das Amt "
     "selbst veröffentlicht – sie ist die Grundlage, die jede Hypothese schlagen muss"),
    ("Nachbarprofil: das Altersprofil der übrigen Einheiten unter demselben übergeordneten Raum "
     "(Bezirksregion, Prognoseraum oder Bezirk), ohne die Einheit selbst"),
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uc5_einwohner", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--period", default=sources.PERIOD,
                        help="reference date as the file names it, e.g. 202512 (default: 202512)")
    parser.add_argument("--districts", nargs="*", default=None,
                        help="districts to read (default: all twelve)")
    parser.add_argument("--hypotheses", nargs="+", default=list(features.ALL_HYPOTHESES),
                        choices=list(features.ALL_HYPOTHESES),
                        help="which hypotheses to test")
    parser.add_argument("--levels", type=int, nargs="+", default=list(dataset.LEVELS),
                        choices=list(dataset.LEVELS),
                        help="the hierarchy levels the neighbourhood curve compares "
                             "(8 digits are a Planungsraum, 6 a Bezirksregion, 4 a "
                             "Prognoseraum, 2 a Bezirk)")
    parser.add_argument("--skip-levels", action="store_true",
                        help="do not repeat the analysis at the other hierarchy levels")
    parser.add_argument("--skip-regions-design", action="store_true",
                        help="do not run the REGIONEN design (and with it no dispersion and no "
                             "resolution)")
    parser.add_argument("--skip-links", action="store_true",
                        help="do not measure what the catalogued link serves")
    parser.add_argument("--power-target", type=float, default=0.8)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--n-perm", type=int, default=analysis.DEFAULTS["n_perm"])
    parser.add_argument("--n-sim", type=int, default=analysis.DEFAULTS["n_sim"])
    parser.add_argument("--n-folds", type=int, default=analysis.DEFAULTS["n_folds"])
    parser.add_argument("--min-total", type=int, default=analysis.DEFAULTS["min_total"],
                        help="fewest residents a unit must hold (default: 100)")
    parser.add_argument("--seed", type=int, default=analysis.DEFAULTS["seed"])
    parser.add_argument("--quick", action="store_true",
                        help="fewer permutations and simulations, with coarser p-values")
    parser.add_argument("--refresh", action="store_true", help="download the file again")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def _settings(args: argparse.Namespace) -> dict:
    base = dict(analysis.QUICK if args.quick else analysis.DEFAULTS)
    given = {"alpha": args.alpha, "power_target": args.power_target, "n_folds": args.n_folds,
             "min_total": args.min_total, "seed": args.seed}
    for name, value in (("n_perm", args.n_perm), ("n_sim", args.n_sim)):
        if value != analysis.DEFAULTS[name]:
            given[name] = value
    return {**base, **given}


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    cache = Cache(args.cache)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    settings = _settings(args)
    notes: list[str] = []

    def say(text: str) -> None:
        if not args.quiet:
            print(text, flush=True)

    started = time.time()
    say("1/5  Katalogverweis prüfen und Einwohnerdatei lesen ...")
    links = []
    if not args.skip_links:
        links = [sources.check_link(url) for url in sources.links_of(args.period)]
        for found in links:
            say(f"     {found.status} {found.content_type or '-'}  {found.serves}  {found.url}")
    read = sources.residents(cache, args.period, refresh=args.refresh)
    say("     " + read.summary())
    notes += list(read.notes)
    if read.consistent:
        notes.append(
            f"Alle {len(read.rooms)} veröffentlichten Zeilen sind in sich stimmig: feine "
            "Altersklassen, grobe Altersklassen und Geschlechter summieren sich jeweils auf die "
            "Einwohnerzahl, und die groben Klassen sind genau die Summe ihrer feinen")
    else:
        notes.append("Verletzte Prüfsummen: " + "; ".join(
            f"{name}: {len(rooms)} Planungsräume" for name, rooms in read.checks.items() if rooms))

    data, feature_set, built = analysis.prepare(
        read, design=dataset.RAEUME, districts=args.districts, min_total=args.min_total,
        wanted=args.hypotheses)
    say("     " + built.report.summary())
    notes += list(built.report.notes) + list(feature_set.notes)

    say("2/5  Hypothesen auf zurückgehaltenen Bezirken prüfen ...")
    result = analysis.analyse(data, list(feature_set.hypotheses),
                              baseline_for=feature_set.baseline_for, settings=settings)
    for name, verdict in sorted(result.verdicts.items()):
        say(f"     [{verdicts.light(verdict).symbol}] {name}: {verdict.label}")

    regions_result = regions_built = None
    dispersion = resolution_result = None
    if args.skip_regions_design:
        say("3/5  REGIONEN-Entwurf übersprungen (--skip-regions-design)")
    else:
        say("3/5  Dieselben Hypothesen auf den beiden Hälften jeder Bezirksregion prüfen ...")
        try:
            regions_data, regions_features, regions_built = analysis.prepare(
                read, design=dataset.REGIONEN, districts=args.districts,
                min_total=args.min_total, wanted=args.hypotheses)
        except BerlinError as error:
            notes.append(f"Der Vergleich der Regionshälften entfällt: {error}")
        else:
            say("     " + regions_built.report.summary())
            regions_result = analysis.analyse(
                regions_data, list(regions_features.hypotheses),
                baseline_for=regions_features.baseline_for,
                settings={**settings, "evidence": "REPLICATES"})
            dispersion = regions_result.dispersion()
            resolution_result = regions_result.resolution()
            notes += list(regions_built.report.notes)
            if dispersion is not None:
                say(f"     beta = {dispersion.beta:.4g} "
                    f"(multinomial kompatibel: {dispersion.multinomial_compatible})")

    steps: list[analysis.LevelStep] = []
    if args.skip_levels:
        say("4/5  Nachbarschaftskurve übersprungen (--skip-levels)")
    else:
        say("4/5  Dieselbe Analyse für jede Ebene der Nachbarschaft ...")

        def report_step(step: analysis.LevelStep) -> None:
            labels = ", ".join(f"{n}: {v.label}" for n, v in sorted(step.verdicts.items()))
            say(f"     {step.label} ({step.units} Einheiten): {labels}")

        steps = analysis.neighbourhood_curve(
            read, list(args.hypotheses), levels=args.levels, design=dataset.RAEUME,
            districts=args.districts, settings=settings, on_step=report_step)

    say("5/5  Ergebnisse schreiben ...")
    written = write_outputs(out, cache, args, read, links, feature_set, built, result,
                            regions_result, regions_built, dispersion, resolution_result, steps,
                            list(dict.fromkeys(notes)))
    say(f"     {len(written)} Dateien in {out}")
    say(f"fertig in {time.time() - started:.0f} s")
    return 0


def write_outputs(out: Path, cache: Cache, args: argparse.Namespace, read: sources.Reading,
                  links: Sequence[sources.LinkCheck], feature_set: features.FeatureSet,
                  built: dataset.AgePanel, result: analysis.AnalysisResult,
                  regions_result: analysis.AnalysisResult | None,
                  regions_built: dataset.AgePanel | None, dispersion: object,
                  resolution_result: object, steps: Sequence[analysis.LevelStep],
                  notes: Sequence[str]) -> list[Path]:
    """Every output file of one run."""
    names = list(feature_set.hypotheses)
    written = [
        report.write_table(out / "verdicts.tsv", report.VERDICT_HEADER,
                           report.verdict_rows(_merged(result), names)),
        report.write_table(out / "tasks.tsv", ("entwurf", "pass", *report.TASK_HEADER),
                           _task_rows(result, regions_result)),
        report.write_table(out / "beweglichkeit.tsv", report.LEVERAGE_HEADER,
                           report.leverage_rows(result.leverages)),
        report.write_table(out / "pruefsummen.tsv",
                           ("pruefung", "verletzt_von", "planungsraeume", "befund"),
                           _check_rows(read)),
        report.write_table(out / "altersprofil.tsv",
                           ("position", "altersklasse", "von", "bis", "jahre",
                            "grobe_altersklasse", "einwohner", "anteil", "je_lebensjahr"),
                           _profile_rows(read)),
    ]
    if links:
        written.append(report.write_table(out / "verfuegbarkeit.tsv", sources.LINK_HEADER,
                                          [found.as_row() for found in links]))
    if regions_result is not None:
        written.append(report.write_table(
            out / "verdicts_regionen.tsv", report.VERDICT_HEADER,
            report.verdict_rows(_merged(regions_result), names)))
    if dispersion is not None:
        written.append(report.write_table(
            out / "streuung.tsv", ("beta", "ci_lo", "ci_hi", "multinomial_kompatibel", "paare"),
            [[dispersion.beta, dispersion.ci[0], dispersion.ci[1],
              dispersion.multinomial_compatible, dispersion.pairs_used]]))
    if resolution_result is not None:
        written.append(report.write_table(
            out / "aufloesung.tsv", ("tiefenanteil", "binbreite", "uebereinstimmung", "ci_lo",
                                     "ci_hi", "wirksame_breite"),
            [[fraction, w, r, lo, hi, resolution_result.effective_width.get(fraction)]
             for fraction, curve in resolution_result.curves.items()
             for (w, r, lo, hi) in curve]))
    if steps:
        written.append(report.write_table(out / "nachbarschaft.tsv", analysis.LEVEL_HEADER,
                                          [row for s in steps for row in s.as_rows()]))
    written.append(report.write_json(out / "provenance.json", report.provenance(
        cache, use_case="uc5_einwohner", result=_merged(result),
        sources=sources.source_record(read),
        settings={**vars(args), "cache": str(args.cache), "out": str(args.out),
                  "passes": result.provenance(),
                  "passes_regionen": (regions_result.provenance()
                                      if regions_result is not None else None),
                  "lesen": read.as_dict(),
                  "aufbau": built.report.as_dict(),
                  "aufbau_regionen": (regions_built.report.as_dict()
                                      if regions_built is not None else None),
                  "merkmale": feature_set.as_dict(),
                  "verfuegbarkeit": [found.as_row() for found in links]},
        notes=list(notes))))
    written.append(report.write_text(out / "bericht.txt",
                                     _report_text(read, links, built, result, regions_result,
                                                  regions_built, dispersion, resolution_result,
                                                  steps, notes)))
    return written


def _check_rows(read: sources.Reading) -> list[list[object]]:
    """One row per published identity, with the rooms that violate it."""
    texts = {
        sources.CHECKS[0]: "Summe der feinen Altersklassen gegen die Einwohnerzahl",
        sources.CHECKS[1]: "Summe der groben Altersklassen gegen die Einwohnerzahl",
        sources.CHECKS[2]: "Männer plus Frauen gegen die Einwohnerzahl",
        sources.CHECKS[3]: "jede grobe Altersklasse gegen die Summe ihrer feinen Klassen",
    }
    return [[name, len(read.checks.get(name, ())), ", ".join(read.checks.get(name, ())[:10]),
             texts[name]] for name in sources.CHECKS]


def _profile_rows(read: sources.Reading) -> list[list[object]]:
    """Berlin's age profile over the published bands, per band and per year of life."""
    totals = [0] * len(read.fine)
    for room in read.rooms:
        for position, value in enumerate(room.fine):
            totals[position] += value
    everybody = sum(totals) or 1
    rows = []
    for position, band in enumerate(read.fine):
        coarse = read.coarse[read.index[position]]
        rows.append([position, band.column, band.lo, band.hi, band.width, coarse.label,
                     totals[position], totals[position] / everybody,
                     totals[position] / band.width])
    return rows


def _task_rows(result: analysis.AnalysisResult,
               regions_result: analysis.AnalysisResult | None) -> list[list[object]]:
    """Every planner node of both designs, with the design and the pass it ran in."""
    rows = []
    for design, outcome in ((dataset.RAEUME, result), (dataset.REGIONEN, regions_result)):
        if outcome is None:
            continue
        for step, _spec, res in outcome.results:
            rows += [[design, step.name, *row] for row in report.task_rows(res)]
    return rows


def _merged(result: analysis.AnalysisResult) -> object:
    """The passes' outcomes as one `ResultSet`, so the shared report writers can read them."""
    from core.types import FrozenMap, ResultSet
    outcomes: dict = {}
    provenance: dict = {"core_version": "", "dataset": "", "spec": ""}
    for _step, spec, res in result.results:
        outcomes.update(res.outcomes)
        provenance = {"core_version": res.provenance["core_version"],
                      "dataset": res.provenance["dataset"], "spec": spec.content_hash}
    return ResultSet(provenance=FrozenMap(provenance), outcomes=FrozenMap(outcomes))


def _gain(result: analysis.AnalysisResult, name: str) -> str:
    """One hypothesis' prediction gain, in the unit the core measures it in.

    It is nats per count, not a percentage: how much better a held-out count is predicted with
    the hypothesis than without it.
    """
    verdict = result.verdicts.get(name)
    if verdict is None:
        return "nicht geprüft"
    gain = verdict.evidence.get("g_rw")
    if gain is None:
        return "ohne Gewinn"
    return numbers_de.decimal(float(gain), 4) + " nats je Zählung"


def _report_text(read: sources.Reading, links: Sequence[sources.LinkCheck],
                 built: dataset.AgePanel, result: analysis.AnalysisResult,
                 regions_result: analysis.AnalysisResult | None,
                 regions_built: dataset.AgePanel | None, dispersion: object,
                 resolution_result: object, steps: Sequence[analysis.LevelStep],
                 notes: Sequence[str]) -> str:
    """The German report: what was measured, what came out, and what it does not say."""
    sections = [("Datenlage", _data_section(read, links, built, regions_built))]
    sections.append(("Was die feine Alterseinteilung hergibt", _finding_section(result)))
    if regions_result is not None:
        sections.append(("Dieselbe Frage, zwei Hälften derselben Region",
                         _regions_section(regions_result, dispersion, resolution_result)))
    if steps:
        sections.append(("Wie weit die Ähnlichkeit reicht", _levels_section(steps)))
    sections.append(("Hinweise und Quellen", _notes_section(read, result, notes)))
    sections.append(("Begriffe", report.glossary_text(GLOSSARY)))
    return report.report_text(
        f"Altersprofile der Berliner Planungsräume, Stichtag "
        f"{sources.reference_date(read.period)}",
        _merged(result), list(result.verdicts), sections=sections)


def _data_section(read: sources.Reading, links: Sequence[sources.LinkCheck],
                  built: dataset.AgePanel, regions_built: dataset.AgePanel | None) -> str:
    lines = [
        (f"Gelesen wurden {numbers_de.thousands(read.residents)} Einwohnerinnen und Einwohner "
         f"in {len(read.rooms)} Planungsräumen, verteilt auf {len(read.fine)} feine "
         f"Altersklassen; dieselben Menschen sind zusätzlich in {len(read.coarse)} groben "
         "Klassen veröffentlicht."),
        (f"Der Entwurf RAEUME prüft {built.report.units} Planungsräume aus "
         f"{built.report.districts_used} Bezirken."),
    ]
    if regions_built is not None:
        lines.append(
            f"Der Entwurf REGIONEN prüft {regions_built.report.units} Bezirksregionen, deren "
            "Planungsräume in zwei Hälften geteilt sind.")
    for found in links:
        lines.append(f"Der Verweis {found.url} antwortet mit {found.status} "
                     f"({found.content_type or 'ohne Content-Type'}) und liefert "
                     f"{found.serves}: {found.detail}.")
    return "\n".join(lines)


def _finding_section(result: analysis.AnalysisResult) -> str:
    lines = [
        ("Jede Hypothese musste die grobe Altersklasse schlagen – die zweite Einteilung "
         "derselben Menschen, die das Amt selbst veröffentlicht. Der Vorhersagegewinn sagt, "
         "wie viel die feinere Angabe darüber hinaus trägt:"),
    ]
    for name in sorted(result.verdicts):
        verdict = result.verdicts[name]
        lines.append(f"- {name}: {verdicts.light(verdict).label}, Vorhersagegewinn "
                     f"{_gain(result, name)}")
    lines.append(
        "Der Vergleich, auf den es ankommt, ist nachbarprofil gegen seine beiden Gegenproben: "
        "fremdprofil_im_bezirk stammt aus derselben zurückgehaltenen Gruppe, nur vom falschen "
        "Ort, und fremdprofil aus einem anderen Bezirk. Was nachbarprofil darüber hinaus "
        "erklärt, ist die Zuordnung zwischen einem Ort und seiner Umgebung.")
    return "\n".join(lines)


def _regions_section(regions_result: analysis.AnalysisResult, dispersion: object,
                     resolution_result: object) -> str:
    lines = [
        ("Dieselben Hypothesen, aber die Belege kommen aus der jeweils anderen Hälfte "
         "derselben Bezirksregion statt aus einem zurückgehaltenen Bezirk:"),
    ]
    for name in sorted(regions_result.verdicts):
        verdict = regions_result.verdicts[name]
        lines.append(f"- {name}: {verdicts.light(verdict).label}, Vorhersagegewinn "
                     f"{_gain(regions_result, name)}")
    if dispersion is not None:
        lines.append(
            f"Die Streuung zwischen den beiden Hälften ist beta = "
            f"{numbers_de.decimal(dispersion.beta, 1)} "                    # type: ignore[attr-defined]
            f"(Vertrauensbereich {numbers_de.decimal(dispersion.ci[0], 1)} "  # type: ignore[attr-defined]
            f"bis {numbers_de.decimal(dispersion.ci[1], 1)}, "               # type: ignore[attr-defined]
            f"{dispersion.pairs_used} Paare). "                             # type: ignore[attr-defined]
            "Weil keine Person in beiden Hälften gezählt ist, misst diese Zahl keine "
            "Messungenauigkeit, sondern wie stark die Planungsräume einer Bezirksregion in "
            "ihrem Altersaufbau voneinander abweichen.")
    if resolution_result is not None:
        lines.append(_resolution_text(resolution_result))
    return "\n".join(lines)


def _resolution_text(resolution_result: object) -> str:
    """How finely the age axis repeats between the two halves, in one sentence."""
    curves = resolution_result.curves                      # type: ignore[attr-defined]
    widths = resolution_result.effective_width             # type: ignore[attr-defined]
    full = max(curves) if curves else None
    rows = [row for row in curves.get(full, ()) if row[1] == row[1]]   # NaN is never equal
    if full is None or not rows:
        return "Die Auflösung der Altersachse ließ sich nicht bestimmen."
    best = max(rows, key=lambda row: row[1])
    width = widths.get(full)
    if width is None:
        return (f"Die beiden Hälften stimmen über die Lage der Zählungen höchstens zu "
                f"{numbers_de.decimal(best[1] * 100, 1)} % überein (Klassenbreite {best[0]}); "
                "keine Breite erreicht die geforderte Schwelle, es wird also keine wirksame "
                "Breite ausgewiesen.")
    return (f"Die beiden Hälften stimmen über die Lage der Zählungen zu "
            f"{numbers_de.decimal(best[1] * 100, 1)} % überein, und zwar schon bei "
            f"Klassenbreite {width}: Die Altersachse wiederholt sich in voller Feinheit, "
            "die feine Einteilung ist also keine Scheingenauigkeit.")


def _levels_section(steps: Sequence[analysis.LevelStep]) -> str:
    lines = ["Dieselbe Analyse, nur die Umgebung wird weiter gefasst:"]
    for step in steps:
        labels = ", ".join(f"{name}: {verdicts.light(v).symbol} "
                           f"{numbers_de.decimal(float(v.evidence.get('g_rw') or 0.0), 4)}"
                           for name, v in sorted(step.verdicts.items()))
        lines.append(f"- {step.label}: {labels}")
    lines.append(
        "Die Zahl hinter dem Zeichen ist der Vorhersagegewinn in nats je Zählung. Auf den "
        "Vorhersagegewinn allein kommt es dabei nicht an: Er bleibt über die Ebenen hinweg "
        "fast gleich. Entscheidend ist, ob der Zufallstest standhält – also ob die Umgebung "
        "noch etwas über *diesen* Ort sagt oder nur noch über den Bezirk, in dem er liegt.")
    flip = [step.label for step in steps
            if features.NEIGHBOURS in step.verdicts
            and step.verdicts[features.NEIGHBOURS].label != "RECOVERABLE"]
    if flip:
        lines.append(
            f"Auf der Ebene „{flip[0]}“ ist die Ähnlichkeit nicht mehr nachweisbar, auf den "
            "engeren Ebenen schon. Genau diesen Verlust nimmt eine Auswertung in Kauf, die "
            "Altersdaten über ganze Bezirke mittelt.")
    return "\n".join(lines)


def _notes_section(read: sources.Reading, result: analysis.AnalysisResult,
                   notes: Sequence[str]) -> str:
    lines = [f"- {text}" for text in notes]
    weak = [lev.hypothesis for lev in result.leverages if not lev.usable]
    if weak:
        lines.append(
            f"- Ohne Beweglichkeit unter der eigenen Nullhypothese, also nicht prüfbar: "
            f"{', '.join(weak)} (Schwelle {USABLE})")
    record = sources.source_record(read)
    lines.append(f"- Quelle: {record['quellenvermerk']}")
    lines.append(f"- Katalogeintrag: {record['katalog']}")
    lines.append(f"- katalogisierte Datei: {record['katalogisierte_datei']}")
    lines.append(f"- tatsächlich gelesen: {record['tatsaechlich_gelesen']}")
    lines.append(f"- Datensatzbeschreibung: {record['datensatzbeschreibung']}")
    return "\n".join(lines)


if __name__ == "__main__":       # pragma: no cover
    raise SystemExit(main())
