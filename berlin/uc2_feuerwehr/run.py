"""Run use case 2 end to end and write its results.

    python -m uc2_feuerwehr.run --years 2024 2025 --out out/uc2

What it does, in order, and what each step writes:

1. builds the season design and tests the calendar hypotheses    -> verdicts.tsv, tasks.tsv
2. reports whether the null could move each hypothesis at all    -> beweglichkeit.tsv
3. builds the year design to measure dispersion and resolution   -> streuung.tsv, aufloesung.tsv
4. expands the published response-time counts into records        -> zeitziel_basis.tsv
5. evaluates the response-time goal across the years             -> zeitziel_*.tsv
6. writes the provenance and the findings as German sentences    -> provenance.json, bericht.txt

Part A (steps 1-3) is the recoverability core on counts; part B (steps 4-5) is the evaluation
core on the brigade's own quality figures. They share nothing but the source and the report.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from berlinlib import evalreport, numbers_de, report
from berlinlib.cache import Cache
from berlinlib.errors import BerlinError
from core.types import ReplicatedCounts
from evalcore import run as evalrun

from . import analysis, dataset, features, sources, zeitziel

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "cache"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out" / "uc2_feuerwehr"

#: What the framework's words mean in this use case, added to the shared glossary.
GLOSSARY = (
    "Einheit hier (Teil A): ein Bezirk in einem Jahr für eine Einsatzart",
    "Position hier (Teil A): einer der 365 Kalendertage (ohne 29. Februar)",
    "Schichten hier (Teil A): nur Tage desselben Monats derselben Einheit",
    "Fall hier (Teil B): einer der 542 Planungsräume",
    "Version hier (Teil B): ein Jahr der veröffentlichten Hilfsfristzahlen",
    ("Zeitziel: die Hilfsfrist – die Zeit vom Einsatzbeginn bis zum Eintreffen des ersten "
     "Fahrzeugs, zuzüglich zwei Minuten für Notruf und Disposition"),
)

#: The years the brigade has published planning-room figures for.
GOAL_YEARS = (2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uc2_feuerwehr", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--years", type=int, nargs="+", default=[2024, 2025],
                        help="years of the season design (default: 2024 2025)")
    parser.add_argument("--reference-years", type=int, nargs="+", default=[2024, 2025],
                        help="years of the year design, which measures dispersion and "
                             "resolution (at least two; default: 2024 2025)")
    parser.add_argument("--kinds", nargs="+", default=list(sources.DEFAULT_KINDS),
                        choices=list(sources.KINDS),
                        help="kinds of mission to count (default: rettungsdienst brand "
                             "hilfeleistung)")
    parser.add_argument("--districts", nargs="*", default=None,
                        help="districts to read (default: all twelve)")
    parser.add_argument("--hypotheses", nargs="+", default=list(features.ALL_HYPOTHESES),
                        choices=list(features.ALL_HYPOTHESES),
                        help="which hypotheses to test")
    parser.add_argument("--goal", choices=list(zeitziel.GOALS), default=zeitziel.EMS,
                        help="which response-time goal part B evaluates (default: ems)")
    parser.add_argument("--goal-years", type=int, nargs="+", default=list(GOAL_YEARS),
                        help="years part B compares (at least two; default: 2018 .. 2026)")
    parser.add_argument("--power-target", type=float, default=0.8)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--n-perm", type=int, default=analysis.DEFAULTS["n_perm"])
    parser.add_argument("--n-sim", type=int, default=analysis.DEFAULTS["n_sim"])
    parser.add_argument("--n-folds", type=int, default=analysis.DEFAULTS["n_folds"])
    parser.add_argument("--min-total", type=int, default=analysis.DEFAULTS["min_total"])
    parser.add_argument("--delta-star", type=float, default=zeitziel.DEFAULTS["delta_star"],
                        help="the smallest change in the share reaching the goal that counts "
                             "as a change, in points (default: 0.05)")
    parser.add_argument("--seed", type=int, default=analysis.DEFAULTS["seed"])
    parser.add_argument("--quick", action="store_true",
                        help="fewer permutations and simulations, with coarser p-values")
    parser.add_argument("--skip-part-a", action="store_true",
                        help="only evaluate the response-time goal (part B)")
    parser.add_argument("--skip-part-b", action="store_true",
                        help="only test the calendar hypotheses (part A)")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def _settings(args: argparse.Namespace) -> dict:
    """Part A's settings: the defaults, `--quick` if asked for, then the command line."""
    base = dict(analysis.QUICK if args.quick else analysis.DEFAULTS)
    given = {"alpha": args.alpha, "power_target": args.power_target, "n_folds": args.n_folds,
             "min_total": args.min_total, "seed": args.seed}
    for name, value in (("n_perm", args.n_perm), ("n_sim", args.n_sim)):
        if value != analysis.DEFAULTS[name]:
            given[name] = value
    return {**base, **given}


