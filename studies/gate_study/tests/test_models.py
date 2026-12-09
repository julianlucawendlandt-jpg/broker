import numpy as np
import pytest
from sklearn.metrics import log_loss, mean_squared_error

from gatestudy import models
from gatestudy.framework import derive


def _data(kind, n=400):
    gen = derive(8, kind)
    X = gen.standard_normal((n, 4))
    if kind == "classification":
        y = (X[:, 0] + 0.5 * gen.standard_normal(n) > 0).astype(int)
    else:
        y = X[:, 0] * 2 + gen.standard_normal(n)
    return X, y


@pytest.mark.parametrize("family", ["M1", "M2", "M3"])
def test_mean_loss_equals_sklearn(family):
    X, y = _data("classification")
    est = models.build(family, "classification", {}, 1).fit(X[:300], y[:300])
    losses, correct, unseen = models.per_example_loss(est, X[300:], y[300:], "classification")
    assert losses.mean() == pytest.approx(log_loss(y[300:], est.predict_proba(X[300:])), rel=1e-9)
    assert np.array_equal(correct, est.predict(X[300:]) == y[300:]) and unseen == 0
    X, y = _data("regression")
    est = models.build(family, "regression", {}, 1).fit(X[:300], y[:300])
    losses, correct, _ = models.per_example_loss(est, X[300:], y[300:], "regression")
    assert losses.mean() == pytest.approx(mean_squared_error(y[300:], est.predict(X[300:])),
                                          rel=1e-12)
    assert correct is None


def test_unseen_class_gets_tiny_probability():
    X, y = _data("classification")
    est = models.build("M1", "classification", {}, 1).fit(X[:300], y[:300])
    y_test = y[300:].copy()
    y_test[:3] = 7
    losses, _, unseen = models.per_example_loss(est, X[300:], y_test, "classification")
    assert unseen == 3 and np.allclose(losses[:3], -np.log(1e-15))


def test_search_space_parameters_are_applied_and_checked():
    est = models.build("M2", "regression", {"learning_rate": 0.05, "max_leaf_nodes": 9}, 3)
    assert est.learning_rate == 0.05 and est.max_leaf_nodes == 9 and est.random_state == 3
    with pytest.raises(ValueError):
        models.build("M2", "regression", {"hidden_layer_sizes": (8,)}, 3)


def test_featureless_configuration_is_fitted_not_failed():
    from pathlib import Path

    from gatestudy import train
    from gatestudy.config import load
    from gatestudy.tasks.registry import build
    from gatestudy.types import Config
    cfg = load(Path(__file__).resolve().parents[1] / "configs" / "smoke.yaml")
    unit = build(cfg, "T1", "SMOKE", 0)
    everything = Config("M2").without(set(unit.components))
    r = train.fit_and_score(cfg, unit, everything, 100, unit.splits.audit)
    assert r.status == "OK"
    prior = unit.y[unit.splits.train].mean()
    y = unit.y[unit.splits.audit]
    expect = -(y * np.log(prior) + (1 - y) * np.log(1 - prior))
    assert np.allclose(r.losses, expect)
