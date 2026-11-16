"""Learned artifacts and learned features (discovery spec section 5): the closed set of artifact
kinds, their checks, the deterministic scorers and the exclusion rule (invariant I-1).

An artifact is JSON data: `kmer_set`, `pwm`, `shapelet` or `gapped_pair` (discovery modules
spec 5.2), each with `kind`, `schema: 1` and an optional `window`. A first-party scorer turns it
into one float per unit sequence; nothing a discovery module returns is ever executed (I-3). A
learned feature file wraps one artifact with the discovery run it came from; `score_feature`
gives NaN with a drop reason to every unit of that run's training-unit set unless the run was
outcome-blind.

Sequences are read over an alphabet of 1 .. 32 printable ASCII symbols: the pipeline's is
ALPHABET (A, C, G, T); checks and scorers take another for discovery modules, which know no
alphabet of their own. A lower-case letter reads as its upper case unless the alphabet holds it.
Any other character is an unknown symbol: no pattern containing it matches, it adds 0 to a PWM
score, and its one-hot vector is all zero.
"""
from __future__ import annotations

import functools
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .spec import ORIGIN_STATUSES, RUN_ID
from .unitset import UnitSet

ALPHABET = "ACGT"
MAX_ALPHABET = 32                             # 32^12 still fits a 64-bit k-mer code
KNOWN_KINDS = frozenset({"kmer_set", "pwm", "shapelet", "gapped_pair"})
ARTIFACT_SCHEMA = 1
FILE_SCHEMA = 2
MAX_FILE_BYTES = 1 << 20
MAX_LABEL = 80
USED_FOR_DISCOVERY = "USED_FOR_DISCOVERY"
SEQ_TOO_SHORT = "SEQ_TOO_SHORT"
CANONICAL_KEY = re.compile(r"[!-~]{1,128}\Z")      # printable ASCII, no whitespace

_KMER_K = (1, 12)
_PAIR_PATTERN = (1, 12)
_MAX_GAP = 1000
_MODULUS = (2, 12)
_MAX_KMERS = 4096
_PWM_LENGTH = (4, 40)
_SHAPELET_LENGTH = (3, 64)
_DILATION = (1, 8)
_MAX_SHAPELET_SPAN = 256


def alphabet_problems(alphabet: str) -> list[str]:
    """Why `alphabet` is not 1 .. MAX_ALPHABET distinct printable ASCII symbols."""
    if not (isinstance(alphabet, str) and 1 <= len(alphabet) <= MAX_ALPHABET
            and all("!" <= c <= "~" for c in alphabet) and len(set(alphabet)) == len(alphabet)):
        return [f"alphabet {alphabet!r}: needs 1 .. {MAX_ALPHABET} distinct printable ASCII "
                "symbols"]
    return []


@functools.lru_cache(maxsize=16)
def _codes(alphabet: str) -> np.ndarray:
    """Byte -> symbol code (0 .. len - 1), len(alphabet) for an unknown symbol."""
    table = np.full(256, len(alphabet), dtype=np.int16)
    for k, c in enumerate(alphabet):
        if c.lower() not in alphabet:
            table[ord(c.lower())] = k
    for k, c in enumerate(alphabet):
        table[ord(c)] = k
    table.setflags(write=False)
    return table


# --- Checks ------------------------------------------------------------------------------------

def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return (isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v))


def _keys(data: Mapping, required: Sequence[str], optional: Sequence[str], path: str) -> list[str]:
    problems = [f"{path}.{k}: missing" for k in required if k not in data]
    problems += [f"{path}.{k}: unknown key" for k in data if k not in required
                 and k not in optional]
    return problems


def _window_problems(window: Any, path: str) -> list[str]:
    if not isinstance(window, dict):
        return [f"{path}: must be a mapping"]
    problems = _keys(window, ("anchor", "start", "end"), (), path)
    if problems:
        return problems
    anchor, start, end = window["anchor"], window["start"], window["end"]
    if anchor not in ("start", "end"):
        return [f"{path}.anchor: {anchor!r} is not start or end"]
    if not _is_int(start) or not (end is None or _is_int(end)):
        return [f"{path}: start must be an integer and end an integer or null"]
    if anchor == "start" and (start < 0 or (end is not None and end <= start)):
        return [f"{path}: with anchor start, 0 <= start < end"]
    if anchor == "end" and (start >= 0 or (end is not None and not start < end <= 0)):
        return [f"{path}: with anchor end, start < end <= 0 (end null is 0)"]
    return []


