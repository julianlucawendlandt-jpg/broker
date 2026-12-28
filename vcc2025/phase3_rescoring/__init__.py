"""Phase 3: how much of the measurable signal do models actually capture?

Every model is scored here, through the same pinned scorer, on the same perturbations, against
the same truth. Raw scores are then normalised against Phase 1's null and ceiling, so the
question becomes "how much of what was measurable did this model find?" rather than "how close
to perfect is it?" — the second being a question the data's own noise forbids anyone to answer.

    baselines   the three mandatory in-house baselines, built and scored through this pipeline
    attainment  (score - null) / (ceiling - null), stored unclipped, with the reports
    headroom    the headroom set: real, large, uncaptured signal — the principal deliverable
    run         the phase, end to end
"""
