"""Build the data of one unit: rows, components, tags and splits (SPEC 4.1, 4.3).

The data depend on (task, stage, replicate) only, never on the model family, so the three
families of a block share one data draw.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from ..config import StudyConfig, TaskSpec
from ..framework import FrozenMap, derive
from ..splits import Splits, make
from ..types import readonly
from . import inject, realdata, synthetic


@dataclass(frozen=True, eq=False)
class UnitData:
    """X holds only the unit's rows (train, then shards, then audit); `splits` indexes into X.
    `split_digest` is the digest of the split over the source rows."""
    task: str
    stage: str
    replicate: int
    kind: str
    X: np.ndarray
    y: np.ndarray
    columns: tuple
    components: Mapping          # component -> tuple of column indices, in component order
    tags: Mapping                # component -> STRONG, WEAK, NULL, NATIVE, COPY_*
    onehot: frozenset
    sources: Mapping             # injected component -> the column it copies
    betas: Mapping               # synthetic tasks: component -> true coefficient
    splits: Splits
    split_digest: str
    data_digest: str

    def columns_of(self, dropped: frozenset) -> np.ndarray:
        """Column indices that remain after dropping `dropped` components."""
        unknown = set(dropped) - set(self.components)
        if unknown:
            raise KeyError(f"unknown components {sorted(unknown)}")
        keep = [j for c, cols in self.components.items() if c not in dropped for j in cols]
        return np.asarray(sorted(keep), dtype=np.int64)


def _digest(X: np.ndarray, y: np.ndarray, columns: tuple) -> str:
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(X, dtype="<f8").tobytes())
    h.update(np.ascontiguousarray(y).astype("<f8").tobytes())
    h.update("|".join(columns).encode("utf-8"))
    return h.hexdigest()


def _sizes(t: TaskSpec) -> tuple:
    return (t.train, t.shards, t.shard_size, t.audit)


def build(cfg: StudyConfig, task: str, stage: str, replicate: int) -> UnitData:
    t = cfg.tasks[task]
    root = cfg.root_seed
    split_gen = derive(root, "split", task, stage, replicate)
    inject_gen = derive(root, "inject", task, stage, replicate)
    if t.source == "synthetic":
        kappa = float(cfg.kappa[task])
        n = t.train + t.shards * t.shard_size + int(t.audit)
        X, y, cols = synthetic.generate(task, n, derive(root, "data", task, stage, replicate),
                                        kappa)
        comp = {c: (c,) for c in cols}
        tags = synthetic.tags()
        beta = dict(zip(cols, synthetic.betas(kappa).tolist(), strict=True))
        onehot: set[str] = set()
        plan = inject.Plan(exact=cfg.redundant_exact, rho=cfg.redundant_rho, n_null=0,
                           candidates=cols,
                           sources=tuple(cols[:cfg.redundant_exact + len(cfg.redundant_rho)]))
    else:
        X, y, cols, comp, onehot = realdata.load(task, cfg.data_home, cfg.download)
        tags = dict.fromkeys(comp, "NATIVE")
        beta = {}
        plan = inject.Plan(exact=cfg.redundant_exact, rho=cfg.redundant_rho, n_null=t.null,
                           candidates=tuple(realdata.numeric_components(task, comp, onehot)))
    splits = make(len(y), _sizes(t), split_gen)
    rows = np.concatenate([splits.train, *splits.shards, splits.audit])
    # Injection sees all rows (the draws do not depend on the unit's rows); only the unit's rows
    # are kept, so the full source matrix is freed when this function returns.
    Xu, cols, new_comp, new_tags, sources = inject.add_components(X, cols, plan, inject_gen,
                                                                  rows=rows)
    del X
    comp = {**comp, **new_comp}
    tags = {**tags, **new_tags}
    beta.update({c: 0.0 for c in new_comp if new_tags[c] == "NULL"})
    split_digest = splits.digest
    Xu, yu = np.ascontiguousarray(Xu), np.asarray(y)[rows]
    n_train, k = len(splits.train), len(splits.shards[0])
    local = Splits(
        train=readonly(np.arange(n_train)),
        shards=tuple(readonly(np.arange(n_train + s * k, n_train + (s + 1) * k))
                     for s in range(len(splits.shards))),
        audit=readonly(np.arange(n_train + len(splits.shards) * k, len(rows))))
    index = {c: j for j, c in enumerate(cols)}
    components = {c: tuple(index[col] for col in cs) for c, cs in comp.items()}
    return UnitData(task=task, stage=stage, replicate=replicate, kind=t.kind,
                    X=readonly(Xu), y=readonly(yu), columns=tuple(cols),
                    components=FrozenMap(components), tags=FrozenMap(tags),
                    onehot=frozenset(onehot), sources=FrozenMap(sources),
                    betas=FrozenMap(beta), splits=local, split_digest=split_digest,
                    data_digest=_digest(Xu, yu, tuple(cols)))
