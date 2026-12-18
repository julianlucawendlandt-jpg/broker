"""Layer 4: the evaluation core's findings in plain German, as tables and as sentences.

`berlinlib.verdicts` does this for the recoverability core. The evaluation core (`evalcore`)
answers two different questions with the *same* five labels, so the labels are reused and the
sentences are not:

* a **slice finding** asks whether a property of the case explains the failures of one version
  ("the outer city misses the goal more often"),
* a **comparison** asks whether the success rate really changed from one version to the next
  ("2025 is better than 2024").

`RECOVERABLE` therefore means "this difference is real" here, not "an effect exists", and
`ABSENT_AT_ADEQUATE_POWER` means "a difference of delta* would have been found and was not" --
the statement that a dashboard of two percentages cannot make.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from evalcore.types import OVERALL, Comparison, EvalReport, SliceFinding, VersionSummary

from .verdicts import LIGHTS

#: What a slice finding's label means, in the words of an evaluation.
FINDING_TEXT: Mapping[str, str] = {
    "RECOVERABLE": "Dieser Teil der Stadt wird vom Modell zuverlässig schlechter (oder besser) "
                   "gestellt: der Unterschied hält dem Zufallstest stand und zeigt sich auf "
                   "zurückgehaltenen Fällen.",
    "ABSENT_AT_ADEQUATE_POWER": "Hier gibt es keinen Unterschied dieser Größe – und die "
                                "Datenmenge hätte gereicht, ihn zu finden.",
    "UNDERPOWERED": "Die Daten reichen nicht aus, um einen Unterschied zu belegen oder "
                    "auszuschließen.",
    "NON_IDENTIFIABLE": "Diese Eigenschaft ist von den Vergleichsmerkmalen nicht zu trennen.",
    "NOT_EVALUATED": "Die Prüfung konnte nicht laufen; der Grund steht daneben.",
}

#: What a comparison's label means.
COMPARISON_TEXT: Mapping[str, str] = {
    "RECOVERABLE": "Der Anteil hat sich zwischen den beiden Jahren nachweislich geändert.",
    "ABSENT_AT_ADEQUATE_POWER": "Der Anteil hat sich nicht um die gesetzte Mindestgröße "
                                "geändert – und eine solche Änderung wäre aufgefallen.",
    "UNDERPOWERED": "Ob sich der Anteil geändert hat, lässt sich aus diesen Zahlen nicht "
                    "entscheiden.",
    "NON_IDENTIFIABLE": "Die beiden Jahre sind nicht vergleichbar.",
    "NOT_EVALUATED": "Der Vergleich konnte nicht laufen; der Grund steht daneben.",
}

#: Qualifiers the evaluation core attaches to a verdict.
MODIFIERS: Mapping[str, str] = {
    "FAILS_MORE": "Innerhalb dieser Schicht wird das Ziel seltener erreicht.",
    "FAILS_LESS": "Innerhalb dieser Schicht wird das Ziel häufiger erreicht.",
    "OVERLAPS_SLICE": "Die Schicht überschneidet sich stark mit einer anderen; beide messen "
                      "weitgehend dasselbe.",
    "WEAKLY_IDENTIFIED": "Die Schicht ist von den Vergleichsmerkmalen nur schwach trennbar.",
    "REPEAT_INCONSISTENT": "Der Befund zeigt sich nicht in jedem Durchgang.",
    "SINGLE_RUN": "Es gibt nur einen Durchgang je Version, also keine Wiederholungsprüfung.",
    "BETWEEN_CASES_ONLY": "Das Merkmal ändert sich innerhalb eines Falls nie.",
    "SLICE_SPECIFIC": "Die Änderung betrifft diese Schicht deutlich anders als die übrigen "
                      "Fälle.",
    "REGRESSION": "Die Änderung ist eine Verschlechterung.",
    "IMPROVEMENT": "Die Änderung ist eine Verbesserung.",
}

SUMMARY_HEADER = ("version", "faelle", "datensaetze", "durchgaenge", "anteil_erreicht",
                  "ci_lo", "ci_hi", "gemischte_faelle", "icc")
RATE_HEADER = ("version", "schicht", "n_innen", "n_aussen", "anteil_innen", "ci_innen_lo",
               "ci_innen_hi", "anteil_aussen", "ci_aussen_lo", "ci_aussen_hi", "differenz",
               "ci_diff_lo", "ci_diff_hi")
FINDING_HEADER = ("version", "schicht", "verdict", "symbol", "ampel", "hinweise",
                  "anteil_innen", "anteil_aussen", "vorhersagegewinn", "ci_lo", "ci_hi",
                  "p", "p_holm", "trennschaerfe", "kleinste_erkennbare_differenz")
COMPARISON_HEADER = ("referenz", "kandidat", "bereich", "verdict", "symbol", "ampel",
                     "hinweise", "anteil_referenz", "anteil_kandidat", "differenz", "ci_lo",
                     "ci_hi", "p", "p_holm", "trennschaerfe",
                     "kleinste_erkennbare_differenz")


def _light(label: str) -> tuple[str, str]:
    light = LIGHTS.get(label)
    return (light.symbol, light.label) if light is not None else ("-", label)


def _modifier_text(modifiers: Sequence[str]) -> str:
    return " ".join(MODIFIERS.get(m, m) for m in sorted(modifiers))


def _value(evidence: Mapping[str, Any], key: str, default: Any = "") -> Any:
    got = evidence.get(key, default)
    return default if got is None else got


def _interval(evidence: Mapping[str, Any], key: str) -> tuple[Any, Any]:
    got = evidence.get(key)
    if isinstance(got, tuple | list) and len(got) == 2:
        return got[0], got[1]
    return "", ""


def summary_rows(summaries: Sequence[VersionSummary]) -> list[list[Any]]:
    return [[s.version, s.n_cases, s.n_records, s.n_runs, s.success_rate, s.ci[0], s.ci[1],
             "" if s.flaky_share is None else s.flaky_share,
             "" if s.icc is None else s.icc]
            for s in summaries]


def rate_rows(rates: Sequence[Any]) -> list[list[Any]]:
    return [[r.version, r.slice, r.n_in, r.n_out, r.rate_in, r.ci_in[0], r.ci_in[1],
             r.rate_out, r.ci_out[0], r.ci_out[1], r.diff, r.ci_diff[0], r.ci_diff[1]]
            for r in rates]


def finding_rows(findings: Sequence[SliceFinding]) -> list[list[Any]]:
    out = []
    for f in findings:
        evidence = f.verdict.evidence
        symbol, light = _light(f.verdict.label)
        low, high = _interval(evidence, "ci")
        out.append([f.version, f.slice, f.verdict.label, symbol, light,
                    _modifier_text(sorted(f.verdict.modifiers)),
                    _value(evidence, "rate_in"), _value(evidence, "rate_out"),
                    _value(evidence, "g"), low, high, _value(evidence, "p"),
                    _value(evidence, "p_adjusted"), _value(evidence, "power"),
                    _value(evidence, "mde")])
    return out


def comparison_rows(comparisons: Sequence[Comparison]) -> list[list[Any]]:
    out = []
    for c in comparisons:
        evidence = c.verdict.evidence
        symbol, light = _light(c.verdict.label)
        low, high = _interval(evidence, "ci")
        out.append([c.reference, c.candidate,
                    "insgesamt" if c.scope == OVERALL else c.scope,
                    c.verdict.label, symbol, light,
                    _modifier_text(sorted(c.verdict.modifiers)),
                    _value(evidence, "rate_reference"), _value(evidence, "rate_candidate"),
                    _value(evidence, "delta"), low, high, _value(evidence, "p"),
                    _value(evidence, "p_adjusted"), _value(evidence, "power"),
                    _value(evidence, "mde")])
    return out


def describe_finding(finding: SliceFinding) -> str:
    """One slice finding as two or three German sentences."""
    symbol, light = _light(finding.verdict.label)
    evidence = finding.verdict.evidence
    lines = [f"[{symbol}] {finding.slice} ({finding.version}): {light}",
             "    " + FINDING_TEXT.get(finding.verdict.label, "")]
    if finding.verdict.reason:
        lines.append(f"    Grund: {finding.verdict.reason}")
    rate_in, rate_out = evidence.get("rate_in"), evidence.get("rate_out")
    if isinstance(rate_in, float) and isinstance(rate_out, float):
        lines.append(f"    Ziel erreicht: {rate_in:.1%} innerhalb, {rate_out:.1%} außerhalb "
                     f"der Schicht ({(rate_in - rate_out) * 100:+.1f} Prozentpunkte)")
    extra = _modifier_text(sorted(finding.verdict.modifiers))
    if extra:
        lines.append(f"    {extra}")
    return "\n".join(lines)


def describe_comparison(comparison: Comparison) -> str:
    """One comparison as two or three German sentences."""
    symbol, light = _light(comparison.verdict.label)
    evidence = comparison.verdict.evidence
    scope = "insgesamt" if comparison.scope == OVERALL else f"Schicht {comparison.scope}"
    lines = [f"[{symbol}] {comparison.reference} -> {comparison.candidate}, {scope}: {light}",
             "    " + COMPARISON_TEXT.get(comparison.verdict.label, "")]
    if comparison.verdict.reason:
        lines.append(f"    Grund: {comparison.verdict.reason}")
    before, after = evidence.get("rate_reference"), evidence.get("rate_candidate")
    if isinstance(before, float) and isinstance(after, float):
        lines.append(f"    Ziel erreicht: {before:.1%} -> {after:.1%} "
                     f"({(after - before) * 100:+.1f} Prozentpunkte)")
    extra = _modifier_text(sorted(comparison.verdict.modifiers))
    if extra:
        lines.append(f"    {extra}")
    return "\n".join(lines)


def report_text(title: str, result: EvalReport, *,
                sections: Sequence[tuple[str, str]] = ()) -> str:
    """The readable part of an evaluation: the comparisons first, then the slices."""
    lines = [title, "=" * len(title), ""]
    for comparison in result.comparisons:
        lines += [describe_comparison(comparison), ""]
    for finding in result.findings:
        lines += [describe_finding(finding), ""]
    for heading, body in sections:
        lines += [heading, "-" * len(heading), body, ""]
    return "\n".join(lines).rstrip() + "\n"