def _goal_settings(args: argparse.Namespace) -> dict:
    """Part B's settings."""
    base = dict(zeitziel.QUICK if args.quick else zeitziel.DEFAULTS)
    return {**base, "alpha": args.alpha, "power_target": args.power_target,
            "delta_star": args.delta_star, "seed": args.seed}


def build_season_dataset(cache: Cache, args: argparse.Namespace) -> tuple:
    """(dataset, feature set, build report) of the season design."""
    built = dataset.build_panel(cache, design=dataset.SEASON, years=args.years,
                                kinds=args.kinds, districts=args.districts,
                                min_total=args.min_total)
    feature_set = features.build(cache, built.units, built.unit_ids, wanted=args.hypotheses)
    board = built.panel.keep(feature_set.unit_ids)
    data = board.build(covariates=feature_set.covariates, hypotheses=feature_set.hypotheses,
                       strata=feature_set.strata,
                       provenance={"use_case": "uc2_feuerwehr", "design": dataset.SEASON,
                                   "years": list(args.years), "kinds": list(args.kinds)})
    return data, feature_set, built


def build_reference_dataset(cache: Cache, args: argparse.Namespace) -> tuple:
    """(dataset, build report) of the year design, or (None, None) if it cannot be built."""
    years = sorted(set(args.reference_years))
    if len(years) < 2:
        return None, None
    built = dataset.build_panel(cache, design=dataset.YEARS, years=years, kinds=args.kinds,
                                districts=args.districts, min_total=args.min_total)
    data = built.panel.build(
        covariates=features.reference_baseline(built.unit_ids),
        provenance={"use_case": "uc2_feuerwehr", "design": dataset.YEARS, "years": years})
    return data, built


def reference_numbers(data: ReplicatedCounts, settings: dict) -> tuple:
    """(dispersion, resolution) measured on the year design, by the core's own tasks.

    There the years really are repetitions of the same 365 positions, so the run uses evidence
    held out **across replicates**: the dispersion is the one between repetitions of the same
    district and kind of mission.
    """
    result = analysis.analyse(data, [], settings={**settings, "evidence": "REPLICATES",
                                                 "baseline": (features.MONTH,)})
    return result.dispersion(), result.resolution()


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
    data = feature_set = built = result = None
    dispersion = resolution_result = reference_built = None
    if args.skip_part_a:
        say("1/6  Teil A übersprungen (--skip-part-a)")
        say("2/6  -")
        say("3/6  -")
    else:
        say("1/6  Einsatzdaten lesen und Tagesprofile bilden ...")
        data, feature_set, built = build_season_dataset(cache, args)
        say("     " + built.report.summary())
        notes += list(built.report.notes) + list(feature_set.notes)
        for name, why in feature_set.dropped.items():
            notes.append(f"Hypothese {name} entfällt: {why}")

        say("2/6  Hypothesen prüfen (eine Rechnung je Zufallstest) ...")
        result = analysis.analyse(data, list(feature_set.hypotheses), settings=settings)

        say("3/6  Streuung und Auflösung aus dem Jahresvergleich ...")
        reference, reference_built = build_reference_dataset(cache, args)
        if reference is not None:
            say("     " + reference_built.report.summary())
            dispersion, resolution_result = reference_numbers(reference, settings)
        if dispersion is not None:
            say(f"     beta = {dispersion.beta:.4g} "
                f"(multinomial kompatibel: {dispersion.multinomial_compatible})")

    goal_data = goal_report = goal_result = None
    if args.skip_part_b:
        say("4/6  Teil B übersprungen (--skip-part-b)")
        say("5/6  -")
    else:
        say("4/6  Hilfsfrist: veröffentlichte Zahlen in Einsätze zurückrechnen ...")
        goal_data, goal_report = zeitziel.build(cache, args.goal_years, goal=args.goal)
        say("     " + goal_report.summary())
        notes += list(goal_report.notes)

        say("5/6  Hilfsfrist auswerten (Schichten und Jahresvergleiche) ...")
        spec = zeitziel.spec_for(_goal_settings(args))
        goal_result = evalrun.analyse(goal_data, spec)
        for comparison in goal_result.comparisons:
            if comparison.scope == "*":
                say("     " + evalreport.describe_comparison(comparison).splitlines()[0])

    say("6/6  Ergebnisse schreiben ...")
    written = write_outputs(out, cache, args, data, feature_set, built, result, dispersion,
                            resolution_result, reference_built, goal_data, goal_report,
                            goal_result, notes)
    say(f"     {len(written)} Dateien in {out}")
    say(f"fertig in {time.time() - started:.0f} s")
    return 0


