"""Run use case 6 end to end and write its results.

    python -m uc6_vornamen.run --years 2017 2018 2019 2020 2021 2022 2023 --out out/uc6

What it does, in order, and what each step writes:

1. reads the published cohorts and counts what is visible   -> zensur.tsv, standesaemter.tsv
2. tests the hypotheses on the latest cohort                -> verdicts.tsv, tasks.tsv,
                                                               beweglichkeit.tsv, namen.tsv
3. measures dispersion and reproducibility over the cohorts -> streuung.tsv, aufloesung.tsv
4. repeats the analysis under four readings of the
   suppressed cells                                         -> zensurszenarien.tsv
5. writes the provenance and the findings as German
   sentences                                                -> provenance.json, bericht.txt

Steps 1 and 4 are the point of this use case. The published lists suppress every cell with at
most one child, and the share that disappears is not small; step 1 measures it, step 4 shows
whether the answer depends on it.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from berlinlib import numbers_de, report
from berlinlib.cache import Cache
from berlinlib.errors import BerlinError
from core.types import ReplicatedCounts

from . import analysis, dataset, features, sources

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "cache"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out" / "uc6_vornamen"

#: The years counted by default: every year whose counts are per name position, up to the last
#: one published when this was written. `--years` overrides it.
DEFAULT_YEARS = tuple(range(sources.POSITION_FROM, 2024))

#: How many names the name table lists, largest first.
TOP_NAMES = 50

#: What the framework's words mean in this use case, added to the shared glossary.
GLOSSARY = (
    "Einheit hier: ein Vorname mit einem Geschlecht, zum Beispiel Marie/w",
    "Position hier: eines der zwölf Standesämter, in denen die Geburt beurkundet wurde",
    ("Gruppe hier: der Anfangsbuchstabe des Namens – zurückgehaltene Evidenz sind Buchstaben, "
     "die die Anpassung nie gesehen hat"),
    "Namensnennung: eine Nennung eines Vornamens; ein Kind mit drei Vornamen ergibt ab 2017 drei",
    ("Zensur hier: Zellen mit höchstens einem Kind sind aus den Bezirkslisten entfernt; ihre "
     "Summe ist berlinweit bekannt, ihr Ort nicht"),
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uc6_vornamen", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--years", type=int, nargs="+", default=list(DEFAULT_YEARS),
                        help="the cohorts to read (default: 2017 … 2023)")
    parser.add_argument("--reference-year", type=int, default=None,
                        help="the cohort the hypotheses are built from (default: the year "
                             "before the analysed one)")
    parser.add_argument("--hypotheses", nargs="+", default=list(features.ALL_HYPOTHESES),
                        choices=list(features.ALL_HYPOTHESES),
                        help="which hypotheses to test")
    parser.add_argument("--censoring", default=dataset.IGNORE, choices=list(dataset.SCENARIOS),
                        help="how the main analysis reads the suppressed cells "
                             "(default: IGNORIEREN, i.e. as published)")
    parser.add_argument("--scenarios", nargs="+", default=list(dataset.SCENARIOS),
                        choices=list(dataset.SCENARIOS),
                        help="the readings the ablation compares")
    parser.add_argument("--skip-censoring", action="store_true",
                        help="do not repeat the analysis under the other readings")
    parser.add_argument("--power-target", type=float, default=0.8)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--delta-star", type=float, default=analysis.DEFAULTS["delta_star"])
    parser.add_argument("--n-perm", type=int, default=analysis.DEFAULTS["n_perm"])
    parser.add_argument("--n-sim", type=int, default=analysis.DEFAULTS["n_sim"])
    parser.add_argument("--n-folds", type=int, default=analysis.DEFAULTS["n_folds"])
    parser.add_argument("--min-total", type=int, default=analysis.DEFAULTS["min_total"],
                        help="fewest name-givings a name must have to be a unit (default: 20)")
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
             "min_total": args.min_total, "delta_star": args.delta_star, "seed": args.seed}
    for name, value in (("n_perm", args.n_perm), ("n_sim", args.n_sim)):
        if value != analysis.DEFAULTS[name]:
            given[name] = value
    return {**base, **given}


def reference_numbers(data: ReplicatedCounts, settings: dict) -> tuple:
    """(dispersion, resolution) measured on the cohort design, by the core's own tasks."""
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
    say("1/5  Jahrgänge lesen ...")
    read = sources.cohorts(cache, args.years, refresh=args.refresh)
    for year in sorted(read):
        say("     " + read[year].summary())

    say("2/5  Hypothesen am jüngsten Jahrgang prüfen ...")
    data, feature_set, built = analysis.prepare(
        read, design=dataset.KOHORTE, years=args.years, reference_year=args.reference_year,
        censoring=args.censoring, min_total=args.min_total, wanted=args.hypotheses)
    say("     " + built.report.summary())
    notes += list(built.report.notes) + list(feature_set.notes)
    result = analysis.analyse(data, list(feature_set.hypotheses), settings=settings)

    say("3/5  Streuung und Reproduzierbarkeit über die Jahrgänge ...")
    dispersion = resolution_result = None
    reference_built = None
    try:
        reference, _features, reference_built = analysis.prepare(
            read, design=dataset.JAHRGAENGE, years=args.years, censoring=args.censoring,
            min_total=args.min_total, wanted=())
    except BerlinError as error:
        notes.append(f"Der Jahrgangsvergleich entfällt: {error}")
        reference = None
    if reference is not None:
        say("     " + reference_built.report.summary())
        dispersion, resolution_result = reference_numbers(reference, settings)
        if dispersion is not None:
            say(f"     beta = {dispersion.beta:.4g} "
                f"(multinomial kompatibel: {dispersion.multinomial_compatible})")

    steps: list[analysis.CensoringStep] = []
    if args.skip_censoring:
        say("4/5  Zensurszenarien übersprungen (--skip-censoring)")
    elif not feature_set.hypotheses:
        say("4/5  Zensurszenarien übersprungen (keine Hypothese gebildet)")
    else:
        say("4/5  Dieselbe Analyse unter vier Lesarten der entfernten Zellen ...")

        def report_step(step: analysis.CensoringStep) -> None:
            labels = ", ".join(f"{n}: {v.label}" for n, v in sorted(step.verdicts.items()))
            say(f"     {step.scenario} (+{step.added} Nennungen, {step.units} Namen): {labels}")

        steps = analysis.censoring_curve(
            read, list(feature_set.hypotheses), scenarios=args.scenarios, years=args.years,
            reference_year=args.reference_year, settings=settings, on_step=report_step)

    say("5/5  Ergebnisse schreiben ...")
    written = write_outputs(out, cache, args, read, feature_set, built, result, dispersion,
                            resolution_result, reference_built, steps, notes)
    say(f"     {len(written)} Dateien in {out}")
    say(f"fertig in {time.time() - started:.0f} s")
    return 0


