"""The machinery behind the models: layouts, design matrices, likelihood and optimisation.

    layout        rows and bins of a set of units; the identity-keyed memo
    design        design matrices, their memo and the row pattern of non-zero pairs
    likelihood    normalised log q, binned log-likelihood, gradient and Fisher information
    optimization  penalised GLM objective, Newton's method, convergence check
"""