def _matrix_problems(value: Any, length: tuple[int, int], width: int, path: str) -> list[str]:
    if not (isinstance(value, list) and all(isinstance(r, list) for r in value)):
        return [f"{path}: must be a list of rows"]
    if not length[0] <= len(value) <= length[1]:
        return [f"{path}: {len(value)} rows, not {length[0]} .. {length[1]}"]
    if any(len(r) != width for r in value):
        return [f"{path}: every row needs {width} entries, one per letter"]
    if not all(_is_number(x) for r in value for x in r):
        return [f"{path}: entries must be finite numbers"]
    return []


def _aggregate_problems(artifact: Mapping, choices: tuple[str, str], path: str) -> list[str]:
    aggregate = artifact.get("aggregate")
    if aggregate not in choices:
        return [f"{path}.aggregate: {aggregate!r} is not one of {list(choices)}"]
    if aggregate == choices[1] and not _is_number(artifact.get("threshold")):
        return [f"{path}.threshold: a finite number is required with aggregate {choices[1]}"]
    if aggregate == choices[0] and "threshold" in artifact:
        return [f"{path}.threshold: only aggregate {choices[1]} takes a threshold"]
    return []


def validate_artifact(artifact: Any, alphabet: str = ALPHABET, path: str = "artifact") -> list[str]:
    """Every way the artifact breaks its kind's schema and limits (empty if none)."""
    if not isinstance(artifact, dict):
        return [f"{path}: must be a mapping"]
    kind = artifact.get("kind")
    if kind not in KNOWN_KINDS:
        return [f"{path}.kind: {kind!r} is not one of {sorted(KNOWN_KINDS)}"]
    fields = {"kmer_set": (("k", "kmers", "mode"), ()),
              "pwm": (("alphabet", "log_odds", "aggregate"), ("threshold",)),
              "shapelet": (("encoding", "values", "dilation", "aggregate"), ("threshold",)),
              "gapped_pair": (("a", "b", "gap_min", "gap_max", "modulus", "residue",
                               "aggregate"), ())}
    required, optional = fields[kind]
    problems = _keys(artifact, ("kind", "schema", *required), ("window", *optional), path)
    if problems:
        return problems
    if artifact["schema"] != ARTIFACT_SCHEMA or not _is_int(artifact["schema"]):
        problems.append(f"{path}.schema: must be {ARTIFACT_SCHEMA}")
    if "window" in artifact:
        problems += _window_problems(artifact["window"], f"{path}.window")
    if kind == "kmer_set":
        k, kmers = artifact["k"], artifact["kmers"]
        if not (_is_int(k) and _KMER_K[0] <= k <= _KMER_K[1]):
            problems.append(f"{path}.k: {k!r} is not an integer in {_KMER_K[0]} .. {_KMER_K[1]}")
        elif not (isinstance(kmers, list) and 1 <= len(kmers) <= _MAX_KMERS):
            problems.append(f"{path}.kmers: must be a list of 1 .. {_MAX_KMERS} k-mers")
        else:
            bad = [m for m in kmers if not (isinstance(m, str) and len(m) == k
                                            and set(m) <= set(alphabet))]
            if bad:
                problems.append(f"{path}.kmers: {bad[0]!r} is not a {k}-mer over {alphabet}")
            elif len(set(kmers)) != len(kmers):
                problems.append(f"{path}.kmers: repeated k-mers")
        if artifact["mode"] not in ("count", "presence", "density"):
            problems.append(f"{path}.mode: {artifact['mode']!r} is not count, presence or "
                            "density")
    elif kind == "pwm":
        if artifact["alphabet"] != alphabet:
            problems.append(f"{path}.alphabet: {artifact['alphabet']!r} is not {alphabet!r}")
        problems += _matrix_problems(artifact["log_odds"], _PWM_LENGTH, len(alphabet),
                                     f"{path}.log_odds")
        problems += _aggregate_problems(artifact, ("max", "count_above"), path)
    elif kind == "gapped_pair":
        problems += _pair_problems(artifact, alphabet, path)
    else:
        if artifact["encoding"] != "onehot":
            problems.append(f"{path}.encoding: {artifact['encoding']!r} is not onehot")
        values, dilation = artifact["values"], artifact["dilation"]
        problems += _matrix_problems(values, _SHAPELET_LENGTH, len(alphabet), f"{path}.values")
        if not (_is_int(dilation) and _DILATION[0] <= dilation <= _DILATION[1]):
            problems.append(f"{path}.dilation: {dilation!r} is not an integer in "
                            f"{_DILATION[0]} .. {_DILATION[1]}")
        elif isinstance(values, list) and len(values) * dilation > _MAX_SHAPELET_SPAN:
            problems.append(f"{path}: length x dilation is above {_MAX_SHAPELET_SPAN}")
        problems += _aggregate_problems(artifact, ("min_dist", "count_below"), path)
    return problems


