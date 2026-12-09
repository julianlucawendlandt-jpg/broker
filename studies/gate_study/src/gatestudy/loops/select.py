"""D3, champion-challenger hyperparameter selection (SPEC 4.4, 12.2).

K candidates on the full feature set are sampled from the search space with
derive(root, "hpo", task, family, stage, r) and put in random order with
derive(root, "order", task, family, stage, r). The first is the initial incumbent; each later
candidate is X and challenges the incumbent Y; the final incumbent is the selection.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from ..framework import derive
from ..rules import Arm, Context
from ..types import Config, Decision, Outcome, UnitKey

M3_LAYERS = ((64,), (128,), (64, 64), (128, 64))


def _log_uniform(gen: np.random.Generator, low: float, high: float) -> float:
    return float(math.exp(gen.uniform(math.log(low), math.log(high))))


def _log_uniform_int(gen: np.random.Generator, low: int, high: int) -> int:
    return round(_log_uniform(gen, low, high))


def sample(family: str, gen: np.random.Generator) -> dict:
    """One draw from the SPEC 12.2 search space, parameters drawn in the listed order."""
    if family == "M2":
        return {"learning_rate": _log_uniform(gen, 0.01, 0.3),
                "max_leaf_nodes": _log_uniform_int(gen, 7, 63),
                "min_samples_leaf": _log_uniform_int(gen, 5, 100),
                "l2_regularization": _log_uniform(gen, 1e-4, 1.0)}
    if family == "M3":
        return {"hidden_layer_sizes": M3_LAYERS[int(gen.integers(0, len(M3_LAYERS)))],
                "alpha": _log_uniform(gen, 1e-5, 1e-1),
                "learning_rate_init": _log_uniform(gen, 1e-4, 1e-2)}
    raise ValueError(f"family {family!r} has no search space")


def candidates(root: int, task: str, family: str, stage: str, replicate: int,
               k: int) -> list[Config]:
    gen = derive(root, "hpo", task, family, stage, replicate)
    drawn = [Config(family, sample(family, gen)) for _ in range(k)]
    order = derive(root, "order", task, family, stage, replicate).permutation(k)
    return [drawn[i] for i in order]


@dataclass(frozen=True, eq=False)
class Selection:
    arm: str
    selected: Config
    pairs_read: int
    seeds_read: dict          # config digest -> largest number of seeds read
    outcomes: tuple


def run(unit: UnitKey, cands: Sequence[Config], arm: Arm, ctx: Context,
        gains: Callable[[Config, Config], tuple[np.ndarray, bool]]) -> Selection:
    """The champion-challenger sequence under `arm`. gains(x, y) gives the per-seed gains of X
    over Y and whether a fit they read failed. Distinct (configuration, seed) pairs read are
    counted once per configuration: the incumbent's seeds are not counted again."""
    inc = cands[0]
    read: dict[str, int] = {}
    outs = []
    for k in range(1, len(cands)):
        x = cands[k]
        d = Decision(unit=unit, loop="D3", decision_id=f"c{k:02d}", kind="CHALLENGE", x=x,
                     y=inc, incumbent="Y")
        g, failed = gains(x, inc)
        o: Outcome = arm.choose(d, g, ctx, failed=failed)
        outs.append(o)
        for c in (x, inc):
            read[c.digest] = max(read.get(c.digest, 0), o.seeds_read)
        if o.choice == "X":
            inc = x
    return Selection(arm=arm.name, selected=inc, pairs_read=int(sum(read.values())),
                     seeds_read=read, outcomes=tuple(outs))
