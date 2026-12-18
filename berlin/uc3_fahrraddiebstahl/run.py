"""Run use case 3 end to end and write its results.

    python -m uc3_fahrraddiebstahl.run --max-hours 2 --out out/uc3

What it does, in order, and what each step writes:

1. reads the thefts and builds the hourly profiles            -> stundenprofil.tsv
2. tests the hypotheses, one pass per null                    -> verdicts.tsv, tasks.tsv,
                                                                 beweglichkeit.tsv
3. measures dispersion and resolution on the two years        -> streuung.tsv, aufloesung.tsv
4. repeats the whole analysis at several period widths        -> schaerfekurve.tsv
5. writes the provenance and the findings as German sentences -> provenance.json, bericht.txt

Step 4 is the point of this use case: the police record a *period*, not an hour. Whether a
finding survives when only sharp records are counted is the difference between a statement about
the city and a statement about the paperwork.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from berlinlib import numbers_de, report
from berlinlib.cache import Cache
from berlinlib.errors import BerlinError
from berlinlib.timeaxis import HOURS_OF_DAY
from core.types import ReplicatedCounts

from . import analysis, dataset, features, sources

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "cache"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out" / "uc3_fahrraddiebstahl"

#: What the framework's words mean in this use case, added to the shared glossary.
GLOSSARY = (
    "Einheit hier: ein Bezirk in einem Kalendermonat",
    "Position hier: eine der 24 Stunden des Tages",
    ("Tatzeitraum: die Zeitspanne, in der die Tat stattgefunden haben muss – nur ein schmaler "
     "Zeitraum legt die Stunde fest"),
    "Schärfe: wie breit ein Tatzeitraum höchstens sein darf, damit die Tat mitgezählt wird",
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uc3_fahrraddiebstahl", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-hours", type=int, default=dataset.MAX_HOURS,
                        help="widest period a record may have to be counted, in hours "
                             "(default: 2)")
    parser.add_argument("--years", type=int, nargs="*", default=None,
                        help="calendar years (default: every year the file holds)")
    parser.add_argument("--districts", nargs="*", default=None,
                        help="districts to read (default: all twelve)")
    parser.add_argument("--hypotheses", nargs="+", default=list(features.ALL_HYPOTHESES),
                        choices=list(features.ALL_HYPOTHESES),
                        help="which hypotheses to test")
    parser.add_argument("--cutoff-days", type=int, default=dataset.CUTOFF_DAYS,
                        help="days at the end of the file to leave out, because they are still "
                             "filling up (default: 14)")
    parser.add_argument("--sharpness-widths", type=int, nargs="+",
                        default=list(analysis.SHARPNESS),
                        help="the period widths the ablation compares")
    parser.add_argument("--skip-sharpness", action="store_true",
                        help="do not repeat the analysis at other period widths")
    parser.add_argument("--power-target", type=float, default=0.8)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--n-perm", type=int, default=analysis.DEFAULTS["n_perm"])
    parser.add_argument("--n-sim", type=int, default=analysis.DEFAULTS["n_sim"])
    parser.add_argument("--n-folds", type=int, default=analysis.DEFAULTS["n_folds"])
    parser.add_argument("--min-total", type=int, default=analysis.DEFAULTS["min_total"])
    parser.add_argument("--seed", type=int, default=analysis.DEFAULTS["seed"])
    parser.add_argument("--quick", action="store_true",
                        help="fewer permutations and simulations, with coarser p-values")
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


def build_month_dataset(cache: Cache, args: argparse.Namespace,
                        reading: sources.Reading) -> tuple:
    """(dataset, feature set, build report) of the month design."""
    built = dataset.build_panel(cache, design=dataset.MONTHS, years=args.years,
                               max_hours=args.max_hours, cutoff_days=args.cutoff_days,
                               districts=args.districts, min_total=args.min_total,
                               reading=reading)
    feature_set = features.build(built.units, built.unit_ids, wanted=args.hypotheses)
    data = built.build(covariates=feature_set.covariates,
                       hypotheses=feature_set.hypotheses,
                       provenance={"use_case": "uc3_fahrraddiebstahl",
                                   "design": dataset.MONTHS,
                                   "max_hours": args.max_hours})
    return data, feature_set, built


def build_reference_dataset(cache: Cache, args: argparse.Namespace,
                            reading: sources.Reading) -> tuple:
    """(dataset, build report) of the year design, or (None, None) if it cannot be built."""
    try:
        built = dataset.build_panel(cache, design=dataset.YEARS, years=args.years,
                                   max_hours=args.max_hours, cutoff_days=args.cutoff_days,
                                   districts=args.districts, min_total=args.min_total,
                                   reading=reading)
    except BerlinError:
        return None, None
    data = built.panel.build(
        covariates=features.baseline(built.unit_ids),
        provenance={"use_case": "uc3_fahrraddiebstahl", "design": dataset.YEARS,
                    "max_hours": args.max_hours})
    return data, built


def reference_numbers(data: ReplicatedCounts, settings: dict) -> tuple:
    """(dispersion, resolution) measured on the year design, by the core's own tasks."""
    result = analysis.analyse(data, [], settings={**settings, "evidence": "REPLICATES"})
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
    say("1/5  Diebstähle lesen und Stundenprofile bilden ...")
    reading = sources.thefts(cache)
    say("     " + reading.summary())
    data, feature_set, built = build_month_dataset(cache, args, reading)
    say("     " + built.report.summary())
    notes += list(built.report.notes) + list(feature_set.notes)

    say("2/5  Hypothesen prüfen (eine Rechnung je Zufallstest) ...")
    result = analysis.analyse(data, list(feature_set.hypotheses), settings=settings)

    say("3/5  Streuung und Auflösung aus dem Jahresvergleich ...")
    reference, reference_built = build_reference_dataset(cache, args, reading)
    dispersion = resolution_result = None
    if reference is not None:
        say("     " + reference_built.report.summary())
        dispersion, resolution_result = reference_numbers(reference, settings)
        if dispersion is not None:
            say(f"     beta = {dispersion.beta:.4g} "
                f"(multinomial kompatibel: {dispersion.multinomial_compatible})")
    else:
        notes.append("Der Jahresvergleich entfällt: die Datei deckt keine zwei vollen Jahre ab")

    steps: list[analysis.SharpnessStep] = []
    if args.skip_sharpness:
        say("4/5  Schärfekurve übersprungen (--skip-sharpness)")
    else:
        say("4/5  Dieselbe Analyse bei anderen Tatzeiträumen ...")

        def report_step(step: analysis.SharpnessStep) -> None:
            labels = ", ".join(f"{n}: {v.label}" for n, v in sorted(step.verdicts.items()))
            say(f"     bis {step.max_hours} h ({step.counted} Taten, {step.units} Einheiten): "
                f"{labels}")

        steps = analysis.sharpness_curve(
            cache, list(feature_set.hypotheses), widths=args.sharpness_widths,
            settings=settings, districts=args.districts, cutoff_days=args.cutoff_days,
            reading=reading, on_step=report_step)

    say("5/5  Ergebnisse schreiben ...")
    written = write_outputs(out, cache, args, reading, data, feature_set, built, result,
                            dispersion, resolution_result, reference_built, steps, notes)
    say(f"     {len(written)} Dateien in {out}")
    say(f"fertig in {time.time() - started:.0f} s")
    return 0


