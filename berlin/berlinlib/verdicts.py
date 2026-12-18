"""Layer 4: the core's verdicts in plain German, as a traffic light that works without colour.

The competition weights comprehensibility at 20 % and requires low-barrier presentation
(clause 7), so every verdict carries a **symbol and a text**; colour is a suggestion for a
front end and never the only carrier of meaning.

The wording follows the core's rules exactly, and says what each label does *not* mean:
"nicht nachweisbar" is the sentence people read as "there is no effect", and the whole point of
the framework is that the two are different.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from core.types import Verdict


@dataclass(frozen=True)
class Light:
    """One traffic-light step: a symbol, a short label and a sentence."""
    symbol: str
    label: str
    sentence: str
    colour: str                 # a hint for a front end, never the only carrier of meaning


#: The core's five verdict labels. `ABSENT_AT_ADEQUATE_POWER` is the one that makes this
#: framework different from a chart: a null statement that is allowed to be believed.
LIGHTS: Mapping[str, Light] = {
    "RECOVERABLE": Light(
        "++", "nachweisbar",
        "Der vermutete Effekt ist in diesen Daten nachweisbar: er zeigt sich auf "
        "zurückgehaltenen Daten und hält dem Zufallstest stand.", "grün"),
    "ABSENT_AT_ADEQUATE_POWER": Light(
        "--", "sicher nicht vorhanden",
        "Der vermutete Effekt kommt in diesen Daten nicht vor – und die Datenmenge hätte "
        "gereicht, um ihn zu finden, wenn es ihn gäbe.", "blau"),
    "UNDERPOWERED": Light(
        "?", "zu wenig Daten",
        "Diese Daten reichen nicht aus, um den Effekt zu belegen oder auszuschließen. "
        "Das ist keine Aussage über die Stadt, sondern über die Datenmenge.", "gelb"),
    "NON_IDENTIFIABLE": Light(
        "x", "nicht trennbar",
        "Der Effekt lässt sich in diesen Daten grundsätzlich nicht von anderen Einflüssen "
        "trennen – mehr Daten derselben Art ändern daran nichts.", "grau"),
    "NOT_EVALUATED": Light(
        "-", "nicht geprüft",
        "Die Prüfung konnte nicht laufen; der Grund steht daneben.", "grau"),
}

#: Why the planner did not run a task, in words.
REASONS: Mapping[str, str] = {
    "NO_CROSS_PAIR": "es gibt keine zwei unabhängigen Wiederholungen",
    "NO_HELD_OUT_GROUP": "es gibt keine zweite Gruppe, die zurückgehalten werden könnte",
    "NO_DISPERSION": "die Streuung zwischen Wiederholungen ist nicht schätzbar",
    "NO_PLANT": "für diese Hypothese ist keine Effektgröße definiert",
    "NO_MECHANISTIC_MODEL": "es gibt kein mechanistisches Modell für diese Größe",
    "NOT_APPLICABLE": "für diese Art von Evidenz nicht anwendbar",
    "UPSTREAM_FAILED": "ein vorgelagerter Rechenschritt ist fehlgeschlagen",
    "RECOVERABLE": "nicht nötig: der Effekt ist bereits nachweisbar",
}

#: Qualifiers the core attaches to a verdict.
MODIFIERS: Mapping[str, str] = {
    "TRANSFER_INCONSISTENT": "Der Effekt zeigt sich nicht in jeder zurückgehaltenen Teilmenge.",
    "TRANSFER_IMPRECISE": "Der Schätzbereich des Vorhersagegewinns schließt die Null ein.",
    "MULTINOMIAL_COMPATIBLE": "Die Wiederholungen streuen nicht stärker als reiner Zählzufall.",
    "RESOLUTION_LIMITED": "Die Hypothese wechselt feiner, als die Datenlage auflöst.",
    "WEAKLY_IDENTIFIED": "Die Größe ist nur schwach von anderen trennbar.",
    "POWER_FROM_FORECAST": "Die Trennschärfe ist berechnet, nicht simuliert.",
    "POWER_UNKNOWN": "Zur Trennschärfe liegt keine Schätzung vor.",
}

#: The framework's vocabulary, translated once, for the methodology page.
GLOSSARY: Mapping[str, str] = {
    "unit": "Einheit: das, worin gezählt wird (Zählstelle und Woche, Bezirk und Jahr)",
    "position": "Position: wo innerhalb der Einheit gezählt wird (Stunde, Tag, Altersjahr)",
    "replicate": "Wiederholung: eine zweite, unabhängige Messung derselben Einheit",
    "pseudo_replicate": "Teilmessung: zwei Hälften derselben Messung, keine Wiederholung",
    "gain": "Vorhersagegewinn: wie viel besser die Hypothese zurückgehaltene Zählungen "
            "vorhersagt, in nats je Zählung",
    "null": "Zufallstest: dieselbe Rechnung mit absichtlich vertauschter Hypothese",
    "strata": "Schichten: innerhalb welcher Gruppen der Zufallstest vertauschen darf",
    "power": "Trennschärfe: die Chance, einen Effekt dieser Größe zu finden, wenn es ihn gibt",
    "dispersion": "Streuung: wie stark sich zwei Wiederholungen über den reinen Zählzufall "
                  "hinaus unterscheiden",
    "thinning": "Ausdünnung: dieselbe Rechnung mit künstlich weniger Zählungen",
    "mde": "kleinster nachweisbarer Effekt: alles Kleinere bliebe in diesen Daten unsichtbar",
}


def light(verdict: Verdict) -> Light:
    """The traffic-light step of a verdict (an unknown label falls back to 'nicht geprüft')."""
    return LIGHTS.get(verdict.label, LIGHTS["NOT_EVALUATED"])


def reason_text(reason: str | None) -> str:
    """A skip reason in words; an unknown reason is passed through unchanged."""
    if reason is None:
        return ""
    return REASONS.get(reason, reason)


def modifier_texts(verdict: Verdict) -> list[str]:
    """The verdict's qualifiers in words, sorted so a report is stable."""
    return [MODIFIERS.get(m, m) for m in sorted(verdict.modifiers)]


def evidence_text(verdict: Verdict) -> str:
    """The numbers behind a verdict, in one line."""
    evidence = verdict.evidence
    parts = []
    if evidence.get("g_rw") is not None:
        parts.append(f"Vorhersagegewinn {float(evidence['g_rw']):+.3e} nats/Zählung")
    if evidence.get("p") is not None:
        parts.append(f"Zufallstest p = {float(evidence['p']):.4f}")
    if evidence.get("p_adjusted") is not None:
        parts.append(f"p (Holm-korrigiert) = {float(evidence['p_adjusted']):.4f}")
    if evidence.get("power") is not None:
        parts.append(f"Trennschärfe {float(evidence['power']):.2f}")
    if evidence.get("beta") is not None:
        parts.append(f"Streuung beta = {float(evidence['beta']):.3g}")
    return "; ".join(parts)


def describe(name: str, verdict: Verdict) -> str:
    """One readable block for a hypothesis: symbol, label, sentence, reason and qualifiers."""
    step = light(verdict)
    lines = [f"[{step.symbol}] {name}: {step.label}", f"    {step.sentence}"]
    if verdict.reason:
        lines.append(f"    Grund: {reason_text(verdict.reason)}")
    lines += [f"    Hinweis: {text}" for text in modifier_texts(verdict)]
    numbers = evidence_text(verdict)
    if numbers:
        lines.append(f"    {numbers}")
    return "\n".join(lines)
