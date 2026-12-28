# VCC 2025 recoverability analysis

How much of the Virtual Cell Challenge 2025 training data is measurable at all, which classes of
information explain the differences, and which perturbations contain real signal that no model
recovers.

This folder applies the repository's recoverability framework (`src/core`, `src/evalcore`) to the
challenge data **without changing a line of it**. Framework modules are imported, not copied;
where this analysis needs something the framework does not provide, the new code lives here and
says in its own docstring what it adds and why. The precedent is `berlin/`, which does the same
for a different dataset.

## The one hard rule

**Every metric value in every output comes from the official `cell-eval` scorer, version 0.8.2,
and from nothing else.** DES, PDS and MAE are never reimplemented. `vcclib/scorer.py` is the only
module that produces a metric value, it refuses to run if the pinned version is absent, and there
is no fallback path. Every table carries `scorer`, `scorer_version` and `scorer_official` in each
row, so no number can be mistaken for a comparable one.

## Prior art, stated plainly

`cell-eval` 0.8.2 already ships `MetricsEvaluator.compute_ceiling()`, which implements a disjoint
split-half ceiling with a Spearman–Brown correction (`_disjoint_halves`, `SB_METRICS`,
`_spearman_brown_correct`). Any claim that no upper bound has been published needs that
qualification, and this project does not make it.

What that function does not do, and what this analysis adds:

| | `compute_ceiling` | here |
|---|---|---|
| split | one unstratified seed | stratified on guide × batch × depth quartile, R replicates |
| control | one shared control mean | the control is split too; each side keeps its own |
| reporting | one number averaged over perturbations | per perturbation, with an interval |
| null | none | mismatched pair, matched on cell count and depth |
| measurability | not tested | tested, with Benjamini–Hochberg at q = 0.05 |
| full-size correction | Spearman–Brown only, NaN for MAE | a subsample ladder and a saturating fit, all three metrics |

`compute_ceiling` is a free cross-check on the aggregate, and `extrapolate.agreement()` compares
against it rather than ignoring it.

## What it produces

    phase0  data contract, cell index, per-cell covariates, knockdown efficacy
    phase1  ceiling_summary.tsv   per-perturbation ceiling, null, and measurability
    phase2  attribution.tsv       ranked feature blocks against stratified nulls
    phase3  headroom.tsv          real, large, uncaptured signal — the deliverable
    gates   g1..g4                validation; all four must pass before anything is reported

## Running it

Needs `requirements.txt`, most of all `cell-eval==0.8.2`. The matrix is ~15 GB on disk and about
1.9 billion non-zeros; nothing here holds it dense.

```bash
python -m phase0_contract.run      --source TRAIN.h5ad --out out/phase0
python -m phase0_contract.sorted_copy --source TRAIN.h5ad --phase0 out/phase0   # optional
python -m phase1_ceiling.calibrate --source out/phase0/sorted.h5ad --phase0 out/phase0 \
    --out out/calibration --sorted-source          # measures the memory budget below
python -m phase1_ceiling.run       --source out/phase0/sorted.h5ad --phase0 out/phase0 \
    --out out/phase1 --sorted-source --replicates 20 --null-draws 200 \
    --ladder 25 50 100 200 400 --null-rung 100 --max-cells-per-side 80000
python -m phase2_attribution.de    --source out/phase0/sorted.h5ad --phase0 out/phase0 \
    --out out/phase2
python -m phase2_attribution.run   --phase0 out/phase0 --phase1 out/phase1 --out out/phase2 \
    --de-table out/phase2/de_table.tsv
python -m phase3_rescoring.run     --source out/phase0/sorted.h5ad --phase0 out/phase0 \
    --phase1 out/phase1 --out out/phase3 --sorted-source
python -m gates.run                --source out/phase0/sorted.h5ad --phase0 out/phase0 \
    --out out/gates --sorted-source
```

## Why the arena has a measured size budget

