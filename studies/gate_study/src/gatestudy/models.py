"""Model families M1-M3 (SPEC 4.2) and per-example losses.

Scalers are fitted on the training set only (they live inside the pipeline). Losses are always
on the original target scale: log-loss for classification, squared error for regression.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from .types import CLASSIFICATION, REGRESSION

EPS = 1e-15

M2_FIXED = {"max_iter": 500, "early_stopping": True, "validation_fraction": 0.1,
            "n_iter_no_change": 20}
M3_FIXED = {"hidden_layer_sizes": (128, 64), "alpha": 1e-4, "learning_rate_init": 1e-3,
            "batch_size": 256, "max_iter": 200, "early_stopping": True,
            "validation_fraction": 0.1, "n_iter_no_change": 10}
M2_SPACE = ("learning_rate", "max_leaf_nodes", "min_samples_leaf", "l2_regularization")
M3_SPACE = ("hidden_layer_sizes", "alpha", "learning_rate_init")


def _params(family: str, params: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {"M1": (), "M2": M2_SPACE, "M3": M3_SPACE}[family]
    unknown = set(params) - set(allowed)
    if unknown:
        raise ValueError(f"{family}: parameters {sorted(unknown)} are not in its search space")
    out = dict(params)
    if "hidden_layer_sizes" in out:
        out["hidden_layer_sizes"] = tuple(int(v) for v in out["hidden_layer_sizes"])
    return out


def build(family: str, kind: str, params: Mapping[str, Any], random_state: int) -> Any:
    """The scikit-learn estimator or pipeline of `family` for `kind`, with `params` overriding the
    fixed settings (D3) and random_state set wherever the estimator takes one."""
    from sklearn.compose import TransformedTargetRegressor
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.neural_network import MLPClassifier, MLPRegressor
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if kind not in (CLASSIFICATION, REGRESSION):
        raise ValueError(f"kind {kind!r}")
    p = _params(family, params)
    rs = int(random_state)
    if family == "M1":
        est = (LogisticRegression(C=1.0, max_iter=1000, random_state=rs)
               if kind == CLASSIFICATION else Ridge(alpha=1.0, random_state=rs))
        return make_pipeline(StandardScaler(), est)
    if family == "M2":
        cls = (HistGradientBoostingClassifier if kind == CLASSIFICATION
               else HistGradientBoostingRegressor)
        return cls(**{**M2_FIXED, **p}, random_state=rs)
    if family == "M3":
        if kind == CLASSIFICATION:
            return make_pipeline(StandardScaler(),
                                 MLPClassifier(**{**M3_FIXED, **p}, random_state=rs))
        return TransformedTargetRegressor(
            regressor=make_pipeline(StandardScaler(),
                                    MLPRegressor(**{**M3_FIXED, **p}, random_state=rs)),
            transformer=StandardScaler())
    raise ValueError(f"family {family!r}")


def featureless(kind: str) -> Any:
    """The model of a configuration with every component dropped (a D2 arm may drop them all):
    the class prior or the training mean. No family can be fitted on zero columns, and the true
    loss of such a final configuration is the loss of this baseline."""
    from sklearn.dummy import DummyClassifier, DummyRegressor
    if kind == CLASSIFICATION:
        return DummyClassifier(strategy="prior")
    if kind == REGRESSION:
        return DummyRegressor(strategy="mean")
    raise ValueError(f"kind {kind!r}")


def per_example_loss(est: Any, X: np.ndarray, y: np.ndarray, kind: str
                     ) -> tuple[np.ndarray, np.ndarray | None, int]:
    """(losses, correct, n_unseen). Classification: -log(max(p(y_i), 1e-15)), with the class
    column found through est.classes_; a label the model never saw gets probability 1e-15 and is
    counted in n_unseen; correct = (predicted class == label). Regression: (y - yhat)^2 and
    correct None."""
    if kind == CLASSIFICATION:
        proba = np.asarray(est.predict_proba(X), dtype=np.float64)
        classes = np.asarray(est.classes_)
        pos = {c.item() if hasattr(c, "item") else c: j for j, c in enumerate(classes.tolist())}
        col = np.asarray([pos.get(v, -1) for v in np.asarray(y).tolist()], dtype=np.int64)
        seen = col >= 0
        p = np.full(len(y), EPS)
        p[seen] = proba[np.flatnonzero(seen), col[seen]]
        losses = -np.log(np.maximum(p, EPS))
        correct = classes[np.argmax(proba, axis=1)] == np.asarray(y)
        return losses, correct, int((~seen).sum())
    yhat = np.asarray(est.predict(X), dtype=np.float64)
    return (np.asarray(y, dtype=np.float64) - yhat) ** 2, None, 0
