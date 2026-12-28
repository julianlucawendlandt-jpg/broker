"""Phase 1: how much of each perturbation's effect is measurable at all.

The ceiling is what the data's own replicate halves achieve against each other, in the official
metric's units, per perturbation, with an interval. The null is what a plausible but unrelated
answer achieves. A perturbation is measurable when the first exceeds the second.

    ladder       one replicate's split, its subsample rungs, and the arena calls they imply
    nulls        the mismatched-pair null, matched on cell count and depth
    extrapolate  the saturating-curve correction from half size to full size
    summary      per-perturbation medians, intervals, BH adjustment and the measurability gate
    calibrate    measures what an arena call really costs, so the budget is evidence not a guess
    run          the phase, end to end, checkpointed
"""