`cell_eval._types._anndata.PerturbationAnndataPair._bulk_anndata` calls `matrix.toarray()` and
builds a polars frame from the result. One scorer call's memory therefore scales as
cells × genes, not as non-zeros. At 18 080 genes this is the binding constraint on the whole
analysis, and it is why:

* arena calls run **serially**, each with every thread, rather than in a process pool;
* `--max-cells-per-side` exists at all, and comes from `phase1_ceiling/calibrate.py` measuring
  real calls in child processes rather than from an estimate;
* the ladder's top rung is **capped** at what fits instead of being the full half.

Measured on an 8-vCPU, 31 GB machine: 16 399 cells/side → 5.2 GiB and 197 s; 49 561 cells/side →
14.2 GiB and 350 s. Roughly 0.27 MiB and 4.4 ms per cell above a ~1 GB floor.

## Determinism

All randomness derives from one root seed through `core.rng.derive`, keyed on a path such as
`phase1/pert=TMSB4X/rep=7/m=100`. Every output row carries its own `seed_path`, and
`SeedPath.parse` is the exact inverse of it, so **any single cell of any table can be reproduced
in isolation** without rerunning the phase. Tables are sorted before writing and floats are
formatted to a fixed precision, so two runs of the same configuration are byte-identical; the
manifest's digest deliberately excludes wall-clock timings, which cannot be.

## Known weaknesses

These are properties of the data and the available annotation, not of the implementation. They
are repeated in the relevant modules' docstrings and in the manifests.

* **Guide variance is barely estimable.** 142 of 150 perturbations have a single guide, so the
  guide-split component exists for 8. `guide_halves` returns `None` for the rest, and the
  summary records that rather than reporting zero.
* **Five knockdowns barely worked**: HIRA (−0.32), KAT2A (−0.16), MAU2 (−0.16), SSBP1 (−0.14),
  STAT6 (−0.25) log2 fold change on their own transcript. Phase 0 flags them, and the knockdown
  block in Phase 2 is what separates "the reagent failed" from "the knockdown worked and nothing
  downstream happened". Conflating those two is the most likely way for this analysis to reach a
  wrong conclusion.
* **Functional annotation is mostly from cancer cell lines**, while this is H1 embryonic stem
  cells. Any `target_function` or `cell_context_fit` result carries that caveat, which is
  recorded with the block.
* **No annotation table ships with this folder.** The blocks needing one are declared, and
  reported as *not supplied* when absent. None is invented: an absent block is a stated gap in
  the feature set, and a fabricated one would be a fabricated finding.
* **G4 is not leaderboard parity.** Arc published the metrics and the aggregation rule but not
  per-metric leaderboard values, so the gate checks that two routes to the same pinned scorer
  agree and that each metric's orientation reproduces the official baseline-relative score. That
  is worth having and it is not the same thing, and `gates/g4_parity.py` says so at length.
* **PDS saturates in a split-half arena.** Asked to tell one half of a perturbation's own cells
  from 144 other perturbations' truths, the metric is right for most perturbations, so the
  half-size PDS is exactly 1.0 and there is no headroom to extrapolate into. Those rows are
  reported with `ceiling_basis = saturated` and clamped to the metric's bound; an uncapped
  saturating fit produced PDS ceilings of 1.03, which is not a measurement of anything.
* **29 perturbations were alone in their null stratum** at decile × decile matching and were
  folded into the nearest occupied stratum, so their null is matched less closely than the rest.
  Dropping them would have removed the largest and smallest perturbations, which are the tails
  the analysis is about.

## Layout

    vcclib/              the shared kernel
      errors    seeds    tables    stats    manifest    checkpoint    parallel
      sparsity  adata    index     splits   pseudobulk  scorer       arena
    phase0_contract/     what the file actually contains
    phase1_ceiling/      what is measurable
    phase2_attribution/  what explains it
    phase3_rescoring/    what models capture of it
    gates/               whether any of it may be believed
    tests/               84 tests; no test produces a metric value

`vcclib` is layered and the layering is enforced by import direction: `errors` depends on
nothing, and `scorer` and `arena` sit on top of everything else.
