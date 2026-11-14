"""Layer 2: position-profile models. Fit on a View, score held-out counts, cache fits.

A model gives each unit a probability distribution over its positions; unit totals are
conditioned on, so abundance never enters. Log-likelihoods omit the multinomial coefficient and
are computed on the bins of the view's BinMap.

`models` holds the models, their fits and the FitCache; `utils` the machinery they share. The
names below are the package's interface.
"""
from .models import (GLM, FitCache, Fixed, FixedFit, FittedModel, GLMFit, Mechanistic,
                     MechanisticFit, model_key)
from .utils.design import DesignMatrix, design_matrix, release_designs
from .utils.layout import Layout, layout, view_layout
from .utils.likelihood import conditional_logp, fisher_information, loglik_binned
from .utils.optimization import newton_solve, penalized_objective

__all__ = ["GLM", "DesignMatrix", "FitCache", "Fixed", "FixedFit", "FittedModel", "GLMFit",
           "Layout", "Mechanistic", "MechanisticFit", "conditional_logp", "design_matrix",
           "fisher_information", "layout", "loglik_binned", "model_key", "newton_solve",
           "penalized_objective", "release_designs", "view_layout"]
