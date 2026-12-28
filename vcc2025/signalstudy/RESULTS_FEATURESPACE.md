# Pair-level feature space — results

Run `featurespace`, 24 December 2026. 292 knockouts × 18,080 measured genes = 5,279,360 cells,
21,390,914,398 reads, counts tensor `fc418c0b5727d22efa0b672e9862491b` — the same tensor, the same
Phase 1 split halves and the same two-null design as the earlier pair study. Feature table
`0f7ca13c72977aa4`, frozen generator `77a5cfd5407979f8`, source `8b1f90e1f2c3efa7`.

## The headline

**20,498 relations scored. Three survive Benjamini-Hochberg at q = 0.05. All three were written by
hand; not one of the 19,952 generated conjunctions survives.**

| relation | gain/read | × pairing null | knockouts separated | p | q |
|---|---:|---:|---:|---:|---:|
| `self` — on-target knockdown | 1.345e-04 | 55,341 | 292 | 1.0e-06 | **0.0205** |
| both in CHOLESTEROL METABOLIC PROCESS (GO:0008203) | 6.681e-06 | 307 | **10** | 2.0e-06 | **0.0205** |
| both in CHOLESTEROL BIOSYNTHESIS (Reactome 191273) | 9.135e-06 | 449 | **6** | 6.0e-06 | **0.0410** |

Two of the three are flagged underpowered: they rest on 10 and 6 knockouts. The brief asked for that
flag precisely so this could not be read as a 292-knockout result, and it is not one.

Against that, **885 of 20,498 relations (4.32 %) entered stage two where a pure null would send about
0.25 %** — a seventeen-fold enrichment. There is real aggregate signal in the generated set. It just
does not concentrate in any single generated relation strongly enough to survive correction over
twenty thousand hypotheses.

## The reference relations reproduce

The brief's go/no-go condition. `self` reproduces **exactly**: 1.3452e-04 against 1.345202391e-04 in
the earlier merged run. `within_100kb`, recomputed independently from the GENCODE canonical TSS
rather than from the earlier run's positions, gives 5.639e-07 against 5.595e-07 — agreement to 0.8 %,
on 996 marked cells against 1,006. The run is not broken.

Cholesterol replicates, and splits sharply by what the gene set is *about*:

| sterol gene sets | gain/read | × pairing null |
|---|---|---|
| biosynthesis / metabolic process / isoprenoid synthesis (16 sets) | 1.25e-05 … 2.2e-07 | 119 – 685 |
| transport, efflux, binding, transfer activity, homeostasis (8 sets) | 6.6e-08 … −1.7e-10 | never screened |

The knockouts in this library sit in the synthesis pathway, not in sterol trafficking, and the
objective separates the two by four to six orders of magnitude. That is the sharpest piece of
biology in the run and it did not need the generator to find it.

## What the generator bought, and what it did not

| family | scored | entered stage two | rate |
|---|---:|---:|---:|
| reference (hand-written) | 27 | 20 | **74.1 %** |
| directional (TRRUST, CORUM) | 3 | 1 | 33.3 % |
| bounded_difference | 177 | 10 | 5.7 % |
| both_high | 174 | 9 | 5.2 % |
| both_low | 162 | 4 | 2.5 % |
| conjunction | 19,952 | 841 | 4.2 % |
| shared_category | 2 | 0 | 0 % |
| shared_element | 1 | 0 | 0 % |

A hand-written relation is about **eighteen times** more likely to carry signal than a generated one.
And conjunction depth makes things worse, not better: depth 1 enters stage two at 8.1 %, depth 2 at
4.6 %, depth 3 at 3.9 %. The best generated relation of all twenty thousand reaches q = 0.979.

The generated survivors of the screen are, almost entirely, promoter 3-mer composition relations —
`|kmer3_AGA(k) − kmer3_AGA(g)|` in a bin, conjoined with a tail of another 3-mer. They are
interpretable as promoter-class similarity, and none of them survives correction.

## The negatives, stated plainly

* **Protein complexes.** "A complex holding k also holds g": 3.19e-09, never screened. 3,785 cells,
  167 knockouts separated — the power is there and the signal is not.
* **Regulation, both directions.** g is a recorded target of k: 7.74e-08, 18× null, p = 0.024, q = 1.
  g is a recorded regulator of k: 5.78e-10, never screened.
* **Genomic proximity fails correction despite a strong ratio.** `within_100kb` sits at 813× its
  pairing null and still reaches only p = 2.0e-03, q = 1.00. A ratio of 813 and a q of 1.00 are not
  in conflict: 229 knockouts and 996 cells cannot produce a p-value small enough to clear a
  twenty-thousand-hypothesis correction. This is the clearest demonstration in the run that **ratio
  against a null and significance after correction are different questions.**
* **The response-derived columns do not survive.** `|median_depth(k) − median_depth(g)|` reaches
  q = 0.205 and `|knockdown_efficacy(k) − knockdown_efficacy(g)|` q = 1.00. They are enriched in
  stage two — 32 of 885 relations there touch one, against 159 of 20,498 scored, a 4.6-fold
  enrichment — so the concern was well founded, but correction disposes of them.

## Resolution, not evidence, was the binding constraint

This is the part the brief did not anticipate, and it governs every number above.

A permutation test cannot return a p-value below 1/(B+1). Benjamini-Hochberg rejects up to the
largest rank k with p(k) ≤ k·q/m. So over m = 20,498 relations at q = 0.05, a block of relations tied
at the 1,000-draw floor passes only once that block exceeds **m / (1001 × 0.05) = 410**. At 1,000
draws exactly **14** relations reached the floor, so the first run certified **nothing** — not
because the evidence was weak, but because a thousand draws cannot express how small the p-value is.