def write_outputs(out: Path, cache: Cache, args: argparse.Namespace,
                  data: ReplicatedCounts | None, feature_set: features.FeatureSet | None,
                  built: dataset.DailyPanel | None, result: analysis.AnalysisResult | None,
                  dispersion: object, resolution_result: object,
                  reference_built: dataset.DailyPanel | None, goal_data: object,
                  goal_report: zeitziel.BuildReport | None, goal_result: object,
                  notes: Sequence[str]) -> list[Path]:
    """Every output file of one run."""
    written: list[Path] = []
    if result is not None and feature_set is not None and built is not None:
        names = list(feature_set.hypotheses)
        written += [
            report.write_table(out / "verdicts.tsv", report.VERDICT_HEADER,
                               report.verdict_rows(_merged(result), names)),
            report.write_table(out / "tasks.tsv", ("pass", *report.TASK_HEADER),
                               [[step.name, *row] for step, _spec, res in result.results
                                for row in report.task_rows(res)]),
            report.write_table(out / "beweglichkeit.tsv", report.LEVERAGE_HEADER,
                               report.leverage_rows(result.leverages)),
            report.write_table(out / "einsatzzahlen.tsv",
                               ("einheit", "bezirk", "jahr", "einsatzart", "einsaetze"),
                               [[u, unit.district, unit.year, unit.kind,
                                 int(built.panel.profile(u, dataset.TOTAL_REPLICATE).sum())]
                                for u, unit in sorted(built.units.items())]),
        ]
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
    if goal_report is not None:
        written.append(report.write_table(
            out / "zeitziel_basis.tsv",
            ("jahr", "gemessene_einsaetze", "ziel_erreicht", "anteil"),
            [[year, computed, reached, reached / computed if computed else ""]
             for year, (computed, reached) in sorted(goal_report.per_year.items())]))
    if goal_result is not None:
        written += [
            report.write_table(out / "zeitziel_versionen.tsv", evalreport.SUMMARY_HEADER,
                               evalreport.summary_rows(goal_result.summaries)),
            report.write_table(out / "zeitziel_schichten.tsv", evalreport.RATE_HEADER,
                               evalreport.rate_rows(goal_result.rates)),
            report.write_table(out / "zeitziel_befunde.tsv", evalreport.FINDING_HEADER,
                               evalreport.finding_rows(goal_result.findings)),
            report.write_table(out / "zeitziel_vergleiche.tsv", evalreport.COMPARISON_HEADER,
                               evalreport.comparison_rows(goal_result.comparisons)),
        ]
    written.append(report.write_json(out / "provenance.json", report.provenance(
        cache, use_case="uc2_feuerwehr",
        result=_merged(result) if result is not None else None,
        sources=sources.source_record(sorted({*args.years, *args.goal_years})),
        settings={**vars(args), "cache": str(args.cache), "out": str(args.out),
                  "passes": result.provenance() if result is not None else None,
                  "aufbau": built.report.as_dict() if built is not None else None,
                  "aufbau_jahresvergleich": (reference_built.report.as_dict()
                                             if reference_built is not None else None),
                  "merkmale": feature_set.as_dict() if feature_set is not None else None,
                  "zeitziel": goal_report.as_dict() if goal_report is not None else None,
                  "zeitziel_kern": (dict(goal_result.provenance)
                                    if goal_result is not None else None)},
        notes=list(notes))))
    written.append(report.write_text(out / "bericht.txt",
                                     _report_text(args, built, result, dispersion,
                                                  resolution_result, goal_report, goal_result,
                                                  notes)))
    return written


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


