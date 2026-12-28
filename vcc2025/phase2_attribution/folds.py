"""Fold construction: grouped by perturbation, respecting clusters, frozen once and reused.

Two rules, both mandatory, and both about the same thing — the effective sample size for
generalising to a new perturbation is the number of perturbations, not the number of rows:

* **Folds are grouped by perturbation, never by row.** A Level B design has millions of rows
  but rows sharing a perturbation are strongly dependent; splitting them across folds lets a
  model see the answer for a perturbation it is being tested on.
* **Folds additionally respect clusters of perturbations** that share protein-complex
  membership or high co-expression. Without this, pair features leak: if two subunits of the
  same complex land on opposite sides of a split, the test fold is partly predictable from the
  training fold by construction.

The folds are frozen once and persisted. Regenerating them between runs would make two
attributions incomparable for a reason that has nothing to do with the features, which is why
`load_or_freeze` refuses to overwrite a fold file whose contents disagree with what is asked
for; it reports instead.

Balancing uses the framework's `core.folds.greedy_partition`, the same largest-first-into-the-
least-loaded-fold rule the framework's own fold assignment uses.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from core.folds import greedy_partition
from core.types import content_hash

from vcclib.errors import DataContractError

#: Folds, unless asked otherwise. Five over roughly 145 perturbations leaves about 29 per fold.
DEFAULT_N_FOLDS = 5

#: Absolute co-expression correlation at or above which two perturbations are clustered so
#: that they cannot be split across folds.
COEXPRESSION_THRESHOLD = 0.7


@dataclass(frozen=True)
class Folds:
    """A frozen fold assignment over perturbations, and the clusters it respected."""

    fold_of: Mapping[str, int]
    n_folds: int
    clusters: Mapping[str, str]
    balanced_on: str
    digest: str

    def of(self, perturbations: Sequence[str]) -> np.ndarray:
        """The fold of each row's perturbation; -1 where the perturbation has no fold."""
        return np.array([self.fold_of.get(str(p), -1) for p in perturbations],
                        dtype=np.int64)

    def as_dict(self) -> dict[str, object]:
        sizes: dict[int, int] = {}
        for fold in self.fold_of.values():
            sizes[fold] = sizes.get(fold, 0) + 1
        return {"n_folds": self.n_folds, "balanced_on": self.balanced_on,
                "digest": self.digest,
                "fold_sizes": {str(k): v for k, v in sorted(sizes.items())},
                "n_clusters": len(set(self.clusters.values())),
                "fold_of": dict(sorted(self.fold_of.items())),
                "clusters": dict(sorted(self.clusters.items()))}


def coexpression_clusters(perturbations: Sequence[str], effects: np.ndarray,
                          complexes: Mapping[str, str] | None = None,
                          threshold: float = COEXPRESSION_THRESHOLD) -> dict[str, str]:
    """Group perturbations that must not be split across folds.

    Two perturbations are clustered when their effect vectors correlate at or above `threshold`
    — the operational meaning of "high co-expression" here, since the effect vector is what the
    pair features are built from — or when `complexes` puts them in the same protein complex.
    Single linkage, for the same reason as in `blocks`: leakage through any member is leakage.
    """
    names = [str(p) for p in perturbations]
    parent = list(range(len(names)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        a, b = find(i), find(j)
        if a != b:
            parent[max(a, b)] = min(a, b)

    values = np.asarray(effects, dtype=np.float64)
    if values.size and values.shape[0] == len(names) and values.shape[1] > 1:
        correlation = np.corrcoef(values)
        linked = np.abs(np.atleast_2d(correlation)) >= threshold
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                if linked[i, j]:
                    union(i, j)
    if complexes:
        by_complex: dict[str, list[int]] = {}
        for i, name in enumerate(names):
            key = complexes.get(name)
            if key:
                by_complex.setdefault(key, []).append(i)
        for members in by_complex.values():
            for j in members[1:]:
                union(members[0], j)
    return {name: names[find(i)] for i, name in enumerate(names)}


def build(perturbations: Sequence[str], weights: Mapping[str, float],
          clusters: Mapping[str, str], n_folds: int = DEFAULT_N_FOLDS,
          balanced_on: str = "rows per perturbation") -> Folds:
    """Assign whole clusters to folds, balancing the total weight of each fold."""
    names = [str(p) for p in perturbations]
    cluster_weight: dict[str, float] = {}
    for name in names:
        key = clusters.get(name, name)
        cluster_weight[key] = cluster_weight.get(key, 0.0) + float(weights.get(name, 1.0))
    if n_folds > len(cluster_weight):
        raise DataContractError([f"cannot split {len(cluster_weight)} clusters into "
                                 f"{n_folds} folds"])
    parts, _loads = greedy_partition(cluster_weight, int(n_folds))
    fold_of_cluster = {key: k for k, part in enumerate(parts) for key in part}
    fold_of = {name: fold_of_cluster[clusters.get(name, name)] for name in names}
    return Folds(fold_of=fold_of, n_folds=int(n_folds),
                 clusters={n: clusters.get(n, n) for n in names}, balanced_on=balanced_on,
                 digest=content_hash({"fold_of": dict(sorted(fold_of.items())),
                                      "n_folds": int(n_folds)}))


def load_or_freeze(path: str | Path, folds: Folds) -> Folds:
    """Return the frozen folds at `path`, writing them the first time.

    If a file is already there and disagrees with `folds`, it is *kept* and returned, and the
    disagreement is raised: silently regenerating folds between runs is the failure this guards
    against, and silently adopting new ones is the same failure wearing a different hat.
    """
    path = Path(path)
    if path.exists():
        stored = read(path)
        if stored.digest != folds.digest:
            raise DataContractError([
                f"{path} holds folds with digest {stored.digest}, but this run would build "
                f"{folds.digest}. Folds are frozen once and reused for every comparison in the "
                "project; delete the file deliberately if they really must change."])
        return stored
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(folds.as_dict(), indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    tmp.replace(path)
    return folds


def read(path: str | Path) -> Folds:
    """Read frozen folds."""
    body = json.loads(Path(path).read_text(encoding="utf-8"))
    return Folds(fold_of={str(k): int(v) for k, v in body["fold_of"].items()},
                 n_folds=int(body["n_folds"]),
                 clusters={str(k): str(v) for k, v in body.get("clusters", {}).items()},
                 balanced_on=str(body.get("balanced_on", "")), digest=str(body["digest"]))
