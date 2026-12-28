"""What a pair feature's gain is worth, by two permutations.

A positive gain is not news on its own. Two things could produce one without any interaction
being present, and each has its own permutation:

* **The pairing might not matter.** Keep every marked gene set exactly as it is and deal the sets
  out to different knockouts. If the feature works because *this* knockout moves *these* genes,
  the gain collapses. If it works because the marked sets happen to be unusual genes whichever
  knockout they are attached to, the gain survives. This is the pair-level null, and it is the
  one that matters: it is the only test that isolates the interaction from the gene set.

* **The genes might not matter.** Replace each unit's marked set with a random set of the same
  size. This asks whether the identity of the genes carries anything beyond how many there are.

Both keep the shape of the feature - the number of marked cells per unit - so neither can be
beaten by marking more.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .objective import Baseline, marked_gain


@dataclass(frozen=True)
class Null:
    median: float
    p95: float
    maximum: float
    draws: int

    def ratio(self, gain: float) -> float:
        return gain / self.median if self.median > 0 else float("nan")

    def as_dict(self, prefix: str) -> dict[str, object]:
        return {f"{prefix}_median": self.median, f"{prefix}_p95": self.p95,
                f"{prefix}_max": self.maximum, f"{prefix}_draws": self.draws}

    @classmethod
    def empty(cls) -> Null:
        return cls(float("nan"), float("nan"), float("nan"), 0)

    @classmethod
    def of(cls, draws: Sequence[float]) -> Null:
        values = np.asarray([v for v in draws if np.isfinite(v)], dtype=np.float64)
        if not len(values):
            return cls.empty()
        return cls(median=float(np.median(values)), p95=float(np.quantile(values, 0.95)),
                   maximum=float(values.max()), draws=len(values))


def pairing_draws(base: Baseline, marked: Sequence[np.ndarray], draws: int,
                  rng: np.random.Generator, held_out: str = "both") -> list[float]:
    """What dealing the same marked sets out to different knockouts earns, draw by draw.

    The draws themselves, not a summary: an exact permutation p-value needs to count how many
    reached the observed gain, and a median and a maximum cannot answer that.
    """
    order = np.arange(len(marked))
    out = []
    for _ in range(draws):
        rng.shuffle(order)
        out.append(marked_gain(base, [marked[j] for j in order], held_out).gain_per_read)
    return out


def pairing_null(base: Baseline, marked: Sequence[np.ndarray], draws: int,
                 rng: np.random.Generator, held_out: str = "both") -> Null:
    """Deal the same marked sets out to different knockouts."""
    return Null.of(pairing_draws(base, marked, draws, rng, held_out))


def gene_draws(base: Baseline, marked: Sequence[np.ndarray], n_bins: int, draws: int,
               rng: np.random.Generator, held_out: str = "both") -> list[float]:
    """What a random set of the same size earns, draw by draw."""
    sizes = [len(rows) for rows in marked]
    out = []
    for _ in range(draws):
        shuffled = [rng.choice(n_bins, size, replace=False).astype(np.int32) if size else
                    np.array([], dtype=np.int32) for size in sizes]
        out.append(marked_gain(base, shuffled, held_out).gain_per_read)
    return out


def gene_null(base: Baseline, marked: Sequence[np.ndarray], n_bins: int, draws: int,
              rng: np.random.Generator, held_out: str = "both") -> Null:
    """Replace each unit's marked set with a random set of the same size."""
    return Null.of(gene_draws(base, marked, n_bins, draws, rng, held_out))
