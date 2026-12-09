"""The A/A pairs of every D1 configuration (SPEC 7.8), oracle-seed shard scoring, the block
bootstrap of V1-V3, and the exclusion of NOT_EVALUATED decisions from E1 (SPEC 5.6)."""
import math
from pathlib import Path

import numpy as np
import pytest

from gatestudy import aa, analysis, stats, train
from gatestudy.cache import Cache
from gatestudy.config import load
from gatestudy.endpoints import outcome_row
from gatestudy.framework import derive
from gatestudy.rules import Arm, Context
from gatestudy.tasks.registry import build
from gatestudy.types import NOT_EVALUATED, Config, Decision, Truth, UnitKey

SMOKE = Path(__file__).resolve().parents[1] / "configs" / "smoke.yaml"


def test_every_d1_configuration_gives_one_pair_full_uses_the_aa_stream():
    full = Config("M2")
    got = aa.configs(full, ["z01", "z02", "r1"])
    assert [c for c, _ in got] == ["", "z01", "z02", "r1"]
    assert got[0][1] == full and got[1][1] == full.without({"z01"})
    assert aa.stream(full, full) == "AA"
    assert all(aa.stream(c, full) == "ORACLE" for _, c in got[1:])


def test_pairs_read_x_from_the_stream_and_shift_y():
    calls = []

    def gains(x, y, role_x, role_y, shift):
        calls.append((x, y, role_x, role_y, shift))
        return np.zeros(3), False

    full = Config("M3")
    c = full.without({"z05"})
    aa.pairs(gains, c, full, 1.5, 0.2)
    aa.pairs(gains, full, full, 0.0, 0.2)
    assert calls[0] == (c, c, "ORACLE", "DECISION", pytest.approx(0.3))
    assert calls[1] == (full, full, "AA", "DECISION", 0.0)


def test_decision_ids_are_unique_per_configuration():
    ctx = Context(delta_star=0.1, alpha=0.05, power_target=0.8, looks=(5, 10, 15, 20),
                  futility_power=0.4)
    unit = UnitKey("T1", "M2", "SMOKE", 0)
    full = Config("M2")
    g = derive(1, "g").normal(0, 0.1, 20)
    ids = set()
    for comp, c in aa.configs(full, ["z01", "z02"]):
        for o, _ in aa.outcomes(unit, c, comp, g, False, 0.0, ctx, 5, 20):
            ids.add((o.decision.decision_id, o.arm))
    assert len(ids) == 3 * 2 * len(aa.arm_list(5, 20))


def test_oracle_fit_scores_its_shard_like_a_plain_fit(tmp_path):
    cfg = load(SMOKE)
    unit = build(cfg, "T1", "SMOKE", 0)
    config = Config("M2").without({"z03"})
    both = train.fit_and_score(cfg, unit, config, 103, unit.splits.audit,
                               extra_rows=unit.splits.shards[3])
    audit = train.fit_and_score(cfg, unit, config, 103, unit.splits.audit)
    shard = train.fit_and_score(cfg, unit, config, 103, unit.splits.shards[3])
    assert both.status == "OK"
    np.testing.assert_allclose(both.losses, audit.losses, rtol=0, atol=1e-12)
    np.testing.assert_allclose(both.extra_losses, shard.losses, rtol=0, atol=1e-12)
    np.testing.assert_array_equal(both.extra_correct, shard.correct)

    store = train.UnitStore(cfg, Cache(tmp_path), unit, "M1")
    full = train.full_config("M1")
    c = full.without({"z03"})
    store.train(c, "DECISION")
    store.train(c, "ORACLE")
    e = store.shard(c, 100 + 7, "ORACLE")
    assert len(e["losses"]) == len(unit.splits.shards[7])
    g, failed = aa.pairs(store.gains, c, full, 0.0, 0.1)
    assert not failed and g.shape == (cfg.n_decision,)
    # M1 is deterministic: the oracle and decision streams are the same fit, so the A/A gain
    # is exactly zero on every shard. This is why M1 is excluded from V1-V3.
    assert np.all(g == 0.0)


def test_ratio_bootstrap():
    gen = derive(3, "rb")
    # A constant ratio in every block: the interval is that ratio.
    lo, hi = stats.ratio_bootstrap([1, 2, 3, 4], [10, 20, 30, 40], ["a", "a", "b", "b"], 500,
                                   gen)
    assert lo == pytest.approx(0.1) and hi == pytest.approx(0.1)
    # One block per stratum: nothing to resample.
    lo, hi = stats.ratio_bootstrap([1, 5], [10, 10], ["a", "b"], 200, derive(3, "rb2"))
    assert lo == pytest.approx(0.3) and hi == pytest.approx(0.3)
    # Spread between blocks widens the interval around the pooled rate.
    num = np.array([0, 1, 2, 0, 3, 1, 0, 2.0])
    den = np.full(8, 20.0)
    lo, hi = stats.ratio_bootstrap(num, den, ["a"] * 4 + ["b"] * 4, 2000, derive(3, "rb3"))
    assert lo < num.sum() / den.sum() < hi
    assert math.isnan(stats.ratio_bootstrap([], [], [], 10, derive(3, "rb4"))[0])


def test_not_evaluated_decisions_leave_the_error_denominator():
    unit = UnitKey("T1", "M2", "SMOKE", 0)
    ctx = Context(delta_star=0.1, alpha=0.05, power_target=0.8, looks=(5, 10, 15, 20),
                  futility_power=0.4)
    d = Decision(unit=unit, loop="D1", decision_id="d", kind="ADD", x=Config("M2"),
                 y=Config("M2").without({"z01"}), incumbent="Y", component="z01")
    o = Arm("VERDICT@5", "VERDICT", 5, frozenset()).choose(d, np.full(20, np.nan), ctx,
                                                           failed=True)
    assert o.label == NOT_EVALUATED and o.choice == "Y"
    truth = Truth(mu=0.5, se=0.01, region="X", ambiguous=False, se_seed=0.0, se_audit=0.0)
    row = outcome_row(o, truth)
    assert math.isnan(row["error"])        # not scored as a missed gain
    rows = [{**{k: str(v) for k, v in row.items()}, "error": "NaN"},
            {"arm": "VERDICT@5", "task": "T1", "replicate": "0", "region": "X", "error": "1.0"}]
    assert analysis.errors_by_block(rows, "VERDICT@5") == {("T1", 0): (1.0, 1)}