def write_outputs(out: Path, cache: Cache, args: argparse.Namespace,
                  reading: sources.Reading, data: ReplicatedCounts,
                  feature_set: features.FeatureSet, built: dataset.HourPanel,
                  result: analysis.AnalysisResult, dispersion: object,
                  resolution_result: object, reference_built: dataset.HourPanel | None,
                  steps: Sequence[analysis.SharpnessStep], notes: Sequence[str]) -> list[Path]:
    """Every output file of one run."""
    names = list(feature_set.hypotheses)
    profile = _hour_profile(built)
    written = [
        report.write_table(out / "verdicts.tsv", report.VERDICT_HEADER,
                           report.verdict_rows(_merged(result), names)),
        report.write_table(out / "tasks.tsv", ("pass", *report.TASK_HEADER),
                           [[step.name, *row] for step, _spec, res in result.results
                            for row in report.task_rows(res)]),
        report.write_table(out / "beweglichkeit.tsv", report.LEVERAGE_HEADER,
                           report.leverage_rows(result.leverages)),
        report.write_table(out / "stundenprofil.tsv",
                           ("stunde", "diebstaehle", "anteil", "tagesabschnitt"),
                           [[hour, count, count / max(sum(profile), 1),
                             features.DAY_PARTS[hour // 6]]
                            for hour, count in enumerate(profile)]),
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
    if steps:
        written.append(report.write_table(out / "schaerfekurve.tsv", analysis.SHARPNESS_HEADER,
                                          [row for s in steps for row in s.as_rows()]))
    written.append(report.write_json(out / "provenance.json", report.provenance(
        cache, use_case="uc3_fahrraddiebstahl", result=_merged(result),
        sources=sources.source_record(reading),
        settings={**vars(args), "cache": str(args.cache), "out": str(args.out),
                  "passes": result.provenance(), "lesen": reading.as_dict(),
                  "aufbau": built.report.as_dict(),
                  "aufbau_jahresvergleich": (reference_built.report.as_dict()
                                             if reference_built is not None else None),
                  "merkmale": feature_set.as_dict()},
        notes=list(notes))))
    written.append(report.write_text(out / "bericht.txt",
                                     _report_text(args, reading, built, result, dispersion,
                                                  resolution_result, steps, profile, notes)))
    return written


def _hour_profile(built: dataset.HourPanel) -> list[int]:
    """The thefts of every clock hour, summed over all units."""
    total = [0] * HOURS_OF_DAY
    for unit in built.unit_ids:
        counts = built.panel.profile(unit, dataset.TOTAL_REPLICATE)
        for hour in range(HOURS_OF_DAY):
            total[hour] += int(counts[hour])
    return total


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


def _report_text(args: argparse.Namespace, reading: sources.Reading,
                 built: dataset.HourPanel, result: analysis.AnalysisResult,
                 dispersion: object, resolution_result: object,
                 steps: Sequence[analysis.SharpnessStep], profile: Sequence[int],
                 notes: Sequence[str]) -> str:
    peak = max(range(len(profile)), key=lambda h: profile[h])
    quiet = min(range(len(profile)), key=lambda h: profile[h])
    lines = [reading.summary(), built.report.summary(),
             (f"Meiste Taten um {peak:02d}:00 Uhr ({profile[peak]}), wenigste um "
              f"{quiet:02d}:00 Uhr ({profile[quiet]}).")]
    if dispersion is not None:
        lines.append(
            f"Streuung zwischen den beiden Jahren derselben Einheit: beta = "
            f"{dispersion.beta:.4g} (95 %: {dispersion.ci[0]:.4g} … {dispersion.ci[1]:.4g}, "
            f"{dispersion.pairs_used} Paare). "
            + ("Zwei Jahre streuen nicht stärker als reiner Zählzufall."
               if dispersion.multinomial_compatible
               else "Zwei Jahre streuen nachweislich stärker als reiner Zählzufall."))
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
        + ("\n\n`nacht` ist in jeder Einheit dasselbe Array und wird deshalb innerhalb eines "
           "Monats vertauscht (POSITIONS). `dunkelheit` wandert über das Jahr und wird deshalb "
           "zwischen ganzen Monaten vertauscht (UNITS): jedes vertauschte Array sagt weiterhin "
           "\"nachts ist es dunkel\", zerstört wird nur die Ausrichtung auf diesen Monat.")))
    if steps:
        sections.append((
            "Hängt der Befund daran, wie genau die Tatzeit bekannt ist?",
            "\n".join(f"- Tatzeitraum bis {s.max_hours} h "
                      f"({numbers_de.thousands(s.counted)} Taten, {s.units} "
                      f"Einheiten): "
                      + ", ".join(f"{n} {v.label}" for n, v in sorted(s.verdicts.items()))
                      for s in steps)
            + ("\n\nEin Befund, der von der schärfsten bis zur unschärfsten Stufe hält, ist "
               "eine Aussage über die Stadt. Einer, der erst mit den unscharfen Akten "
               "auftaucht, ist eine Aussage über die Akten.")))
    if notes:
        sections.append(("Hinweise und Quellen", "\n".join(f"- {n}" for n in notes)))
    sections.append(("Begriffe", report.glossary_text(GLOSSARY)))
    window = reading.window
    span = f"{window[0].year}" if window and window[0].year == window[1].year else (
        f"{window[0].year}/{window[1].year}" if window else "")
    return report.report_text(
        f"Wann werden Fahrräder gestohlen? – Berlin {span}".rstrip(),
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
