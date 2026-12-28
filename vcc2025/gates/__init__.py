"""The four validation gates. All must pass before any result is reported.

    g1_planted        inject known effects; the ceiling must track them and n80 must predict
    g2_null           inject nothing; the measurable rate must equal 0.05 within binomial error
    g3_extrapolation  the extrapolated ceiling must agree with the directly measured one
    g4_parity         the scorer must be the official one, and used the official way
    synthetic         control-only datasets with real guides and batches, for G1 and G2
    run               all four, with an exit code that is 0 only if every gate that ran passed
"""
