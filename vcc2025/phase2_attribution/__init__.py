"""Phase 2: which classes of information carry signal, and which only appear to.

Ranked attribution of feature blocks against stratified permutation nulls. The ranking is of
*blocks* rather than features, because a few hundred perturbations cannot resolve hundreds of
correlated annotations — a fact `blocks` establishes before any attribution is attempted.

    glm       the likelihood engine: Gaussian, Bernoulli and negative binomial
    blocks    the identifiability pre-check, and the rule that decides what may be reported
    features  the three feature spaces, and an honest account of what is not in them
    folds     folds grouped by perturbation and respecting clusters, frozen once
    shapley   order-independent decomposition of held-out log likelihood
    nulls     stratified permutation nulls: biology or bookkeeping?
    de        the official differential-expression table, from the pinned scorer
    run       the phase, end to end
"""