def write_outputs(out: Path, cache: Cache, args: argparse.Namespace,
                  read: Mapping[int, sources.Cohort], feature_set: features.FeatureSet,
                  built: dataset.OfficePanel, result: analysis.AnalysisResult,
                  dispersion: object, resolution_result: object,
                  reference_built: dataset.OfficePanel | None,
                  steps: Sequence[analysis.CensoringStep], notes: Sequence[str]) -> list[Path]:
    """Every output file of one run."""
    names = list(feature_set.hypotheses)
    written = [
        report.write_table(out / "zensur.tsv",
                           ("jahr", "namen", "sichtbar", "entfernt_mit_namen",
                            "entfernt_ohne_namen", "gesamt", "anteil_sichtbar",
                            "stellen_gezaehlt"),
                           [[year, len(c.visible), c.visible_total, c.censored_total,
                             c.unique_total, c.total, c.visible_share, c.positions_counted]
                            for year, c in sorted(read.items())]),
        report.write_table(out / "standesaemter.tsv",
                           ("standesamt", "jahr", "nennungen", "anteil"),
                           _office_rows(read)),
        report.write_table(out / "verdicts.tsv", report.VERDICT_HEADER,
                           report.verdict_rows(_merged(result), names)),
        report.write_table(out / "tasks.tsv", ("pass", *report.TASK_HEADER),
                           [[step.name, *row] for step, _spec, res in result.results
                            for row in report.task_rows(res)]),
        report.write_table(out / "beweglichkeit.tsv", report.LEVERAGE_HEADER,
                           report.leverage_rows(result.leverages)),
        report.write_table(out / "namen.tsv",
                           ("name", "geschlecht", "nennungen", "staerkstes_standesamt",
                            "anteil_dort", "erwartet_dort"),
                           _name_rows(built)),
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
        written.append(report.write_table(out / "zensurszenarien.tsv",
                                          analysis.CENSORING_HEADER,
                                          [row for s in steps for row in s.as_rows()]))
    written.append(report.write_json(out / "provenance.json", report.provenance(
        cache, use_case="uc6_vornamen", result=_merged(result),
        sources=sources.source_record(read),
        settings={**vars(args), "cache": str(args.cache), "out": str(args.out),
                  "passes": result.provenance(),
                  "aufbau": built.report.as_dict(),
                  "aufbau_jahrgaenge": (reference_built.report.as_dict()
                                        if reference_built is not None else None),
                  "merkmale": feature_set.as_dict()},
        notes=list(notes))))
    written.append(report.write_text(out / "bericht.txt",
                                     _report_text(read, feature_set, built, result, dispersion,
                                                  resolution_result, steps, notes)))
    return written


def _office_rows(read: Mapping[int, sources.Cohort]) -> list[list[object]]:
    """One row per office and year: how many name-givings it registered."""
    rows = []
    for office in dataset.OFFICE_AXIS:
        for year, cohort in sorted(read.items()):
            count = cohort.per_office.get(office, 0)
            total = cohort.visible_total or 1
            rows.append([office, year, count, count / total])
    return rows


def _name_rows(built: dataset.OfficePanel) -> list[list[object]]:
    """The largest names of the analysed cohort, with the office they lean to most.

    `erwartet_dort` is what the office's overall size alone would predict. The two columns next
    to each other are the shortest possible statement of what the axis is: a name "belongs" to
    the office that registered it, and that office is a hospital's.
    """
    cohort = built.cohorts[max(built.report.years)]
    totals = {office: cohort.per_office.get(office, 0) for office in dataset.OFFICE_AXIS}
    grand = sum(totals.values()) or 1
    rows = []
    for unit in built.unit_ids:
        name, sex = sources.split_unit(unit)
        counts = cohort.counts_of(name, sex)
        total = sum(counts.values())
        if not total:
            continue
        office = max(dataset.OFFICE_AXIS, key=lambda o: (counts.get(o, 0), o))
        rows.append([name, sex, total, office, counts.get(office, 0) / total,
                     totals[office] / grand])
    rows.sort(key=lambda row: (-row[2], row[0]))
    return rows[:TOP_NAMES]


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


def _report_text(read: Mapping[int, sources.Cohort], feature_set: features.FeatureSet,
                 built: dataset.OfficePanel, result: analysis.AnalysisResult,
                 dispersion: object, resolution_result: object,
                 steps: Sequence[analysis.CensoringStep], notes: Sequence[str]) -> str:
    years = sorted(read)
    hidden = sum(read[y].censored_total + read[y].unique_total for y in years)
    total = sum(read[y].total for y in years) or 1
    biggest = max(dataset.OFFICE_AXIS, key=lambda o: read[years[-1]].per_office.get(o, 0))
    smallest = min(dataset.OFFICE_AXIS, key=lambda o: read[years[-1]].per_office.get(o, 0))
    latest = read[years[-1]]
    lines = [built.report.summary(),
             (f"Über die Jahrgänge {years[0]}–{years[-1]} sind "
              f"{numbers_de.thousands(hidden)} von {numbers_de.thousands(total)} "
              f"Namensnennungen ({hidden / total:.1%}) auf Bezirksebene unsichtbar: entweder "
              "nur berlinweit mit Namen oder nur als Zahl ohne Namen."),
             (f"Im Jahrgang {years[-1]} beurkundete das Standesamt {biggest} "
              f"{numbers_de.thousands(latest.per_office.get(biggest, 0))} Namensnennungen, das "
              f"von {smallest} "
              f"{numbers_de.thousands(latest.per_office.get(smallest, 0))} – ein Verhältnis, "
              "das Geburtskliniken abbildet und keine Wohnorte.")]
    if dispersion is not None:
        lines.append(
            f"Streuung desselben Namens zwischen den Jahrgängen: beta = {dispersion.beta:.4g} "
            f"(95 %: {dispersion.ci[0]:.4g} … {dispersion.ci[1]:.4g}, "
            f"{dispersion.pairs_used} Paare). "
            + ("Zwei Jahrgänge streuen nicht stärker als reiner Zählzufall."
               if dispersion.multinomial_compatible
               else "Zwei Jahrgänge streuen nachweislich stärker als reiner Zählzufall."))
    sections = [("Datenlage", "\n".join(lines))]
    sections.append((
        "Kann der Zufallstest die Hypothese überhaupt bewegen?",
        "\n".join(f"- {x.hypothesis} unter {x.null}: maßgebliche Beweglichkeit "
                  f"{x.decisive:.0%} ({x.within_units:.0%} innerhalb der Einheiten, "
                  f"{x.between_units:.0%} zwischen ihnen)"
                  + ("" if x.usable else "  -> nicht testbar, die Hypothese wäre leer")
                  for x in result.leverages)
        + ("\n\nJede Einheit trägt ein eigenes Array, geprüft wird die Ausrichtung zwischen "
           "einem Namen und seiner eigenen Vergangenheit. Der UNITS-Zufallstest vertauscht "
           "ganze Profile zwischen Namen und zerstört genau diese Ausrichtung.")))
    if steps:
        sections.append((
            "Hängt der Befund daran, wie die entfernten Zellen gelesen werden?",
            "\n".join(f"- {s.scenario} (+{numbers_de.thousands(s.added)} Nennungen verteilt, "
                      f"{s.unplaceable} nicht "
                      f"platzierbar, {s.units} Namen): "
                      + ", ".join(f"{n} {v.label}" for n, v in sorted(s.verdicts.items()))
                      for s in steps)
            + ("\n\nKein Szenario ist die Wahrheit. Ein Befund, der unter allen vieren gleich "
               "ausfällt, hängt nicht an der Unterdrückung; einer, der wechselt, ist eine "
               "Aussage über die Unterdrückung.")))
    if feature_set.dropped:
        sections.append(("Nicht gebildet",
                         "\n".join(f"- {k}: {v}" for k, v in sorted(
                             feature_set.dropped.items(), key=lambda kv: str(kv[0])))))
    if notes:
        sections.append(("Hinweise und Quellen",
                         "\n".join(f"- {n}" for n in [*notes, sources.ATTRIBUTION])))
    sections.append(("Begriffe", report.glossary_text(GLOSSARY)))
    return report.report_text(
        f"Was verrät ein Vorname über den Bezirk? – Berlin {years[0]}–{years[-1]}",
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