def _pair_problems(artifact: Mapping[str, Any], alphabet: str, path: str) -> list[str]:
    """The fields of a gapped_pair (discovery modules spec 5.2)."""
    problems = []
    lo, hi = _PAIR_PATTERN
    for name in ("a", "b"):
        x = artifact[name]
        if not (isinstance(x, str) and lo <= len(x) <= hi and set(x) <= set(alphabet)):
            problems.append(f"{path}.{name}: {x!r} is not {lo} .. {hi} symbols of {alphabet}")
    gap_min, gap_max = artifact["gap_min"], artifact["gap_max"]
    if not (_is_int(gap_min) and _is_int(gap_max) and 0 <= gap_min <= gap_max <= _MAX_GAP):
        problems.append(f"{path}: needs integers 0 <= gap_min <= gap_max <= {_MAX_GAP}")
    modulus, residue = artifact["modulus"], artifact["residue"]
    if not ((modulus is None and residue is None)
            or (_is_int(modulus) and _MODULUS[0] <= modulus <= _MODULUS[1]
                and _is_int(residue) and 0 <= residue < modulus)):
        problems.append(f"{path}: modulus and residue are both null, or a modulus in "
                        f"{_MODULUS[0]} .. {_MODULUS[1]} and 0 <= residue < modulus")
    if artifact["aggregate"] not in ("presence", "count"):
        problems.append(f"{path}.aggregate: {artifact['aggregate']!r} is not presence or count")
    return problems


def pattern_span(artifact: Mapping[str, Any]) -> int:
    """The symbols one placement of a (valid) artifact covers."""
    if artifact["kind"] == "kmer_set":
        return int(artifact["k"])
    if artifact["kind"] == "pwm":
        return len(artifact["log_odds"])
    if artifact["kind"] == "gapped_pair":
        return len(artifact["a"]) + int(artifact["gap_min"]) + len(artifact["b"])
    return (len(artifact["values"]) - 1) * int(artifact["dilation"]) + 1


# --- Scoring -----------------------------------------------------------------------------------

def encode(seq: str, alphabet: str = ALPHABET) -> np.ndarray:
    """Symbol codes over `alphabet` (0 .. len - 1), len(alphabet) for an unknown symbol."""
    return _codes(alphabet)[np.frombuffer(seq.encode("ascii", "replace"), dtype=np.uint8)]


def window_of(seq: str, window: Mapping[str, Any] | None) -> str:
    """The part of the sequence the window covers (clipped to the sequence)."""
    if window is None:
        return seq
    n, start, end = len(seq), window["start"], window["end"]
    if window["anchor"] == "start":
        return seq[min(start, n):n if end is None else min(end, n)]
    lo, hi = n + start, n + (0 if end is None else end)
    return seq[max(lo, 0):max(hi, 0)]


_CHUNK = 1 << 22                              # codes gathered at once, bounds memory


