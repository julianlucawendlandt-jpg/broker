"""Pair-level signal: what property of a (knockout, measured gene) pair predicts a response.

The parent package scores one label per *unit* - a perturbation, or a gene. That is a different
question, and the framework's `group_gain` can only ask it: `group_gain(sums, model_of, base_of,
pseudocount)` takes labels per unit and fits one distribution over bins per group of units, so a
bin's group cannot depend on the unit. A pair property is exactly a bin whose group depends on
the unit, and no arrangement of those arguments expresses one. Hence a new objective here, rather
than a new caller of the old one.

* `objective` - the model, its two exact zeros, and the sparse path the exhaustive sweep runs on.
* `nulls` - the pairing permutation and the gene permutation.
* `features` - hypotheses from annotation and from position in the genome.
* `coexpress` - baseline co-expression, streamed from the control cells.
* `discovered` - hypotheses whose membership comes from the data: co-expression neighbourhoods,
  modules, and blocks found by alternating thresholding with no vocabulary at all.
* `run` - the command line; writes one ranked `pairs.tsv`.

Findings are in `RESULTS_PAIRS.md`.
"""
