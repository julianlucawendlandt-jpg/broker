"""Run use case 4 end to end and write its results.

    python -m uc4_unfaelle.run --outcome rad --out out/uc4_unfaelle

What it does, in order, and what each step writes:

1. reads the national files and keeps Berlin's accidents     -> stundenprofil.tsv,
                                                                lichtvergleich.tsv
2. tests the hypotheses on held-out districts (`MONATE`)     -> verdicts.tsv, tasks.tsv,
                                                                beweglichkeit.tsv
3. tests the same hypotheses on held-out years (`JAHRE`),
   with the dispersion and resolution only that design gives  -> verdicts_jahre.tsv,
                                                                streuung.tsv, aufloesung.tsv
4. repeats the analysis for every group of road users         -> gruppenkurve.tsv
5. writes the provenance and the findings as German
   sentences                                                  -> provenance.json, bericht.txt

Steps 3 and 4 are what this use case is for. Step 3 asks the same question twice while holding
back two different things -- districts, then years -- and a finding that survives both hangs on
neither. Step 4 counts the accidents of one group against the accidents of everybody else at the
same hour, in the same district, in the same month; without that comparison the hour profile of
accidents is the hour profile of traffic.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from statistics import mean

from berlinlib import numbers_de, report, solar, verdicts
from berlinlib.cache import Cache
from berlinlib.errors import BerlinError
from berlinlib.timeaxis import HOURS_OF_DAY

from . import analysis, dataset, features, sources

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "cache"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out" / "uc4_unfaelle"

#: The months whose darkness the hour table shows, as the two ends of the year.
JANUARY, JULY = 1, 7

#: What the framework's words mean in this use case, added to the shared glossary.
GLOSSARY = (
    ("Einheit hier: ein Bezirk in einem Kalendermonat (MONATE) bzw. ein Bezirk in einer "
     "Monatsnummer, einmal je Jahrgang gezählt (JAHRE)"),
    "Position hier: eine der 24 Stunden des Tages",
    ("Vergleichsgruppe: alle Unfälle, die nicht zur gezählten Gruppe gehören – ihr Stundenprofil "
     "geht als Expositionskovariate ein, nicht als Zählung"),
    ("Expositionskovariate: der Umstand, dass nachmittags mehr passiert, weil nachmittags mehr "
     "unterwegs ist – eine Hypothese muss darüber hinaus etwas erklären"),
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uc4_unfaelle", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--years", type=int, nargs="+", default=None,
                        help="published years to read (default: every year that can hold "
                             "Berlin, 2018 onwards)")
    parser.add_argument("--outcome", default=sources.DEFAULT_GROUP, choices=list(sources.GROUPS),
                        help="which accidents are counted (default: rad)")
    parser.add_argument("--districts", nargs="*", default=None,
                        help="districts to read (default: all twelve)")
    parser.add_argument("--hypotheses", nargs="+", default=list(features.ALL_HYPOTHESES),
                        choices=list(features.ALL_HYPOTHESES),
                        help="which hypotheses to test")
    parser.add_argument("--groups", nargs="+", default=list(analysis.CURVE_GROUPS),
                        choices=list(sources.GROUPS),
                        help="the groups of road users the curve compares")
    parser.add_argument("--group-design", default=dataset.MONATE, choices=list(dataset.DESIGNS),
                        help="the design the group curve runs in (default: MONATE)")
    parser.add_argument("--skip-groups", action="store_true",
                        help="do not repeat the analysis for the other groups")
    parser.add_argument("--skip-years-design", action="store_true",
                        help="do not run the JAHRE design (and with it no dispersion and no "
                             "resolution)")
    parser.add_argument("--power-target", type=float, default=0.8)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--n-perm", type=int, default=analysis.DEFAULTS["n_perm"])
    parser.add_argument("--n-sim", type=int, default=analysis.DEFAULTS["n_sim"])
    parser.add_argument("--n-folds", type=int, default=analysis.DEFAULTS["n_folds"])
    parser.add_argument("--min-total", type=int, default=analysis.DEFAULTS["min_total"],
                        help="fewest accidents a district-month must hold (default: 20)")
    parser.add_argument("--seed", type=int, default=analysis.DEFAULTS["seed"])
    parser.add_argument("--quick", action="store_true",
                        help="fewer permutations and simulations, with coarser p-values")
    parser.add_argument("--refresh", action="store_true", help="download the files again")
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
    say("1/5  Unfälle lesen (bundesweite Dateien, Berlin herausfiltern) ...")
    years = args.years if args.years is not None else list(sources.berlin_years(cache))
    read = sources.accidents(cache, years, refresh=args.refresh)
    say("     " + read.summary())
    if read.without_berlin:
        notes.append("Die bundesweite Datei enthält für "
                     + "/".join(str(y) for y in read.without_berlin)
                     + " keinen einzigen Berliner Unfall")
    if read.missing_fields:
        notes.append("Fehlende Felder je Jahrgang: " + "; ".join(
            f"{year}: {', '.join(fields)}" for year, fields in sorted(read.missing_fields.items())))
    data, feature_set, built = analysis.prepare(
        read, design=dataset.MONATE, outcome=args.outcome, years=years,
        districts=args.districts, min_total=args.min_total, wanted=args.hypotheses)
    say("     " + built.report.summary())
    notes += list(built.report.notes) + list(feature_set.notes)

    say("2/5  Hypothesen auf zurückgehaltenen Bezirken prüfen ...")
    result = analysis.analyse(data, list(feature_set.hypotheses),
                              baseline_for=feature_set.baseline_for, settings=settings)
    for name, verdict in sorted(result.verdicts.items()):
        say(f"     [{verdicts.light(verdict).symbol}] {name}: {verdict.label}")

    years_result = None
    years_built = None
    dispersion = resolution_result = None
    if args.skip_years_design:
        say("3/5  JAHRE-Entwurf übersprungen (--skip-years-design)")
    else:
        say("3/5  Dieselben Hypothesen auf zurückgehaltenen Jahrgängen prüfen ...")
        try:
            years_data, years_features, years_built = analysis.prepare(
                read, design=dataset.JAHRE, outcome=args.outcome, years=years,
                districts=args.districts, min_total=args.min_total, wanted=args.hypotheses)
        except BerlinError as error:
            notes.append(f"Der Jahrgangsvergleich entfällt: {error}")
        else:
            say("     " + years_built.report.summary())
            years_result = analysis.analyse(
                years_data, list(years_features.hypotheses),
                baseline_for=years_features.baseline_for,
                settings={**settings, "evidence": "REPLICATES"})
            dispersion = years_result.dispersion()
            resolution_result = years_result.resolution()
            if dispersion is not None:
                say(f"     beta = {dispersion.beta:.4g} "
                    f"(multinomial kompatibel: {dispersion.multinomial_compatible})")

    steps: list[analysis.GroupStep] = []
    if args.skip_groups:
        say("4/5  Gruppenkurve übersprungen (--skip-groups)")
    else:
        say("4/5  Dieselbe Analyse für jede Gruppe von Verkehrsteilnehmern ...")

        def report_step(step: analysis.GroupStep) -> None:
            labels = ", ".join(f"{n}: {v.label}" for n, v in sorted(step.verdicts.items()))
            say(f"     {step.group} ({numbers_de.thousands(step.counted)} Unfälle, "
                f"{step.units} Einheiten): {labels}")

        steps = analysis.group_curve(
            read, list(args.hypotheses), groups=args.groups, design=args.group_design,
            years=years, districts=args.districts, settings=settings, on_step=report_step)

    say("5/5  Ergebnisse schreiben ...")
    written = write_outputs(out, cache, args, read, feature_set, built, result, years_result,
                            years_built, dispersion, resolution_result, steps, notes)
    say(f"     {len(written)} Dateien in {out}")
    say(f"fertig in {time.time() - started:.0f} s")
    return 0


def write_outputs(out: Path, cache: Cache, args: argparse.Namespace, read: sources.Reading,
                  feature_set: features.FeatureSet, built: dataset.HourPanel,
                  result: analysis.AnalysisResult,
                  years_result: analysis.AnalysisResult | None,
                  years_built: dataset.HourPanel | None, dispersion: object,
                  resolution_result: object, steps: Sequence[analysis.GroupStep],
                  notes: Sequence[str]) -> list[Path]:
    """Every output file of one run."""
    names = list(feature_set.hypotheses)
    counted, comparison = _hour_profiles(built)
    recorded = _recorded_by_hour(built)
    dark = {month: _computed_darkness(month) for month in (JANUARY, JULY)}
    written = [
        report.write_table(out / "verdicts.tsv", report.VERDICT_HEADER,
                           report.verdict_rows(_merged(result), names)),
        report.write_table(out / "tasks.tsv", ("entwurf", "pass", *report.TASK_HEADER),
                           _task_rows(result, years_result)),
        report.write_table(out / "beweglichkeit.tsv", report.LEVERAGE_HEADER,
                           report.leverage_rows(result.leverages)),
        report.write_table(out / "stundenprofil.tsv",
                           ("stunde", "gezaehlt", "vergleichsgruppe", "anteil_gruppe",
                            "tagesabschnitt", "dunkel_anteil_januar", "dunkel_anteil_juli",
                            "polizei_dunkelheit"),
                           [[hour, counted[hour], comparison[hour],
                             counted[hour] / max(counted[hour] + comparison[hour], 1),
                             features.DAY_PARTS[hour // 6], dark[JANUARY][hour],
                             dark[JULY][hour], recorded.get(hour)]
                            for hour in range(HOURS_OF_DAY)]),
        report.write_table(out / "lichtvergleich.tsv",
                           ("monat", "stunde", "polizei_dunkelheit", "berechnet_dunkel",
                            "differenz"),
                           _lighting_rows(built)),
    ]
    if years_result is not None:
        written.append(report.write_table(
            out / "verdicts_jahre.tsv", report.VERDICT_HEADER,
            report.verdict_rows(_merged(years_result), names)))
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
        written.append(report.write_table(out / "gruppenkurve.tsv", analysis.GROUP_HEADER,
                                          [row for s in steps for row in s.as_rows()]))
    written.append(report.write_json(out / "provenance.json", report.provenance(
        cache, use_case="uc4_unfaelle", result=_merged(result),
        sources=sources.source_record(read),
        settings={**vars(args), "cache": str(args.cache), "out": str(args.out),
                  "passes": result.provenance(),
                  "passes_jahre": (years_result.provenance() if years_result is not None
                                   else None),
                  "lesen": read.as_dict(),
                  "aufbau": built.report.as_dict(),
                  "aufbau_jahre": (years_built.report.as_dict() if years_built is not None
                                   else None),
                  "merkmale": feature_set.as_dict()},
        notes=list(notes))))
    written.append(report.write_text(out / "bericht.txt",
                                     _report_text(read, built, result, years_result, years_built,
                                                  dispersion, resolution_result, steps, counted,
                                                  comparison, notes)))
    return written


def _computed_darkness(month: int) -> list[float]:
    """Per hour: the mean share of that hour that is dark over the days of `month`."""
    days = features.days_of(month)
    return [mean(solar.dark_fraction(day, hour) for day in days)
            for hour in range(HOURS_OF_DAY)]


def _hour_profiles(built: dataset.HourPanel) -> tuple[list[int], list[int]]:
    """(the counted group's accidents per hour, the comparison group's) over all units."""
    counted = [0] * HOURS_OF_DAY
    comparison = [0] * HOURS_OF_DAY
    for unit in built.unit_ids:
        for replicate in built.panel.replicate_ids:
            profile = built.panel.profile(unit, replicate)
            for hour in range(HOURS_OF_DAY):
                counted[hour] += int(profile[hour])
        other = built.comparison.get(unit)
        if other is not None:
            for hour in range(HOURS_OF_DAY):
                comparison[hour] += int(other[hour])
    return counted, comparison


def _recorded_by_hour(built: dataset.HourPanel) -> dict[int, float]:
    """Per hour, over all months: the share recorded as darkness (unweighted month mean)."""
    out: dict[int, float] = {}
    for hour in range(HOURS_OF_DAY):
        shares = [built.recorded_darkness[(month, hour)] for month in range(1, 13)
                  if (month, hour) in built.recorded_darkness]
        if shares:
            out[hour] = mean(shares)
    return out


def _lighting_rows(built: dataset.HourPanel) -> list[list[object]]:
    """Per month and hour: darkness as the police recorded it, as the sun gives it, and the gap."""
    rows = []
    for month in range(1, 13):
        computed = _computed_darkness(month)
        for hour in range(HOURS_OF_DAY):
            police = built.recorded_darkness.get((month, hour))
            difference = None if police is None else police - computed[hour]
            rows.append([month, hour, police, computed[hour], difference])
    return rows


def _task_rows(result: analysis.AnalysisResult,
               years_result: analysis.AnalysisResult | None) -> list[list[object]]:
    """Every planner node of both designs, with the design and the pass it ran in."""
    rows = []
    for design, outcome in ((dataset.MONATE, result), (dataset.JAHRE, years_result)):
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


def _both_designs(result: analysis.AnalysisResult,
                  years_result: analysis.AnalysisResult | None) -> str:
    """One line per hypothesis: the verdict on held-out districts and on held-out years."""
    lines = []
    for name in sorted(set(result.verdicts) | set(years_result.verdicts if years_result else {})):
        here = result.verdicts.get(name)
        there = years_result.verdicts.get(name) if years_result else None
        lines.append(
            f"- {name}: zurückgehaltene Bezirke "
            f"{here.label if here else 'nicht geprüft'}, zurückgehaltene Jahrgänge "
            f"{there.label if there else 'nicht geprüft'}")
    return "\n".join(lines)


def _report_text(read: sources.Reading, built: dataset.HourPanel,
                 result: analysis.AnalysisResult, years_result: analysis.AnalysisResult | None,
                 years_built: dataset.HourPanel | None, dispersion: object,
                 resolution_result: object, steps: Sequence[analysis.GroupStep],
                 counted: Sequence[int], comparison: Sequence[int],
                 notes: Sequence[str]) -> str:
    hours = range(HOURS_OF_DAY)
    peak = max(hours, key=lambda h: counted[h])
    shares = [counted[h] / max(counted[h] + comparison[h], 1) for h in hours]
    worst = max(hours, key=lambda h: shares[h])
    lines = [read.summary(), built.report.summary(),
             (f"Meiste gezählte Unfälle um {peak:02d}:00 Uhr ({counted[peak]})"
              + (f"; den höchsten Anteil an allen Unfällen der Stunde hat die Gruppe um "
                 f"{worst:02d}:00 Uhr ({shares[worst]:.1%})." if any(comparison) else "."))]
    if dispersion is not None:
        lines.append(
            f"Streuung zwischen den Jahrgängen derselben Einheit: beta = {dispersion.beta:.4g} "
            f"(95 %: {dispersion.ci[0]:.4g} … {dispersion.ci[1]:.4g}, "
            f"{dispersion.pairs_used} Paare). "
            + ("Die Jahrgänge streuen nicht stärker als reiner Zählzufall."
               if dispersion.multinomial_compatible
               else "Die Jahrgänge streuen nachweislich stärker als reiner Zählzufall."))
    if resolution_result is not None and resolution_result.effective_width:
        lines.append("Auflösung der Stundenachse – " + ", ".join(
            f"{fraction:.0%} der Zählungen: {width} h" if width else
            f"{fraction:.0%} der Zählungen: keine Breite erreicht die Schwelle"
            for fraction, width in sorted(resolution_result.effective_width.items(),
                                          reverse=True)))
    sections = [("Datenlage", "\n".join(lines))]
    sections.append((
        "Kann der Zufallstest die Hypothese überhaupt bewegen?",
        "\n".join(f"- {x.hypothesis} unter {x.null}: maßgebliche Beweglichkeit "
                  f"{x.decisive:.0%} ({x.within_units:.0%} innerhalb der Einheiten, "
                  f"{x.between_units:.0%} zwischen ihnen)"
                  + ("" if x.usable else "  -> nicht testbar, die Hypothese wäre leer")
                  for x in result.leverages)
        + ("\n\n`nachtstunden` ist in jeder Einheit dasselbe Array und wird deshalb innerhalb "
           "eines Monats vertauscht (POSITIONS). `dunkel_anteil` wandert über das Jahr und wird "
           "deshalb zwischen ganzen Bezirksmonaten vertauscht (UNITS): jedes vertauschte Array "
           "sagt weiterhin \"nachts ist es dunkel\", zerstört wird nur die Ausrichtung auf "
           "diesen Monat.")))
    if years_result is not None:
        body = _both_designs(result, years_result)
        if years_built is not None:
            body += "\n\n" + years_built.report.summary()
        sections.append((
            "Dieselbe Frage, zwei zurückgehaltene Mengen",
            body + ("\n\nIm MONATE-Entwurf ist jeder Bezirksmonat eine eigene Einheit und das "
                    "Zurückgehaltene sind Bezirke, die die Anpassung nie gesehen hat. Im "
                    "JAHRE-Entwurf ist jeder Jahrgang eine Wiederholung desselben Bezirksmonats "
                    "und das Zurückgehaltene sind Jahrgänge. Ein Befund, der beide Male hält, "
                    "hängt weder am Bezirk noch am Jahrgang.")))
    if steps:
        sections.append((
            "Wen trifft es im Dunkeln – über den Verkehr hinaus, der ohnehin da war?",
            "\n".join(f"- {s.label} ({s.counted} Unfälle, {s.units} Einheiten, {s.share:.1%} "
                      "aller gelesenen): "
                      + ", ".join(f"{n} {v.label}" for n, v in sorted(s.verdicts.items()))
                      for s in steps)
            + ("\n\nJede Gruppe wird gegen die Unfälle gezählt, zu denen sie nicht gehört. Ein "
               "`++` heißt deshalb nicht \"in dieser Gruppe passiert nachts viel\", sondern: die "
               "Dunkelheit sagt vorher, wo im Tag die Unfälle dieser Gruppe liegen – über das "
               "Stundenprofil aller übrigen Unfälle hinaus. Die Gruppe `alle` hat keine "
               "Vergleichsgruppe und steht deshalb für die Frage, die ein Dashboard stellt.")))
    if notes:
        sections.append(("Hinweise und Quellen",
                         "\n".join(f"- {n}" for n in [*notes, sources.ATTRIBUTION])))
    sections.append(("Begriffe", report.glossary_text(GLOSSARY)))
    years = f"{built.report.years[0]}–{built.report.years[-1]}"
    label = sources.GROUPS[built.report.outcome][0]
    return report.report_text(f"Unfallstunden in Berlin {years}: {label}",
                              _merged(result), list(result.verdicts), sections=sections)


if __name__ == "__main__":
    # German text must survive a redirected console, whose default encoding on Windows is
    # the ANSI code page; the written files are UTF-8 in any case (see berlinlib.report).
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except BerlinError as error:
        print(f"Fehler: {error}", file=sys.stderr)
        sys.exit(2)
