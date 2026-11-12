"""Layer 4: core.forecast (FC-01 to FC-07)."""
from __future__ import annotations

import math

import numpy as np
import pytest

import inputs
from core import binning, folds, forecast, models, power
from core import types as t

INF = math.inf


def test_fc01_effective_depth_and_required_depth():
    assert math.isclose(forecast.n_eff(1000, 1000), 500.5, rel_tol=1e-12)
    assert math.isclose(forecast.n_eff(200, 50), 40.8, rel_tol=1e-12)
    assert forecast.n_eff(10, INF) == 10
    assert math.isclose(forecast.required_depth(40.8, 50), 200, rel_tol=1e-10)
    assert forecast.required_depth(51, 50) == INF


def test_fc02_information_with_and_without_baseline_columns():
    h = np.array([1.0, 0, 0, 0])
    assert math.isclose(forecast.information(inputs.UNIFORM, h, None, 100), 18.75, rel_tol=1e-12)
    h_ramp = np.array([0.0, 0, 1, 1])
    assert math.isclose(forecast.information(inputs.RAMP, h_ramp, None, 80), 15.0, rel_tol=1e-12)
    assert abs(forecast.information(inputs.RAMP, h_ramp, h_ramp[:, None], 80)) <= 1e-10


def test_fc03_detection_threshold():
    c, _ = forecast.power_from(forecast.gain_distribution(0.0, 1.0, 1, 1000, 5), 0.05)
    assert math.isclose(c, 0.0013256, abs_tol=5e-8)


def test_fc04_power():
    _, pw = forecast.power_from(forecast.gain_distribution(0.005, 1.0, 1, 1000, 5), 0.05)
    assert round(pw, 4) == 0.8167


@pytest.mark.parametrize(("F", "d", "N", "K"), [(1.0, 1, 1000, 5), (4.9, 3, 200, 2),
                                                (1.2, 120, 10**6, 10)])
def test_fc05_zero_effect_gives_power_alpha(F, d, N, K):
    s = forecast.signal_from_info(0.0, 0.37)
    assert s == 0.0
    _, pw = forecast.power_from(forecast.gain_distribution(s, F, d, N, K), 0.05)
    assert math.isclose(pw, 0.05, abs_tol=1e-12)


def _baseline_fit(ds):
    view = folds.make_view(ds, "R1", [u.id for u in ds.units], binning.bin_map(ds.units, 1),
                           "main")
    return models.GLM(["pos"], []).fit(view)


def test_fc06_non_likelihood_metric():
    ds, _ = inputs.synthetic(N=50, U=20, seed=6)
    result = forecast.forecast(ds, _baseline_fit(ds), "pause", 0.5, INF, t.Design(R=2, N=50),
                               "AUROC", 0.05)
    assert result.status == "NOT_APPLICABLE"
    assert result.power is None


@pytest.mark.slow
@pytest.mark.parametrize(("N", "U", "delta"), [(200, 400, 0.5), (5, 20, 0.5),
                                               (200, 400, 0.25), (5, 20, 0.25)])
def test_fc07_forecast_agrees_with_simulated_power(N, U, delta):
    template, _ = inputs.synthetic(N=N, U=U, R=2, seed=7)
    design = t.Design(R=2, N=N)
    base = _baseline_fit(template)
    predicted = forecast.forecast(template, base, "pause", delta, INF, design, "loglik", 0.05)
    simulated = power.estimate(template=template, base=base, h="pause", delta=delta, beta=INF,
                               design=design, baseline=models.GLM(["pos"], []),
                               candidate=models.GLM(["pos"], ["pause"]), n_folds=None,
                               bin_map=binning.bin_map(template.units, 1), min_total=1,
                               n_sim=100, alpha=0.05, seed=7)
    assert abs(predicted.power - simulated.power) <= 0.15, (predicted.power, simulated.power)