The run therefore re-draws, in rounds, only what is still at the floor:

| round | draws | still at the floor afterwards |
|---|---:|---:|
| confirmation | 1,000 | 14 |
| round 1 | 100,000 | 3 |
| round 2 | 1,000,000 | 3 → certified at q = 0.0205, 0.0205, 0.0410 |

Eleven of the fourteen were resolved *away* from the floor by round 1 — their p-values are genuinely
near 1e-4, not below it. The three that remained are the three that survive.

The cost is worth recording: at about 4 ms per permutation, a million draws is **two to three hours
of one core per relation**. Round 2 took 10,839 s for three relations. Certifying a single relation
against twenty thousand competitors is a three-hour job, which is the real reason the two-stage
design in the brief exists and the real reason it needed a third stage.

## Cost and provenance

| stage | time |
|---|---|
| feature table (warm promoter cache) | 110 s |
| relation generation (20,498 relations) | 254 s |
| screen, 50 draws × 20,498 | 1,073 s on 8 workers |
| confirmation, 1,000 draws × 885 | 873 s |
| round 1, 100,000 draws × 14 | 1,575 s |
| round 2, 1,000,000 draws × 3 | 10,839 s |

Generation, the screen and the confirmation reproduced **identically across four separate runs** —
same generator digest, same 20,498 relations, same 885 into stage two, same 14 at the floor. The
nulls are seeded from each rule's own digest, so nothing depends on which worker ran what.

## What was excluded, and why

325 relations never reached scoring: **259 above the support ceiling** of 20 % of cells, **47 below
the floor** of 0.05 %, and **19 exact duplicate markings** dropped before scoring rather than after.
Every one is written into `relations.tsv` with its reason.

## Gaps, declared

* **Motif relations are not scored.** "k is a TF and g's promoter carries a motif matching k's
  binding family" needs a position-weight-matrix library mapped to binding families; none is on
  disk. The TRRUST edges are the recorded-target form of the same claim and were scored (and fail).
* **One knockout has no gene model.** `TAZ`. GENCODE v50 calls tafazzin `TAFAZZIN`, and this
  dataset measures `TAZ` and `WWTR1` as separate genes, so the symbol map is pinned against merging
  them. The consequence is a missing annotation rather than a wrong one, which is the right trade:
  before the pinning, every annotation lookup for that knockout returned the Hippo coactivator's.
* **81 of 18,080 genes have no GENCODE v50 match**, almost all clone-based identifiers
  (`AC004593.3` and similar) whose names moved between the dataset's annotation and v50.
* **Protein and RNA-structure columns were not built.** They are step 4 of the brief's order and
  need UniProt/InterPro and ViennaRNA, neither on disk. Given that none of the 96 columns that were
  built produced a generated survivor, the expected return on another 20 is low — but it is a gap,
  not a finding.

## The same table at the unit level

The brief asked for the feature table to be scored by the existing subgroup conjunction search as
well, and predicted it would stay underpowered. It does, and the margin is worth a number.

96 of the table's columns became unit-level attributes (108 declared in all, with the 8
pre-registered and the 4 annotated). The run took 10,924 s and stopped on its candidate cap with
**119 of 183 candidates marked STRONG** — a figure that means nothing on its own, because STRONG is
a *stability* verdict (the gain survives subsampling) and not a significance one.

The significance picture:

| | best ratio against its null |
|---|---:|
| 87 candidates built **only** from feature-table columns | **1.73 ×** |
| anything reaching 20 × or more | anchored on `effect_magnitude`, and all WEAK |

`feature:corum_complex_count` at 1.73×, `feature:trrust_in_degree` at 1.65×, `feature:promoter_cpg_oe`
at 1.54×, `feature:basal_mean` at 1.40×, and a long tail of promoter 3-mers between 1.2 and 1.6.
Every candidate with a large ratio reaches it by conjoining with `effect_magnitude`, which the frozen
attribute list itself marks `scale_reference=True` because, in its own words, "it is very nearly the
outcome: the response is the perturbation's profile and this is the size of that profile's departure
from the pooled one". Those are circular by construction and the run labels them so.

So the comparison the pair level exists to make:

> The same feature table, the same genes, the same data. **At the unit level the best column reaches
> 1.73 × its null across 292 units. At the pair level the same table reaches 449 × across 5,279,360
> cells.** Four orders of magnitude more observations is the whole difference, and it is why a pair
> objective was worth building.

## Separately: the framework's own sequence modules

`KmerAssocModule` and `GappedPairModule`, specified and unused since the first brief, now have a
`sequence_field`: the 1,500-base promoter window the feature table extracts. Both are in
`PENDING_MODULES`, so `testing=True`, and **their output is exploratory**.

* `kmer_assoc`: 200 candidates, mostly 6-mers, support 30–260 of 290 units, scores 6.2e-05 … 1.4e-04.
* `gapped_pair`: 6 candidates, all GC-rich hexamer pairs (`GCGGGG` then `GCGGGG`, gaps 0–30) — that
  is CpG-island promoter content, almost certainly a proxy for gene class.

Two caveats that matter more than the numbers. **No null was computed**: 9,592 of 10,880 patterns
tested scored a positive gain, which is what an uncalibrated gain looks like, so the ranking is
informative only against itself. And **a k-mer in the knocked-out gene's own promoter is a property
of that gene alone**, which the pair objective scores at exactly zero. These are unit-level
candidates; no row of `relations.tsv` comes from here.

`gapped_pair` returned nothing at its default k = 3, for a precise reason worth recording: it seeds
only on patterns present in *some but not all* units, and every one of the 64 3-mers occurs in every
1,500-base promoter, so its seed filter was empty. At k = 6 presence varies and it runs.
