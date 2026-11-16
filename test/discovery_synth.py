"""Synthetic discovery data with planted patterns and effects, over any alphabet (discovery
modules spec section 3). It extends the calibration generator of the interface spec (11.2):
`discovery_draft.synthetic` is `make_dataset` written as a draft's discovery data.

Ground truth is `planted` (units that received an inserted copy) and `affected` (units where an
effect predicate held), never a substring search: random sequences hold patterns by chance too.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from data.adapters.utils.discovery import DiscoveryData


@dataclass(frozen=True)
class Effect:
    predicate: Callable[[str], bool]   # sequence -> affected?
    delta: float                       # shift of bin propensities toward the last bin, log-odds


@dataclass(frozen=True)
class Plant:
    pattern: str                       # inserted; '.' = a random symbol from the alphabet
    fraction: float                    # share of units that receive it, 0 .. 1
    position: tuple[str, int, int] | None = None
    # (anchor, lo, hi): the copy lies inside [lo, hi) counted from that anchor ('end': lo and hi
    # are distances from the end, so ('end', 0, 20) is the last 20 symbols); None = anywhere


@dataclass(frozen=True)
class SynthResult:
    data: DiscoveryData                # as the orchestrator would pass it
    planted: Mapping[str, np.ndarray]  # pattern -> (n_units,) bool, units that received a copy
    affected: np.ndarray               # (n_units,) bool, units where any effect predicate held


def _plant(seqs: list[list[str]], plant: Plant, alphabet: str, rng: np.random.Generator
           ) -> np.ndarray:
    """Insert `plant` (overwriting) into a seeded share of the units long enough for it."""
    m, n = len(plant.pattern), len(seqs)
    out = np.zeros(n, dtype=bool)
    for u in np.sort(rng.choice(n, size=round(plant.fraction * n), replace=False)):
        length = len(seqs[u])
        if plant.position is None:
            lo, hi = 0, length
        elif plant.position[0] == "start":
            lo, hi = plant.position[1], min(plant.position[2], length)
        else:
            lo, hi = max(length - plant.position[2], 0), length - plant.position[1]
        if hi - lo < m:
            continue
        start = int(rng.integers(lo, hi - m + 1))
        for j, symbol in enumerate(plant.pattern):
            seqs[u][start + j] = alphabet[rng.integers(len(alphabet))] if symbol == "." else symbol
        out[u] = True
    return out


def make_dataset(n_units: int, len_range: tuple[int, int], alphabet: str, *,
                 n_bins: int = 6, n_replicates: int = 2, depth_median: int = 200,
                 depth_sigma: float = 1.0, quirk_concentration: float = 20.0,
                 effects: Sequence[Effect] = (), plant: Sequence[Plant] = (),
                 seed: int) -> SynthResult:
    """Random sequences with `plant` inserted in order; per unit Dirichlet propensities shared
    by the replicates, each effect whose predicate holds adding delta * b / (n_bins - 1) to the
    log propensity of bin b; per unit and replicate a log-normal depth (at least 1) and
    multinomial counts. Everything from default_rng(seed)."""
    rng = np.random.default_rng(seed)
    symbols = np.array(list(alphabet))
    lengths = rng.integers(len_range[0], len_range[1] + 1, n_units)
    seqs = [list(symbols[rng.integers(len(alphabet), size=int(k))]) for k in lengths]
    planted = {p.pattern: _plant(seqs, p, alphabet, rng) for p in plant}
    sequences = tuple("".join(s) for s in seqs)
    alpha = rng.dirichlet(np.full(n_bins, quirk_concentration), size=n_units)
    log_alpha = np.log(alpha)
    affected = np.zeros(n_units, dtype=bool)
    tilt = np.arange(n_bins) / max(n_bins - 1, 1)
    for effect in effects:
        hit = np.array([bool(effect.predicate(s)) for s in sequences], dtype=bool)
        log_alpha[hit] += effect.delta * tilt
        affected |= hit
    p = np.exp(log_alpha - log_alpha.max(axis=1, keepdims=True))
    p /= p.sum(axis=1, keepdims=True)
    depth = np.maximum(np.rint(np.exp(rng.normal(np.log(depth_median), depth_sigma,
                                                 (n_replicates, n_units)))), 1).astype(np.int64)
    counts = rng.multinomial(depth, p[None, :, :])
    data = DiscoveryData(unit_keys=np.array([f"u{k}" for k in range(n_units)]),
                         sequences=sequences, alphabet=alphabet, counts=counts,
                         bin_labels=tuple(str(b) for b in range(n_bins)),
                         replicate_ids=tuple(f"R{r + 1}" for r in range(n_replicates)))
    return SynthResult(data=data, planted=planted, affected=affected)


# --- The spaced pair (gapped_pair's GP-02, calibration PC-05) ----------------------------------

def spaced(a: str, b: str, gaps: Sequence[int]) -> Callable[[str], bool]:
    """Whether b starts at one of `gaps` symbols after an occurrence of a."""
    pattern = re.compile(f"(?=({re.escape(a)}))")

    def hit(s: str) -> bool:
        return any(s.startswith(b, m.start() + len(a) + g) for m in pattern.finditer(s)
                   for g in gaps)
    return hit


def spaced_pair(n_units: int, *, alphabet: str = "ACGT", a: str = "ACG", b: str = "TTA",
                delta: float = 1.0, seed: int = 2) -> SynthResult:
    """a, 7 random symbols, b in 10 % of units, a and b alone in 30 % each; the effect `delta`
    where b follows a at spacing 6 .. 8."""
    return make_dataset(n_units, (50, 200), alphabet, seed=seed,
                        plant=[Plant(a + "." * 7 + b, 0.1), Plant(a, 0.3), Plant(b, 0.3)],
                        effects=[Effect(spaced(a, b, range(6, 9)), delta)])


def holds_pair(artifact: Mapping, a: str, b: str, gap: int) -> bool:
    """Whether a gapped_pair artifact is the pair (a, b) with its constraint holding `gap`."""
    return ((artifact["kind"], artifact["a"], artifact["b"]) == ("gapped_pair", a, b)
            and artifact["gap_min"] <= gap <= artifact["gap_max"]
            and (artifact["modulus"] is None or gap % artifact["modulus"] == artifact["residue"]))
