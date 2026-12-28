"""Pair-level hypotheses generated from a per-gene feature table.

The earlier pair study asked a short list of curated questions: is the measured gene in the same
complex, the same pathway, the same 100 kb window. That samples only what a database happens to
record as a relation, which is the same bias the published models inherit. This package replaces
the list with a generator.

    table      one row per measured gene, every column carrying its source
    relations  rules over *pairs* of those rows, which is the only thing the objective can score
    run        two-stage nulls, Benjamini-Hochberg, and the knockout-side power flag

The constraint that shapes all of it: the pair objective scores any property of one gene alone at
exactly zero. A feature vector is not a hypothesis. Every hypothesis is a function of both
vectors - a shared value, a bounded difference, a match, a shared element - and a developer who
marks "genes with high GC" and gets zeros is seeing the objective work, not fail.
"""