class _Scorer:
    """A valid artifact prepared for scoring rows of equal-length windows."""

    def __init__(self, artifact: Mapping[str, Any], alphabet: str):
        self.artifact, self.kind = artifact, artifact["kind"]
        self.span = pattern_span(artifact)
        self.unknown = len(alphabet)
        if self.kind == "kmer_set":
            self.offsets = np.arange(int(artifact["k"]))
            self.powers = self.unknown ** np.arange(len(self.offsets) - 1, -1, -1,
                                                    dtype=np.int64)
            self.wanted = np.unique([int(encode(m, alphabet).astype(np.int64) @ self.powers)
                                     for m in artifact["kmers"]])
        elif self.kind == "gapped_pair":
            self.a, self.b = encode(artifact["a"], alphabet), encode(artifact["b"], alphabet)
            self.offsets = np.arange(max(len(self.a), len(self.b)))
            gaps = np.arange(int(artifact["gap_min"]), int(artifact["gap_max"]) + 1)
            if artifact["modulus"] is not None:
                gaps = gaps[gaps % int(artifact["modulus"]) == int(artifact["residue"])]
            self.gaps = gaps
        elif self.kind == "pwm":
            table = np.asarray(artifact["log_odds"], dtype=np.float64)
            self.table = np.concatenate([table, np.zeros((len(table), 1))], axis=1)
            self.offsets = np.arange(len(table))
        else:
            values = np.asarray(artifact["values"], dtype=np.float64)
            self.table = np.concatenate([values, np.zeros((len(values), 1))], axis=1)
            self.norms = (values ** 2).sum(axis=1)
            self.offsets = np.arange(len(values)) * int(artifact["dilation"])

    def rows(self, x: np.ndarray) -> np.ndarray:
        """The values of the windows in the rows of x (each at least the span long)."""
        n_placements = x.shape[1] - self.span + 1
        step = max(1, _CHUNK // (n_placements * len(self.offsets)))
        return np.concatenate([self._rows(x[k:k + step]) for k in range(0, len(x), step)])

    @staticmethod
    def _matches(x: np.ndarray, pattern: np.ndarray) -> np.ndarray:
        """(rows, starts): whether `pattern` lies at each start, fully inside the window."""
        starts = np.arange(x.shape[1] - len(pattern) + 1)
        return np.all(x[:, starts[:, None] + np.arange(len(pattern))] == pattern, axis=2)

    def _pair_rows(self, x: np.ndarray) -> np.ndarray:
        """Per row: the occurrences of a with at least one b after it at an allowed gap."""
        a, b = self._matches(x, self.a), self._matches(x, self.b)
        followed = np.zeros_like(a)
        for gap in self.gaps:
            shift = len(self.a) + int(gap)          # b's start minus a's start
            n = min(a.shape[1], b.shape[1] - shift)
            if n > 0:
                followed[:, :n] |= b[:, shift:shift + n]
        hits = (a & followed).sum(axis=1).astype(np.float64)
        return (hits > 0).astype(np.float64) if self.artifact["aggregate"] == "presence" else hits

    def _rows(self, x: np.ndarray) -> np.ndarray:
        if self.kind == "gapped_pair":
            return self._pair_rows(x)
        starts = np.arange(x.shape[1] - self.span + 1)
        codes = x[:, starts[:, None] + self.offsets[None, :]]   # (rows, placements, offsets)
        a = self.artifact
        if self.kind == "kmer_set":
            known = np.all(codes < self.unknown, axis=2)
            hits = (known & np.isin(codes.astype(np.int64) @ self.powers, self.wanted)).sum(
                axis=1).astype(np.float64)
            if a["mode"] == "presence":
                return (hits > 0).astype(np.float64)
            if a["mode"] == "density":
                return hits / len(starts)
            return hits
        j = np.arange(len(self.offsets))[None, None, :]
        if self.kind == "pwm":
            scores = self.table[j, codes].sum(axis=2)
            if a["aggregate"] == "max":
                return scores.max(axis=1)
            return (scores >= float(a["threshold"])).sum(axis=1).astype(np.float64)
        squared = (self.norms[None, None, :] - 2 * self.table[j, codes]
                   + (codes < self.unknown)).sum(axis=2)
        distance = np.sqrt(np.maximum(squared, 0.0))
        if a["aggregate"] == "min_dist":
            return distance.min(axis=1)
        return (distance < float(a["threshold"])).sum(axis=1).astype(np.float64)


def score_artifact(artifact: Mapping[str, Any], sequences: Sequence[str],
                   alphabet: str = ALPHABET) -> np.ndarray:
    """The artifact's value for every sequence (float64), NaN where its window is shorter than
    the pattern's span. The artifact must be valid over `alphabet` (`validate_artifact`)."""
    scorer = _Scorer(artifact, alphabet)
    windows = [window_of(s, artifact.get("window")) for s in sequences]
    out = np.full(len(windows), np.nan)
    by_length: dict[int, list[int]] = {}
    for k, w in enumerate(windows):
        if len(w) >= scorer.span:
            by_length.setdefault(len(w), []).append(k)
    for rows in by_length.values():
        out[rows] = scorer.rows(np.stack([encode(windows[k], alphabet) for k in rows]))
    return out


# --- Learned feature files ---------------------------------------------------------------------

@dataclass(frozen=True)
class LearnedFeature:
    """A learned feature file (`learned/<feature>.json`, spec 5.2, plus the candidate's label
    for the entries' doc)."""
    feature: str
    run_id: str
    canonical_key: str
    label: str
    status: str
    strength: float
    outcome_blind: bool
    artifact: Mapping[str, Any]

    def to_data(self) -> dict[str, Any]:
        return {"schema": FILE_SCHEMA, "feature": self.feature, "run_id": self.run_id,
                "canonical_key": self.canonical_key, "label": self.label,
                "status": self.status, "strength": self.strength,
                "outcome_blind": self.outcome_blind, "artifact": dict(self.artifact)}


def parse_learned(data: Any, alphabet: str = ALPHABET,
                  path: str = "learned") -> tuple[LearnedFeature | None, list[str]]:
    """(the file's LearnedFeature or None, its problems) of a learned file's JSON data."""
    if not isinstance(data, dict):
        return None, [f"{path}: must be a JSON object"]
    keys = ("schema", "feature", "run_id", "canonical_key", "label", "status", "strength",
            "outcome_blind", "artifact")
    problems = _keys(data, keys, (), path)
    if problems:
        return None, problems
    if data["schema"] != FILE_SCHEMA or not _is_int(data["schema"]):
        problems.append(f"{path}.schema: must be {FILE_SCHEMA}")
    if not (isinstance(data["feature"], str) and data["feature"]):
        problems.append(f"{path}.feature: must be a feature name")
    if not (isinstance(data["run_id"], str) and RUN_ID.match(data["run_id"])):
        problems.append(f"{path}.run_id: {data['run_id']!r} is not a run id")
    if not (isinstance(data["canonical_key"], str) and CANONICAL_KEY.match(data["canonical_key"])):
        problems.append(f"{path}.canonical_key: {data['canonical_key']!r} is not a canonical key")
    if not (isinstance(data["label"], str) and len(data["label"]) <= MAX_LABEL):
        problems.append(f"{path}.label: must be a text of at most {MAX_LABEL} characters")
    if data["status"] not in ORIGIN_STATUSES:
        problems.append(f"{path}.status: {data['status']!r} is not one of "
                        f"{list(ORIGIN_STATUSES)}")
    if not (_is_number(data["strength"]) and 0 <= data["strength"] <= 1):
        problems.append(f"{path}.strength: must be a number in [0, 1]")
    if not isinstance(data["outcome_blind"], bool):
        problems.append(f"{path}.outcome_blind: must be true or false")
    problems += validate_artifact(data["artifact"], alphabet, f"{path}.artifact")
    if problems:
        return None, problems
    return LearnedFeature(feature=data["feature"], run_id=data["run_id"],
                          canonical_key=data["canonical_key"], label=data["label"],
                          status=data["status"],
                          strength=float(data["strength"]), outcome_blind=data["outcome_blind"],
                          artifact=data["artifact"]), []


def score_feature(feature: LearnedFeature, sequences: Sequence[str], unit_ids: np.ndarray,
                  training_units: UnitSet) -> tuple[np.ndarray, np.ndarray]:
    """(values, reasons) per unit (spec 5.3): the artifact's value, except NaN with
    USED_FOR_DISCOVERY for a unit of the training-unit set (unless the run was outcome-blind)
    and NaN with SEQ_TOO_SHORT where the window is shorter than the pattern. `reasons` is an
    object array of str or None."""
    values = score_artifact(feature.artifact, sequences)
    reasons = np.full(len(values), None, dtype=object)
    reasons[np.isnan(values)] = SEQ_TOO_SHORT
    if not feature.outcome_blind:
        held = training_units.contains(np.asarray(unit_ids, dtype=np.uint64))
        values[held] = np.nan
        reasons[held] = USED_FOR_DISCOVERY
    return values, reasons
