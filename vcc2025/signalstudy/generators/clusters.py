"""Embedding clusters: does a pretrained representation hold anything the named features do not?

A candidate is membership of one cluster of the target genes' embedding vectors. The family
earns its place as a benchmark rather than as a hypothesis: the orchestrator's redundancy walk
drops any cluster that duplicates a hand-written candidate above `redundancy_rho`, so what
survives is, by construction, what the embedding knows and the named attributes do not.

Like the gene sets, it is gated: no gene embedding is present on this machine, so the module is
constructed without one and records that. `kmeans` is written and tested regardless, because the
gate is about the input and not about the code.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import Context, Proposal

NAME = "cluster"
ITERATIONS = 50


@dataclass(frozen=True)
class Embedding:
    """A vector per gene, with where it came from."""

    source: str
    keys: tuple[str, ...]
    vectors: np.ndarray

    @classmethod
    def empty(cls) -> Embedding:
        return cls(source="", keys=(), vectors=np.zeros((0, 0)))

    def __len__(self) -> int:
        return len(self.keys)

    def rows_for(self, keys: Sequence[str]) -> np.ndarray | None:
        """The vectors of `keys`, or None if any is missing: a partial embedding would cluster
        the units that happen to be covered and call the rest a cluster of their own."""
        at = {key: j for j, key in enumerate(self.keys)}
        if any(key not in at for key in keys):
            return None
        return self.vectors[[at[key] for key in keys]]


def kmeans(points: np.ndarray, k: int, rng: np.random.Generator,
           iterations: int = ITERATIONS) -> np.ndarray:
    """Lloyd's algorithm from a k-means++ start; the cluster of each point.

    An empty cluster is refilled with the point furthest from its own centre, which keeps `k`
    clusters rather than silently returning fewer and changing what the candidate means.
    """
    x = np.asarray(points, dtype=np.float64)
    if len(x) <= k:
        return np.arange(len(x))
    centres = [x[rng.integers(len(x))]
               ]
    for _ in range(k - 1):
        distance = np.min(np.stack([((x - c) ** 2).sum(axis=1) for c in centres]), axis=0)
        total = distance.sum()
        pick = (rng.integers(len(x)) if total <= 0
                else int(np.searchsorted(np.cumsum(distance / total), rng.random())))
        centres.append(x[min(pick, len(x) - 1)])
    centre = np.stack(centres)
    labels = np.zeros(len(x), dtype=np.int64)
    for _ in range(int(iterations)):
        distance = ((x[:, None, :] - centre[None, :, :]) ** 2).sum(axis=2)
        labels = np.argmin(distance, axis=1)
        for j in range(k):
            members = np.flatnonzero(labels == j)
            if len(members):
                centre[j] = x[members].mean(axis=0)
            else:
                centre[j] = x[int(np.argmax(distance.min(axis=1)))]
    return labels


class ClusterModule:
    """One proposal per cluster of the units' embedding vectors."""

    name = NAME

    def __init__(self, embedding: Embedding | None = None) -> None:
        self.embedding = embedding or Embedding.empty()

    def generate(self, context: Context, params: Mapping[str, Any], budget: Any,
                 rng: np.random.Generator) -> list[Proposal]:
        if not len(self.embedding):
            return []
        points = self.embedding.rows_for(context.unit_keys)
        if points is None:
            return []
        min_side = int(params.get("min_support", 10))
        out: list[Proposal] = []
        for k in _cluster_counts(params, context.n_units, min_side):
            budget.check()
            labels = kmeans(points, k, rng)
            for cluster in range(int(labels.max()) + 1):
                members = np.flatnonzero(labels == cluster)
                if min(len(members), context.n_units - len(members)) < min_side:
                    continue
                out.append(Proposal(
                    family=NAME, label=f"embedding cluster {cluster + 1} of {k}",
                    members=members,
                    detail=(f"cluster {cluster + 1} of a {k}-means clustering of "
                            f"{points.shape[1]}-dimensional vectors from "
                            f"{self.embedding.source}")))
        return out


def _cluster_counts(params: Mapping[str, Any], n_units: int, min_side: int) -> list[int]:
    """The cluster counts to try: 2 up to `cluster_k`, capped so a clustering can still have a
    supported cluster at all."""
    top = max(int(params.get("cluster_k", 6)), 2)
    return [k for k in range(2, top + 1) if k * min_side <= n_units]
