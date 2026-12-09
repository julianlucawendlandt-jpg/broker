"""Training: fit, score and fill the cache (SPEC 7.4, 8.5); and the store that reads one unit's
cached evidence back.

Training seeds depend on (task, stage, replicate, seed index), never on the configuration, so the
two configurations of a pair share common random numbers:
random_state = derive_seed(root, "train", task, stage, r, s) % 2**32.

Training runs in two phases. Phase 1, per unit: the full configuration and every
full-minus-component configuration (D1; decision and oracle seeds), the full-minus-group
configuration of every linked identifiability group (D2), the A/A stream of the full
configuration (AA), and the K candidates (D3). An oracle fit with seed index 100 + s also scores
validation shard s: decision seed s against oracle seed 100 + s of the same configuration is an
A/A pair at no extra fits (SPEC 7.8). Phase 2 needs delta_star, which on SMOKE and
PILOT comes from every unit's U(full): it runs the D2 arms on the cached evidence and trains the
oracle of every final configuration they reach that is not already trained.
"""
from __future__ import annotations

import math
import time
import warnings
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from . import identify, models
from .cache import Cache, Key, MissingEntries
from .config import StudyConfig
from .framework import derive_seed
from .loops import select
from .oracle import OracleStats
from .stats import gains as mean_gains
from .tasks.registry import UnitData
from .types import CLASSIFICATION, SEED_OFFSET, STATUS_FAILED, STATUS_OK, Config, UnitKey

SUM = "SUM"


def random_state(root: int, task: str, stage: str, replicate: int, seed_index: int) -> int:
    return derive_seed(root, "train", task, stage, replicate, seed_index) % 2 ** 32


def seed_indices(cfg: StudyConfig, role: str) -> list[int]:
    n = {"DECISION": cfg.n_decision, "ORACLE": cfg.n_oracle, "AA": cfg.n_aa}[role]
    return [SEED_OFFSET[role] + s for s in range(n)]


@dataclass(frozen=True, eq=False)
class FitResult:
    status: str
    seconds: float
    warnings: int
    unseen: int
    losses: np.ndarray            # per example of the scored rows (NaN when FAILED)
    correct: np.ndarray | None    # classification: predicted class == label
    extra_losses: np.ndarray | None = None      # the same for `extra_rows`, if given
    extra_correct: np.ndarray | None = None


def fit_and_score(cfg: StudyConfig, unit: UnitData, config: Config, seed_index: int,
                  rows: np.ndarray, extra_rows: np.ndarray | None = None) -> FitResult:
    """Drop the configuration's components, fit on the unit's training rows with the seed's
    random_state, and score `rows` (and `extra_rows`, separately, if given). Any exception, or a
    non-finite loss on either set, is FAILED. ConvergenceWarnings are counted, not failures."""
    from sklearn.exceptions import ConvergenceWarning
    cols = unit.columns_of(config.dropped)
    rs = random_state(cfg.root_seed, unit.task, unit.stage, unit.replicate, seed_index)
    tr = unit.splits.train
    sets = [rows] if extra_rows is None else [rows, extra_rows]
    start = time.perf_counter()
    n_warn = 0
    try:
        est = (models.build(config.family, unit.kind, config.params, rs) if len(cols)
               else models.featureless(unit.kind))
        scored = []
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ConvergenceWarning)
            est.fit(unit.X[np.ix_(tr, cols)], unit.y[tr])
            for idx in sets:
                scored.append(models.per_example_loss(
                    est, unit.X[np.ix_(idx, cols)], unit.y[idx], unit.kind))
        n_warn = sum(1 for w in caught if issubclass(w.category, ConvergenceWarning))
        status = (STATUS_OK if all(np.all(np.isfinite(sc[0])) for sc in scored)
                  else STATUS_FAILED)
    except Exception:  # noqa: BLE001 - every fit error is recorded as FAILED (SPEC 5.6)
        status = STATUS_FAILED
    seconds = time.perf_counter() - start
    if status == STATUS_FAILED:
        scored = [(np.full(len(idx), np.nan), None, 0) for idx in sets]
    (losses, correct, unseen), *extra = scored

    def as_bool(c):
        return None if c is None else np.asarray(c, dtype=bool)

    return FitResult(status=status, seconds=seconds, warnings=n_warn, unseen=unseen,
                     losses=np.asarray(losses, dtype=np.float64), correct=as_bool(correct),
                     extra_losses=(np.asarray(extra[0][0], dtype=np.float64) if extra
                                   else None),
                     extra_correct=as_bool(extra[0][1]) if extra else None)


# --- What a unit needs --------------------------------------------------------------------------

def full_config(family: str) -> Config:
    return Config(family)


def identity(cfg: StudyConfig, unit: UnitData):
    return identify.analyse(unit.X[unit.splits.train], unit.columns, unit.components,
                            unit.onehot, cfg.inflation_max, cfg.link_corr, cfg.null_loading)


