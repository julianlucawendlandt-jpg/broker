"""Trajectories -> aligned strands: one position per step, one strand per field.

A run's position j is its j-th node run (execution order). Every field path seen at any step is
a strand; a step without the field holds N/A. The node name is the strand "node". Each strand
gets its own alphabet of at most 32 printable symbols ('.' is N/A), and each value becomes a
symbol by the first of these that leaves at most MAX_VALUES distinct values:

  raw      the value itself                                   "calculate", "true", "ocr"
  shape    digits -> 9, letter runs -> a                      27987.48 -> 99999.99
  form     the shape with runs of 9 collapsed                 27987.48 -> 9.9, 12,345.67 -> 9,9.9
  class    the text class (length, digits or text)            <text Mt>

so the form of a value (integer or decimals, a thousands separator, an error text) survives
while its size, which never repeats, does not. With more distinct values even then, the most
frequent ones keep a symbol and the rest share OTHER.

Strands are then cleaned, without losing information:

- constant strands (one symbol everywhere, or the same sequence in every run) are dropped;
- copies of the case input (a field that holds, at every step it appears, the value the case
  input has under the same name) are dropped: the case input is the case attribute;
- duplicates are merged: strands whose symbols correspond one to one at every position of every
  run carry the same information; the first (by name) is kept and the others are listed as its
  aliases.

Nothing here sees an outcome, so the encoding may be computed on every run before the split
into discovery and confirmation cases.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import trajectory

NA = "."
SYMBOLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
MAX_VALUES = 31                     # plus N/A: 32 symbols, the discovery modules' limit
OTHER = "<other>"
LEVELS = ("raw", "shape", "form", "class")
NODE = "node"


def value_key(value: Any) -> str:
    """The text a value is compared by: JSON-like (true, 3, 2.5, "x" as x)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    return str(value)


def shape(text: str) -> str:
    return re.sub(r"[^\W\d_]+", "a", re.sub(r"\d", "9", text))


def form(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"9+", "9", shape(text)))


def text_class(text: str) -> str:
    """`trajectory.text_class`, keeping a class the pull already put in place of long text."""
    return text if text.startswith("<text ") else trajectory.text_class(text)


REDUCE = {"raw": lambda t: t, "shape": shape, "form": form, "class": text_class}


@dataclass(frozen=True)
class StrandCode:
    name: str
    level: str                          # raw, shape, form or class
    legend: Mapping[str, str]           # symbol -> the (reduced) value it stands for
    sequences: tuple                    # one string per run
    aliases: tuple = ()                 # merged duplicates

    @property
    def alphabet(self) -> str:
        return "".join(sorted(self.legend, key=lambda s: (s != NA, SYMBOLS.find(s))))


@dataclass(frozen=True)
class Encoding:
    strands: Mapping[str, StrandCode]
    lengths: tuple                      # steps per run
    info: Mapping[str, Any] = field(default_factory=dict)


def _symbolise(values: Sequence[str]) -> tuple[str, dict[str, str], dict[str, str]]:
    """(level, value -> symbol, symbol -> reduced value) for the non-N/A values of one field."""
    for level in LEVELS:
        reduced = Counter(REDUCE[level](v) for v in values)
        if len(reduced) <= MAX_VALUES or level == "class":
            break
    ranked = sorted(reduced, key=lambda r: (-reduced[r], r))
    if len(ranked) > MAX_VALUES:
        keep = set(ranked[:MAX_VALUES - 1])
        ranked = ranked[:MAX_VALUES - 1] + [OTHER]
    else:
        keep = set(ranked)
    symbol_of_reduced = {r: SYMBOLS[j] for j, r in enumerate(ranked)}
    of_value = {}
    for v in set(values):
        r = REDUCE[level](v)
        of_value[v] = symbol_of_reduced[r if r in keep else OTHER]
    return level, of_value, {s: r for r, s in symbol_of_reduced.items()}


def _canonical(sequences: Sequence[str]) -> str:
    """The strand with its symbols renamed in order of first appearance (N/A included): two
    strands with equal canonical forms correspond one to one."""
    names: dict[str, str] = {}
    out = []
    for seq in sequences:
        out.append("".join(names.setdefault(ch, chr(33 + len(names))) for ch in seq))
    return hashlib.sha256("\n".join(out).encode("utf-8", "surrogatepass")).hexdigest()


def encode(trajectories: Sequence[Mapping[str, Any]]) -> Encoding:
    """The strands of these trajectories ({"steps": [{"node", "fields"}], "case_input"})."""
    runs = [[{NODE: step["node"], **{p.lstrip("."): v for p, v in step["fields"].items()}}
             for step in t["steps"]] for t in trajectories]
    lengths = tuple(len(r) for r in runs)
    paths = sorted({p for r in runs for step in r for p in step}, key=lambda p: (p != NODE, p))
    dropped: dict[str, list[str]] = {"constant": [], "case_input_copy": []}
    codes: dict[str, StrandCode] = {}
    for p in paths:
        present = [(i, j, value_key(step[p])) for i, r in enumerate(runs)
                   for j, step in enumerate(r) if p in step]
        copy_of = p.rsplit(".", 1)[-1]
        if copy_of != NODE and all(
                copy_of in trajectories[i].get("case_input", {})
                and value_key(trajectories[i]["case_input"][copy_of]) == v
                for i, _, v in present):
            dropped["case_input_copy"].append(p)
            continue
        level, of_value, legend = _symbolise([v for _, _, v in present])
        seqs = [[NA] * n for n in lengths]
        for i, j, v in present:
            seqs[i][j] = of_value[v]
        sequences = tuple("".join(s) for s in seqs)
        if len(set("".join(sequences))) <= 1 or len(set(sequences)) == 1:
            dropped["constant"].append(p)       # one symbol, or the same in every run
            continue
        used = set("".join(sequences))
        if NA in used:
            legend = {NA: "N/A", **legend}
        codes[p] = StrandCode(name=p, level=level, legend=legend, sequences=sequences)

    kept: dict[str, StrandCode] = {}
    first_of: dict[str, str] = {}
    aliases: dict[str, list[str]] = {}
    for name, code in codes.items():
        key = _canonical(code.sequences)
        if key in first_of:
            aliases[first_of[key]].append(name)
            continue
        first_of[key] = name
        aliases[name] = []
        kept[name] = code
    kept = {name: StrandCode(name=c.name, level=c.level, legend=c.legend,
                             sequences=c.sequences, aliases=tuple(aliases[name]))
            for name, c in kept.items()}
    info = {"fields": len(paths), "strands": len(kept),
            "merged_duplicates": sum(len(a) for a in aliases.values()),
            "dropped_constant": len(dropped["constant"]),
            "dropped_case_input_copies": sorted(dropped["case_input_copy"]),
            "levels": dict(Counter(c.level for c in kept.values()))}
    return Encoding(strands=kept, lengths=lengths, info=info)


def label(code: StrandCode, symbols: str) -> str:
    """The values a run of symbols of this strand stands for, joined by ' > '."""
    return " > ".join(code.legend.get(s, "?") for s in symbols)
