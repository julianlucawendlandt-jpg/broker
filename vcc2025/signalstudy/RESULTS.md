# Feature signal analysis — results

Two runs, both on the Virtual Cell Challenge 2025 training split, both scored by
`objectives.cross_rep_gain` unmodified over the two Phase 1 split halves registered as
`INDEPENDENT` replicates. Nothing here is a model score and nothing is normalised by a ceiling.

| | perturbation mapping | transposed gene mapping |
|---|---|---|
| run id | `r_5c054052d8f4` | `r_b53fedc8485d` |
| units | 145 perturbations (116 consumed) | 16,038 measured genes (12,831 consumed) |
| bins | 18,080 measured genes | 145 perturbations |
| counts tensor | `(2, 145, 18080)`, 10,376,438,864 reads, `95eb9351a69f…` | `(2, 16038, 145)`, 10,376,358,346 reads, `288578bf0638…` |
| stop | `CAP` at fraction 0.8, 3 steps | `CAP` at fraction 0.8, 4 steps |
| `min_subsample_units` | **30** (framework floor is 1000) | 1000, not overridden |
| rows in `signal.tsv` | 200 — 169 ranked, 31 screened out | 42 — 38 ranked, 4 screened out |
| STRONG | 125 of 169 | 10 of 38 |
| wall time | 686 s | 739 s |
| parity, recomputed gain vs recorded | max abs error **0.0** | max abs error **0.0** |

The frozen pre-registered list is pinned by `attributes.DIGEST = 72c83040c6f811b0d929eafdb3a817ce`
rather than a commit hash: the code reaches the compute host by `tar` over SSH, not by checkout,
so `git_commit` reads `unknown` in both provenance files. The digest covers the attribute names,
sources, kinds and quantile counts, which is what the freeze was for.

## The null, and why it is the most important column

`gain_per_read` is measured against a pooled baseline, so a gain of zero is the *model-level*
null. It is not the null a reader needs. Two replicate halves of one perturbation hold nearly the
same profile, so **any** partition of the units separates real differences between units and earns
a positive gain. Every one of the 169 ranked candidates has a positive gain. Positive is not the
question.

So each ranked row also carries a size-preserving permutation null: 50 reshuffles of which unit
sits in which group, holding the group sizes fixed, seeded from the run's root seed. It asks the
only question that matters — does *this* assignment of units to groups beat an arbitrary
assignment of the same shape? `null_median`, `null_p95`, `null_max` and the ratio
`gain_over_null` are in the table. The null is per-candidate and comparable only with its own
row's gain: a two-group split has a smaller null than a four-group split, so the ratios do not
rank candidates against each other.

It changes the reading of the perturbation run completely:

- gain / null median: **min 0.82, median 2.13, max 14.80**
- above their own null's maximum over 50 permutations: **66 of 169**
- below their own null's 95th percentile: **74 of 169**
- both STRONG *and* above their null's maximum: **47 of 169**, i.e. 78 of the 125 STRONG
  candidates are stable but not distinguishable from an arbitrary grouping of the same shape

Stability selection and the permutation null answer different questions, and both are needed.
Stability asks whether a rule reappears when the units change; the null asks whether the rule's
partition carries more than its own shape does. A candidate can pass one and fail the other, and
78 here do.

## Perturbation mapping: which properties of a knocked-down gene predict its response profile

Pre-registered candidates, in the run's own rank order:

| rank | attribute | gain/read | gain ÷ null median | verdict |
|---|---|---|---|---|
| 1 | `effect_magnitude` | 3.574e-4 | 4.3 | **scale reference, not a finding** |
| 4 | `median_depth` | 2.111e-4 | 2.6 | above its null's maximum |
| 13 | `cells_per_perturbation` | 1.304e-4 | 1.6 | above its null's maximum |
| 14 | `target_detection_rate` | 1.174e-4 | 1.4 | **inside its own null** |
| 19 | `target_basal_dispersion` | 1.039e-4 | 1.3 | **inside its own null** |

`knockdown_efficacy` and `target_basal_expression` are not in that list because both were screened
out as `REDUNDANT` against `target_detection_rate` at |rho| > 0.9. They are recorded in
`signal.tsv` with their drop reason and the key they were redundant against, not omitted. All
three are facets of one thing — how much of the target transcript is present — and the subsystem
was right to collapse them. `dominant_batch` held one level only after the minimum-support rule
and was never encoded; that is a note in the manifest.

**The finding is mostly negative, and it is about confounding rather than biology.**
`effect_magnitude` ranks first by construction: it is built from the response profile, which is
nearly the outcome, and the specification said in advance that it would top the table. Setting it
aside, the two attributes that clear their nulls are **`median_depth` and
`cells_per_perturbation`** — properties of how the perturbation was *measured*, not of the gene
that was knocked down. The attributes that describe the target gene itself — its basal expression,
its dispersion, its detection rate — sit inside their own permutation nulls despite each scoring a
strength of 1.00.