def plan(cfg: StudyConfig, unit: UnitData, family: str, loops: Iterable[str]
         ) -> list[tuple[Config, str]]:
    """(configuration, role) pairs phase 1 trains for this unit, without duplicates."""
    loops = set(loops)
    full = full_config(family)
    out: dict[tuple[str, str], tuple[Config, str]] = {}

    def add(c: Config, *roles: str) -> None:
        for r in roles:
            out.setdefault((c.digest, r), (c, r))

    if loops & {"D1", "D2"}:
        add(full, "DECISION", "ORACLE")
        for comp in unit.components:
            add(full.without({comp}), "DECISION", "ORACLE")
    if "D2" in loops:
        for grp in identity(cfg, unit).groups:
            if len(grp) > 1:
                add(full.without(set(grp)), "DECISION", "ORACLE")
    if "AA" in loops:
        add(full, "DECISION", "AA")
    if "D3" in loops and family in cfg.d3_families:
        for c in select.candidates(cfg.root_seed, unit.task, family, unit.stage,
                                   unit.replicate, cfg.d3_k):
            add(c, "DECISION", "ORACLE")
    return list(out.values())


# --- The store of one unit ----------------------------------------------------------------------

class UnitStore:
    """Reads (and, in train, writes) the cache entries of one unit and one family."""

    def __init__(self, cfg: StudyConfig, cache: Cache, unit: UnitData, family: str):
        self.cfg, self.cache, self.unit, self.family = cfg, cache, unit, family
        self.key_unit = UnitKey(unit.task, family, unit.stage, unit.replicate)
        self._shard: dict[tuple[str, int], dict] = {}
        self._oracle: dict[str, OracleStats] = {}

    def key(self, config: Config, seed: int | str, role: str) -> Key:
        u = self.unit
        return Key(stage=u.stage, task=u.task, family=self.family, replicate=u.replicate,
                   split=u.split_digest, data=u.data_digest, config=config.digest, seed=seed,
                   role=role)

    def keys(self, config: Config, role: str) -> list[Key]:
        if role == "ORACLE":
            return [self.key(config, s, "ORACLE") for s in seed_indices(self.cfg, "ORACLE")] + [
                self.key(config, SUM, "ORACLE_SUM")]
        return [self.key(config, s, role) for s in seed_indices(self.cfg, role)]

    def missing(self, config: Config, role: str) -> list[Key]:
        return [k for k in self.keys(config, role) if not self.cache.path(k).exists()]

    # -- training --

    def train(self, config: Config, role: str) -> int:
        """Train what is missing for (config, role); returns the number of fits run."""
        if not self.missing(config, role):
            return 0
        u = self.unit
        if role == "ORACLE":
            total = np.zeros(len(u.splits.audit))
            done = []
            for s in seed_indices(self.cfg, "ORACLE"):
                i = s - SEED_OFFSET["ORACLE"]
                shard = u.splits.shards[i] if i < len(u.splits.shards) else None
                r = fit_and_score(self.cfg, u, config, s, u.splits.audit, extra_rows=shard)
                u_s = float(r.losses.mean()) if r.status == STATUS_OK else math.nan
                if r.status == STATUS_OK:
                    total += r.losses
                    done.append(s)
                arrays = {}
                if r.extra_losses is not None:        # shard i: read by gains() as role ORACLE
                    arrays["losses"] = r.extra_losses
                    if r.extra_correct is not None:
                        arrays["correct"] = r.extra_correct
                self.cache.put(self.key(config, s, "ORACLE"),
                               self._meta(r, config, s, "ORACLE", u=u_s), **arrays)
            self.cache.put(self.key(config, SUM, "ORACLE_SUM"),
                           {"seeds": done, "n": len(done), "config": config.digest},
                           sum=total.astype(np.float32))
            return len(seed_indices(self.cfg, "ORACLE"))
        n = 0
        for k, s in zip(self.keys(config, role), seed_indices(self.cfg, role), strict=True):
            if self.cache.path(k).exists():
                continue
            shard = u.splits.shards[s - SEED_OFFSET[role]]
            r = fit_and_score(self.cfg, u, config, s, shard)
            arrays = {"losses": r.losses}
            if r.correct is not None:
                arrays["correct"] = r.correct
            self.cache.put(k, self._meta(r, config, s, role), **arrays)
            n += 1
        return n

    @staticmethod
    def _meta(r: FitResult, config: Config, s: int, role: str, **extra) -> dict:
        return {"status": r.status, "seconds": r.seconds, "warnings": r.warnings,
                "unseen": r.unseen, "seed": s, "role": role, "config": config.digest,
                "dropped": config.dropped, "params": dict(config.params), **extra}

    # -- reading --

    def _get(self, key: Key) -> dict:
        e = self.cache.get(key)
        if e is None:
            raise MissingEntries([key])
        return e

    def shard(self, config: Config, s: int, role: str) -> dict:
        """The cached entry of one seed: shard losses, correct (classification), meta. For role
        ORACLE the losses are those on shard (seed - 100)."""
        ck = (config.digest + role, s)
        if ck not in self._shard:
            self._shard[ck] = self._get(self.key(config, s, role))
        return self._shard[ck]

    def gains(self, x: Config, y: Config, role_x: str = "DECISION", role_y: str = "DECISION",
              shift: float = 0.0) -> tuple[np.ndarray, bool]:
        """Per-seed gains g_s = mean over shard V_s of (loss_Y + shift - loss_X), seeds paired by
        shard, and whether any fit read failed. shift adds to every per-example loss of Y (the
        shifted A/A pairs of SPEC 7.8)."""
        n = min(len(seed_indices(self.cfg, role_x)), len(seed_indices(self.cfg, role_y)))
        lx, ly, failed = [], [], False
        for i in range(n):
            ex = self.shard(x, SEED_OFFSET[role_x] + i, role_x)
            ey = self.shard(y, SEED_OFFSET[role_y] + i, role_y)
            failed |= ex["meta"]["status"] != STATUS_OK or ey["meta"]["status"] != STATUS_OK
            lx.append(ex["losses"])
            ly.append(ey["losses"] + shift)
        if failed:
            return np.full(n, np.nan), True
        return mean_gains(np.asarray(lx), np.asarray(ly)), False

    def oracle(self, config: Config) -> OracleStats:
        if config.digest not in self._oracle:
            u = np.array([float(self._get(self.key(config, s, "ORACLE"))["meta"]["u"])
                          for s in seed_indices(self.cfg, "ORACLE")])
            e = self._get(self.key(config, SUM, "ORACLE_SUM"))
            n = int(e["meta"]["n"])
            mean = (e["sum"].astype(np.float64) / n if n
                    else np.full(len(e["sum"]), np.nan))
            self._oracle[config.digest] = OracleStats(u=u, mean_loss=mean)
        return self._oracle[config.digest]

    def fit_rows(self, config: Config, role: str) -> list[dict]:
        """One record per fit of (config, role), for fits.tsv."""
        out = []
        for s in seed_indices(self.cfg, role):
            m = self._get(self.key(config, s, role))["meta"]
            out.append({"config_digest": config.digest, "seed_index": s, "role": role,
                        "status": m["status"], "seconds": float(m["seconds"]),
                        "warnings": int(m["warnings"]), "unseen_class": int(m["unseen"])})
        return out

    def correct(self, config: Config, role: str) -> list[np.ndarray]:
        """Per seed: whether each shard example was classified correctly (classification)."""
        if self.unit.kind != CLASSIFICATION:
            raise ValueError("correct is defined for classification only")
        return [np.asarray(self.shard(config, s, role)["correct"], dtype=bool)
                for s in seed_indices(self.cfg, role)]


