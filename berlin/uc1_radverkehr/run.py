"""Run use case 1 end to end and write its results.

    python -m uc1_radverkehr.run --years 2024 --out out/uc1

What it does, in order, and what each step writes:

1. builds the weather design and tests the hypotheses              -> verdicts.tsv, tasks.tsv
2. reports whether each null could move its hypothesis at all      -> beweglichkeit.tsv
3. builds the year design to measure dispersion and resolution     -> streuung.tsv, aufloesung.tsv
4. forecasts the campaign and prices it                            -> prognose.tsv, frontier.tsv
5. optionally re-runs the analysis at thinned depths               -> tiefenkurve.tsv
6. writes the provenance of every file it downloaded               -> provenance.json
7. writes the findings as German sentences                         -> bericht.txt

Nothing is cached in memory between runs; everything downloaded is cached on disk, so a second
run costs no traffic and produces the same numbers.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from berlinlib import numbers_de, report, verdicts
from berlinlib.cache import Cache
from berlinlib.errors import BerlinError
from core.types import ReplicatedCounts

from . import analysis, campaign, dataset, features, sources

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "cache"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out" / "uc1_radverkehr"

#: What the framework's words mean in this use case, added to the shared glossary.
GLOSSARY = (
    "Einheit hier: eine Zählstelle in einer Kalenderwoche",
    "Position hier: eine der 168 Stunden dieser Woche",
    "Schichten hier: nur Stunden derselben Uhrzeit derselben Woche",
    "Teilmessung hier: die zwei Fahrtrichtungen derselben Zählstelle",
)

#: The hypothesis the campaign is planned for: rain is the one a planner can act on, and the
#: one whose null has real leverage inside a week.
HEADLINE = features.RAIN


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uc1_radverkehr", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--years", type=int, nargs="+", default=[2024],
                        help="ISO years of the weather design (default: 2024)")
    parser.add_argument("--reference-years", type=int, nargs="+", default=[2023, 2024],
                        help="years of the year design, which measures dispersion and "
                             "resolution (at least two; default: 2023 2024)")
    parser.add_argument("--stations", nargs="*", default=None,
                        help="segment ids of the counting stations (default: all)")
    parser.add_argument("--directions", choices=dataset.DIRECTION_MODES, default=dataset.TOTAL,
                        help="total: both directions summed; pseudo: additionally each "
                             "direction as a PSEUDO replicate, which restricts the run to "
                             "stations that count both (default: total)")
    parser.add_argument("--hypotheses", nargs="+",
                        default=[features.RAIN, features.DARKNESS, features.HOLIDAY,
                                 features.SCHOOL],
                        help="which hypotheses to test")
    parser.add_argument("--effect", type=float, default=0.25,
                        help="the effect the campaign is planned for, as a log ratio between a "
                             "flagged and an unflagged hour (default: 0.25, about +28 %%)")
    parser.add_argument("--power-target", type=float, default=0.8)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--n-perm", type=int, default=analysis.DEFAULTS["n_perm"])
    parser.add_argument("--n-sim", type=int, default=analysis.DEFAULTS["n_sim"])
    parser.add_argument("--n-folds", type=int, default=analysis.DEFAULTS["n_folds"])
    parser.add_argument("--min-total", type=int, default=analysis.DEFAULTS["min_total"])
    parser.add_argument("--seed", type=int, default=analysis.DEFAULTS["seed"])
    parser.add_argument("--per-site", type=float, default=1200.0,
                        help="euro to equip one counting location (default: 1200)")
    parser.add_argument("--per-week", type=float, default=150.0,
                        help="euro per counting week and location (default: 150)")
    parser.add_argument("--quick", action="store_true",
                        help="fewer permutations and simulations: about a minute per "
                             "hypothesis instead of five, with coarser p-values")
    parser.add_argument("--depth-curve", action="store_true",
                        help="also re-run the analysis at thinned depths (slow)")
    parser.add_argument("--depth-fractions", type=float, nargs="+", default=[1.0, 0.5, 0.25, 0.1])
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def _settings(args: argparse.Namespace) -> dict:
    """The analysis settings of this run: the defaults, `--quick` if asked for, then whatever
    was given on the command line (a value left at its default does not override `--quick`)."""
    base = dict(analysis.QUICK if args.quick else analysis.DEFAULTS)
    given = {"alpha": args.alpha, "power_target": args.power_target, "n_folds": args.n_folds,
             "min_total": args.min_total, "seed": args.seed}
    for name, value in (("n_perm", args.n_perm), ("n_sim", args.n_sim)):
        if value != analysis.DEFAULTS[name]:
            given[name] = value
    return {**base, **given}


def build_weather_dataset(cache: Cache, args: argparse.Namespace) -> tuple:
    """(dataset, feature set, build report) of the weather design."""
    built = dataset.build_panel(cache, design=dataset.WEATHER, years=args.years,
                                station_ids=args.stations, directions=args.directions,
                                min_total=args.min_total)
    feature_set = features.build(cache, built.units, built.unit_ids, wanted=args.hypotheses)
    board = built.panel.keep(feature_set.unit_ids)
    data = board.build(covariates=feature_set.covariates, hypotheses=feature_set.hypotheses,
                       strata=feature_set.strata,
                       provenance={"use_case": "uc1_radverkehr", "design": dataset.WEATHER,
                                   "years": list(args.years)})
    return data, feature_set, built


def build_reference_dataset(cache: Cache, args: argparse.Namespace) -> tuple:
    """(dataset, build report) of the year design, or (None, None) if it cannot be built."""
    years = sorted(set(args.reference_years))
    if len(years) < 2:
        return None, None
    built = dataset.build_panel(cache, design=dataset.YEARS, years=years,
                                station_ids=args.stations, directions=dataset.TOTAL,
                                min_total=args.min_total)
    data = built.panel.build(
        covariates=features.baseline(built.unit_ids),
        provenance={"use_case": "uc1_radverkehr", "design": dataset.YEARS, "years": years})
    return data, built


def reference_numbers(data: ReplicatedCounts, settings: dict) -> tuple:
    """(dispersion, resolution) measured on the year design, by the core's own tasks.

    Here the years really are independent repetitions of the same measurement, so the run uses
    evidence held out **across replicates**: the dispersion is then the one between repetitions
    of the same station-week, which is exactly the number the forecast needs.
    """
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
    say("1/6  Zähldaten lesen und Wochenprofile bilden ...")
    data, feature_set, built = build_weather_dataset(cache, args)
    say("     " + built.report.summary())
    notes += list(built.report.notes) + list(feature_set.notes)
    for name, why in feature_set.dropped.items():
        notes.append(f"Hypothese {name} entfällt: {why}")

    say("2/6  Hypothesen prüfen (eine Rechnung je Zufallstest) ...")
    result = analysis.analyse(data, list(feature_set.hypotheses), settings=settings)

    say("3/6  Streuung und Auflösung aus dem Jahresvergleich ...")
    reference, reference_built = build_reference_dataset(cache, args)
    dispersion, resolution_result = (None, None)
    if reference is not None:
        say("     " + reference_built.report.summary())
        dispersion, resolution_result = reference_numbers(reference, settings)
    beta, beta_source = _beta(dispersion, result)
    say(f"     beta = {beta:.4g} (Quelle: {beta_source})")

    say("4/6  Kampagne prognostizieren und bepreisen ...")
    prices = campaign.CampaignPrices(per_site=args.per_site, per_week=args.per_week)
    headline = HEADLINE if HEADLINE in feature_set.hypotheses else (
        next(iter(feature_set.hypotheses), None))
    forecast = front = None
    if headline is None:
        notes.append("Keine Hypothese verfügbar: die Kampagnenplanung entfällt")
    else:
        forecast = campaign.forecast(
            data, headline, beta=beta, effect=args.effect,
            covariates=campaign.default_covariates(), n_folds=args.n_folds,
            alpha=args.alpha, power_target=args.power_target)
        front = campaign.frontier(
            data, headline, beta=beta, effect=args.effect,
            covariates=campaign.default_covariates(), n_folds=args.n_folds, prices=prices,
            alpha=args.alpha, power_target=args.power_target)
        say("     " + front.summary())

    steps = []
    if args.depth_curve and headline is not None:
        say("5/6  Analyse bei ausgedünnter Tiefe wiederholen ...")
        steps = campaign.depth_curve(data, [headline], fractions=args.depth_fractions,
                                     settings=settings, seed=args.seed)
    else:
        say("5/6  Tiefenkurve übersprungen (--depth-curve schaltet sie ein)")

    say("6/6  Ergebnisse schreiben ...")
    written = write_outputs(out, cache, args, data, feature_set, built, result, dispersion,
                            resolution_result, beta, beta_source, forecast, front, steps,
                            notes, reference_built)
    say(f"     {len(written)} Dateien in {out}")
    say(f"fertig in {time.time() - started:.0f} s")
    return 0


def _beta(dispersion: object, result: analysis.AnalysisResult) -> tuple[float, str]:
    """The dispersion the forecast uses, preferring the one measured between years."""
    if dispersion is not None:
        return float(dispersion.beta), "Jahresvergleich (zwei unabhängige Wiederholungen)"
    measured = result.dispersion()
    if measured is not None:
        return float(measured.beta), "Profile der zurückgehaltenen Zählstellen"
    return float("inf"), "keine Messung; multinomial angenommen"


def write_outputs(out: Path, cache: Cache, args: argparse.Namespace,
                  data: ReplicatedCounts, feature_set: features.FeatureSet,
                  built: dataset.WeeklyPanel, result: analysis.AnalysisResult,
                  dispersion: object, resolution_result: object, beta: float, beta_source: str,
                  forecast: campaign.Forecast | None, front: campaign.Frontier | None,
                  steps: Sequence[campaign.DepthStep], notes: Sequence[str],
                  reference_built: dataset.WeeklyPanel | None) -> list[Path]:
    """Every output file of one run."""
    names = list(feature_set.hypotheses)
    written = [
        report.write_table(out / "verdicts.tsv", report.VERDICT_HEADER,
                           report.verdict_rows(_merged(result), names)),
        report.write_table(out / "tasks.tsv", ("pass", *report.TASK_HEADER),
                           [[step.name, *row] for step, _spec, res in result.results
                            for row in report.task_rows(res)]),
        report.write_table(out / "beweglichkeit.tsv", report.LEVERAGE_HEADER,
                           report.leverage_rows(result.leverages)),
        report.write_table(out / "zaehlstellen.tsv",
                           ("segment_id", "name", "bezirk", "richtungen", "erste_daten",
                            "status"),
                           [[s.segment_id, s.name, s.district, "+".join(s.directions),
                             s.first_data, s.status] for s in built.stations.values()]),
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
    if forecast is not None:
        written.append(report.write_table(
            out / "prognose.tsv", tuple(forecast.as_dict()), [list(forecast.as_dict().values())]))
    if front is not None:
        written.append(report.write_table(out / "frontier.tsv", campaign.FRONTIER_HEADER,
                                          front.rows()))
    if steps:
        written.append(report.write_table(out / "tiefenkurve.tsv", campaign.DEPTH_HEADER,
                                          [row for s in steps for row in s.as_rows()]))
    written.append(report.write_json(out / "provenance.json", report.provenance(
        cache, use_case="uc1_radverkehr", result=_merged(result),
        sources={"radzaehldaten": sources.ATTRIBUTION, **sources.source_record()},
        settings={**vars(args), "beta": beta, "beta_quelle": beta_source,
                  "cache": str(args.cache), "out": str(args.out),
                  "passes": result.provenance(),
                  "aufbau": built.report.as_dict(),
                  "aufbau_jahresvergleich": (reference_built.report.as_dict()
                                             if reference_built else None),
                  "merkmale": feature_set.as_dict()},
        notes=list(notes))))
    written.append(report.write_text(out / "bericht.txt",
                                     _report_text(args, data, built, result, beta, beta_source,
                                                  forecast, front, steps, notes)))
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


def _report_text(args: argparse.Namespace, data: ReplicatedCounts,
                 built: dataset.WeeklyPanel, result: analysis.AnalysisResult, beta: float,
                 beta_source: str, forecast: campaign.Forecast | None,
                 front: campaign.Frontier | None, steps: Sequence[campaign.DepthStep],
                 notes: Sequence[str]) -> str:
    prices_currency = front.prices.currency if front is not None else "EUR"
    sections = [
        ("Datenlage", "\n".join([
            built.report.summary(),
            campaign.reference_note(data),
            (f"Streuung zwischen Wiederholungen: beta = {beta:.4g} ({beta_source}). "
             "Je größer beta, desto ähnlicher sind zwei Wiederholungen derselben Einheit."),
        ])),
        ("Kann der Zufallstest die Hypothese überhaupt bewegen?", "\n".join(
            f"- {x.hypothesis} unter {x.null}: "
            f"{x.within_strata:.0%} der Schichten sind beweglich, "
            f"{x.between_units:.0%} der Einheiten unterscheiden sich"
            + ("" if x.usable else "  -> nicht testbar, die Hypothese wäre leer")
            for x in result.leverages)
         + "\n\nEine Hypothese, die sich innerhalb einer Woche zu jeder Uhrzeit kaum ändert "
           "(Dunkelheit, Ferien), kann der Schichten-Zufallstest nicht bewegen; sie wird "
           "deshalb zwischen ganzen Wochen derselben Zählstelle vertauscht (UNITS)."),
    ]
    if forecast is not None:
        mde = ("nicht erreichbar" if forecast.mde is None
               else f"{forecast.mde:.3f} (Faktor {pow(2.718281828, forecast.mde):.2f})")
        needed = ("mehr als das Raster erlaubt" if forecast.required_units is None
                  else f"{forecast.required_units} Zählstellenwochen")
        sections.append(("Wie viel Zählen braucht es?", "\n".join([
            (f"Geplanter Effekt: Log-Verhältnis {forecast.effect:.2f} zwischen einer "
             "markierten und einer nicht markierten Stunde."),
            (f"Trennschärfe mit den vorhandenen {forecast.units} Zählstellenwochen: "
             f"{forecast.power:.2f}."),
            f"Kleinster nachweisbarer Effekt bei dieser Datenmenge: {mde}.",
            f"Benötigte Datenmenge für Trennschärfe {args.power_target:.0%}: {needed}.",
            f"Auch beliebig langes Zählen an denselben Stellen erreicht höchstens "
            f"{forecast.saturated_power:.2f} – "
            + ("das Ziel ist damit erreichbar." if forecast.depth_can_reach_target
               else "das Ziel ist mit Tiefe allein nicht erreichbar, es braucht mehr Orte."),
        ])))
    if front is not None:
        best = "\n".join(f"- {d.describe(prices_currency)}" for d in front.designs[:10])
        sections.append(("Kosten und Trennschärfe", front.summary() + "\n\n" + best))
    if steps:
        sections.append(("Gemessen statt prognostiziert: Analyse bei weniger Zählungen",
                         "\n".join(
                             f"- {s.fraction:.0%} der Zählungen "
                             f"({numbers_de.thousands(s.counts)}): "
                             + ", ".join(f"{n} {verdicts.LIGHTS[v].label}"
                                         for n, v in sorted(s.verdicts.items()))
                             for s in steps)))
    if notes:
        sections.append(("Hinweise und Quellen", "\n".join(f"- {n}" for n in notes)))
    sections.append(("Begriffe", report.glossary_text(GLOSSARY)))
    return report.report_text(
        f"Wie lange muss Berlin zählen? – Radverkehr {'/'.join(str(y) for y in args.years)}",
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