def _report_text(args: argparse.Namespace, built: dataset.DailyPanel | None,
                 result: analysis.AnalysisResult | None, dispersion: object,
                 resolution_result: object, goal_report: zeitziel.BuildReport | None,
                 goal_result: object, notes: Sequence[str]) -> str:
    years = "/".join(str(y) for y in args.years)
    title = f"Wann und wo die Feuerwehr gebraucht wird – Berlin {years}"
    sections: list[tuple[str, str]] = []
    if built is not None and result is not None:
        lines = [built.report.summary()]
        if dispersion is not None:
            lines.append(
                f"Streuung zwischen zwei Jahren derselben Einheit: beta = "
                f"{dispersion.beta:.4g} (95 %: {dispersion.ci[0]:.4g} … "
                f"{dispersion.ci[1]:.4g}, {dispersion.pairs_used} Paare). "
                + ("Zwei Jahre streuen nicht stärker als reiner Zählzufall."
                   if dispersion.multinomial_compatible
                   else "Zwei Jahre streuen nachweislich stärker als reiner Zählzufall."))
        if resolution_result is not None and resolution_result.effective_width:
            widths = ", ".join(
                f"{fraction:.0%} der Zählungen: {width} Tage" if width else
                f"{fraction:.0%} der Zählungen: keine Breite erreicht die Schwelle"
                for fraction, width in sorted(resolution_result.effective_width.items(),
                                              reverse=True))
            lines.append(f"Auflösung der Tagesachse – {widths}")
        sections.append(("Datenlage (Teil A)", "\n".join(lines)))
        sections.append((
            "Kann der Zufallstest die Hypothese überhaupt bewegen?",
            "\n".join(f"- {x.hypothesis} unter {x.null}: {x.within_strata:.0%} der Schichten "
                      f"sind beweglich, {x.between_units:.0%} der Einheiten unterscheiden sich"
                      + ("" if x.usable else "  -> nicht testbar, die Hypothese wäre leer")
                      for x in result.leverages)
            + ("\n\nDas Wetter kommt aus einer Station, ist also in einem Jahr für alle Bezirke "
               "dasselbe: zwischen Einheiten desselben Jahres gibt es nichts zu vertauschen, "
               "innerhalb eines Monats dagegen sehr wohl. Deshalb wird jede Hypothese dieses "
               "Use Case gegen den geschichteten POSITIONS-Zufallstest geprüft.")))
    if goal_report is not None:
        lines = [goal_report.summary()]
        for year in goal_report.years:
            share = goal_report.share(year)
            computed, reached = goal_report.per_year.get(year, (0, 0))
            base, hit = (numbers_de.thousands(computed),
                         numbers_de.thousands(reached))
            lines.append(f"- {year}: {share:.1%} der gemessenen Einsätze erreichen das "
                         f"Zeitziel ({hit} von {base})")
        lines += [f"- Achtung: {warning}" for warning in goal_report.warnings]
        sections.append(("Datenlage (Teil B: Hilfsfrist)", "\n".join(lines)))
    if notes:
        sections.append(("Hinweise und Quellen", "\n".join(f"- {n}" for n in notes)))
    sections.append(("Begriffe", report.glossary_text(GLOSSARY)))

    text = ""
    if result is not None:
        text = report.report_text(title, _merged(result), list(result.verdicts),
                                  sections=() if goal_result is not None else sections)
    if goal_result is not None:
        goal_text = evalreport.report_text(
            "Hilfsfrist: hat sich der Anteil wirklich geändert?" if result is not None
            else title, goal_result, sections=sections)
        text = f"{text}\n\n{goal_text}" if text else goal_text
    return text.lstrip("\n")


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