# --- pool tasks (top level, so spawned workers can import them) ------------------------------

@dataclass(frozen=True)
class Task:
    config_path: str
    cache_dir: str
    task: str
    replicate: int
    families: tuple
    loops: tuple
    delta_star: tuple = ()        # phase 2: ((family, delta_star), ...)


def phase1(t: Task) -> dict:
    """Train everything phase 1 needs for the unit's families; returns fit counts and U(full)
    per family."""
    from .config import load
    from .tasks.registry import build
    cfg = load(t.config_path, strict=False)
    cache = Cache(t.cache_dir)
    data = build(cfg, t.task, cfg.stage, t.replicate)
    out = {"task": t.task, "replicate": t.replicate, "fits": 0, "u_full": {}}
    for f in t.families:
        store = UnitStore(cfg, cache, data, f)
        for c, role in plan(cfg, data, f, t.loops):
            out["fits"] += store.train(c, role)
        if {"D1", "D2"} & set(t.loops):
            out["u_full"][f] = store.oracle(full_config(f)).U
    return out


def phase2(t: Task) -> dict:
    """Run the D2 arms on the cached evidence and train the oracle of every final configuration
    not trained yet."""
    from .config import load
    from .loops import parallel
    from .tasks.registry import build
    cfg = load(t.config_path, strict=False)
    cache = Cache(t.cache_dir)
    data = build(cfg, t.task, cfg.stage, t.replicate)
    ident = identity(cfg, data)
    n = 0
    for f, delta in t.delta_star:
        store = UnitStore(cfg, cache, data, f)
        full = full_config(f)
        for a in parallel.run(full, list(data.components), ident.groups, store.gains, cfg.s0,
                              delta, cfg.alpha, cfg.power_target):
            n += store.train(full.without(a.dropped), "ORACLE")
    return {"task": t.task, "replicate": t.replicate, "fits": n}