All 142 ranked subgroup conjunctions are recombinations of those same pre-registered attributes,
because that is what the conditions are defined over; the top ones (`effect_magnitude>=3`,
`knockdown_efficacy>=1 & effect_magnitude>=3`) reach higher ratios than the quartile splits mainly
because a binary split has a lower null, not because they are finding something new. Of the 22
factorisation candidates exactly one is STRONG (strength 0.90, ratio 6.3), and it is flagged
`not_out_of_sample`: the basis is fitted on replicate 0 and the loadings measured on replicate 1,
but the bands are quantiles of those loadings over the same units the objective then scores, so
the grouping is not independent of the data it is judged on.

## Transposed gene mapping: which properties of a readout gene decide which perturbations move it

This run sits inside the subsystem's design range — 10,265 units per strength subsample against a
floor of 1,000 — and it shows. Median gain ÷ null is **22.0**, and **36 of 38** ranked candidates
clear their own null's maximum.

| rank | candidate | gain/read | gain ÷ null median | strength |
|---|---|---|---|---|
| 1 | `gene_detection_rate` (4 groups) | 6.499e-5 | 22.0 | 1.00 |
| 2 | `gene_basal_expression>=3 & gene_detection_rate>=3` | 4.200e-5 | 45.8 | 1.00 |
| 3 | `gene_basal_dispersion` (4 groups) | 3.777e-5 | 12.5 | 1.00 |
| 4 | `gene_basal_dispersion>=3` | 1.826e-5 | 18.2 | 1.00 |
| 9 | factor 6, loading band 5 | 2.297e-5 | 24.7 | 0.98 |
| 10 | factor 6, loading band 1 | 2.236e-5 | 23.4 | 0.94 |

Two factorisation candidates survive here where 21 of 22 failed on the perturbation side — with
16,038 units the components do reappear across subsamples. `gene_basal_expression` and
`gene_pooled_abundance` were screened `REDUNDANT` against `gene_detection_rate`, the same collapse
as on the perturbation side. Nothing built from a gene's *responses* was offered as a candidate,
because that is the outcome.

Two numbers to keep in view: 2,042 of 18,080 genes hold fewer than 145 pooled reads or are absent
from the control statistics and are not units; and **44 proposals named more than 4,096 units and
could not be encoded**, so they never became candidates and have no row. Both are manifest notes.
The second is a limit of this study's encoding, described next.

## What did not run, and what cannot be asked

- **The gene-set family contributed nothing.** No GMT library is on the compute host, so
  `GeneSetModule` proposed zero candidates. This is the family the specification ranks *first* by
  value per unit of work, and it is the one gap most worth closing: `--gene-sets <file.gmt>` is
  already wired and needs only a library.
- **The embedding-cluster family contributed nothing**, for the same reason — no embedding on
  disk.
- **All seven annotation-gated attributes were declared and not run**: transcription-factor
  status, protein-complex membership, paralog presence, regulatory out-degree, pluripotency-network
  membership, stem-cell essentiality, clustered gene embedding. They are listed with their
  `needs` and `provenance` in `provenance.json` under `pre_registered.gated`. **Essentiality drawn
  from cancer cell lines is a known mismatch for H1 ESC** and is flagged as such in
  `attributes.GATED`; it should not be used here without that caveat travelling with it.
- **Sequence-pattern candidates did not run.** `sequence_field` carries this study's encoded
  attribute string, not promoter sequence, so `KmerAssocModule` and `GappedPairModule` have
  nothing to find. Pointing `sequence_field` at real promoter sequence is a separate run.
- **The (perturbation, gene) pair level is not covered at all.** Every candidate here is one
  integer label per unit, so no property of a *pair* — whether this gene responds to this
  perturbation because they share a complex, a pathway, a regulator — can be expressed. The ranked
  table does not test those and must not be read as having found them absent. That is the known
  blind spot the specification names, and it is the obvious second study.
- **Stability over 145 units is coarser than the mechanism was designed for.** `run_discovery`
  refuses to start below 1,000 units per strength subsample; the perturbation run lowers that floor
  to 30 and measures stability over 93 units per subsample. The manifest says so in those words.
  The gene run does not override the floor and its manifest says that instead.

## Reproducing

```bash
python -m signalstudy.run --phase0 <phase0> --phase1 <phase1> \
  --tensor <out>/counts_tensor.npz --out <out>                       # perturbations
python -m signalstudy.run --phase0 <phase0> --phase1 <phase1> \
  --tensor <out>/counts_tensor.npz --mapping genes \
  --min-subsample-units 1000 --component-bands 5 --out <out_genes>   # genes
```

Both re-runs are idempotent: the run folder is reused, the rule texts are replayed from the run's
final `extract` call, and `signal.tsv` comes back byte-identical. Phase 1 persisted its scores but
not its split assignments, so the halves were **regenerated** from `vcclib.splits.stratified_halves`
under the Phase 1 seed path; that is recorded in both manifests, and all 145 half sizes match
Phase 1's `n_cells // 2`.
