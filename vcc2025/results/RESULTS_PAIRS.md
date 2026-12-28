# Pair-level signal: knocked-out gene x measured gene

What property of a **(knockout, measured gene) pair** predicts that the measured gene moves when
that particular gene is knocked out. Not what makes a *gene* variable, and not what makes a
*perturbation* strong - those are the unit-level study in `RESULTS.md` and `RESULTS_BIOLOGY.md`,
and this objective is built so that it scores both of them at exactly zero.

Run `r_pairs` on the 145-perturbation x 18,080-gene counts tensor (digest `95eb9351a69f`,
10,376,438,864 reads, two replicate halves). 5,694 hypotheses, 1,612 permuted, 290 s.

## The instrument

Each hypothesis marks, for every knockout, a set of measured genes. The model gives every marked
cell a shared multiplicative factor over the pooled gene profile, fits that factor on one
replicate half by maximum likelihood, and scores it on the other. The number reported is the
log-likelihood gain per read, in nats.

Two properties make it the right instrument for this question, and both are tested
(`tests/test_pair_objective.py`):

* **A property of the measured gene alone scores exactly zero.** The pooled profile already
  carries it. At `pseudocount=0` the fitted factors are exactly 1.0 and the gain is machine
  epsilon; the 0.5 the study uses leaves a residue of ~2e-11 against ~1e-3 for a planted
  interaction.
* **A property of the knockout alone scores exactly zero.** Within one perturbation every gene
  takes the same factor, which cancels in the normaliser.

So nothing in this table can be earned by a gene being variable or a knockout being strong. Only
the interaction moves the number.

### Two nulls, because a gain alone proves nothing

* **Pairing null** - keep every marked gene set exactly as it is and deal the sets out to
  *different* knockouts. This is the pair-level test: it destroys the interaction and keeps
  everything else. A hypothesis that survives is saying something about *which* knockout.
* **Gene null** - replace each unit's marked set with a random set of the same size. This asks
  whether the identity of the genes matters beyond how many there are.

`survives` in the table requires the gain to exceed the **maximum** of 50 draws, not the median,
so it is a strict test. The `gain_over_*_null` columns are ratios to the median and are reported
alongside because they show how far clear a hypothesis sits.

### What is excluded, and why it matters

Every relation here holds between a gene and itself: a gene is in its own complex, its own
pathway, its own 100 kb window. The knocked-out gene's own readout is therefore **dropped from
the scoring of every hypothesis but the reference** - placed in neither level and contributing no
reads.

Demoting it to level 0 instead is not good enough, and getting this wrong produced a false result
that is worth recording. In the first run the strongest discovered hypothesis was
`same_coexpression_module` at 3.37e-5, second only to the on-target effect. One module held
15,678 of 18,080 genes and 144 of the 145 knockouts, so for almost every unit the feature marked
nearly everything and left the knocked-out gene almost alone in level 0 - where the on-target
knockdown, the largest effect in the data, was read off the complement. Emptying the one odd unit
changed the gain not at all (3.3696e-5 against 3.3694e-5), while making every unit mark one
identical set gave 5.6e-11. With the target properly excluded the same hypothesis scores
**-1.6e-10**, which is zero, exactly as the theory says a near-gene-level property must. The
guard is `test_excluding_the_target_stops_the_on_target_effect_leaking_into_the_complement`.

## What carries pair-level signal

103 of 1,612 permuted hypotheses clear both nulls. Ranked by gain per read:

| hypothesis | origin | cells marked | gain/read | x pairing null |
|---|---|---:|---:|---:|
| `self` (on-target, the scale reference) | listed | 146 | 1.459e-04 | 33,603 |
| CHOLESTEROL METABOLISM, BLOCH AND KANDUTSCH-RUSSELL | listed | 114 | 1.789e-05 | 658 |
| CHOLESTEROL BIOSYNTHESIS PATHWAY IN HEPATOCYTES | listed | 102 | 1.651e-05 | 933 |
| ENTEROCYTE CHOLESTEROL METABOLISM | listed | 87 | 1.340e-05 | 491 |
| CHOLESTEROL BIOSYNTHESIS (Reactome) | listed | 72 | 1.089e-05 | 1,065 |
| MEVALONATE PATHWAY (WikiPathways) | listed | 10 | 9.206e-06 | 2,463 |
| HALLMARK_CHOLESTEROL_HOMEOSTASIS | listed | 112 | 8.784e-06 | 2,567 |
| LANOSTEROL BIOSYNTHESIS (Reactome) | listed | 24 | 6.621e-06 | 3,026 |
| **`block_down_025`** | **discovered** | 1,000 | **6.052e-06** | **198** |
| **`block_down_002`** | **discovered** | 1,000 | **5.535e-06** | **88** |
| **`block_down_033`** | **discovered** | 1,000 | **5.484e-06** | **188** |
| METABOLISM OF STEROIDS (Reactome) | listed | 888 | 5.464e-06 | 193 |

The on-target effect is an order of magnitude above everything else, as it should be. Below it the
table divides into two findings that have nothing to do with each other.

### 1. The cholesterol pathway, now as an interaction

The unit-level study already found cholesterol biosynthesis as a property of *genes*. This is the
stronger statement: **knocking out a mevalonate-pathway gene moves the other mevalonate-pathway
genes**. It is corroborated independently by GO, Reactome, WikiPathways, PANTHER, PathWhiz, SMPDB
and MSigDB, and the gain falls as the set broadens (1.79e-5 at 114 cells, 5.46e-6 at 888) - the
signature of a localised signal being diluted, not of a set that happens to be large.

### 2. A block nobody named

The block search imposes no vocabulary at all. It takes the log-ratio of observed to pooled share
on replicate half A, and alternates: take the knockouts that deviate most over the current gene
set, then the genes that deviate most over that knockout set. 1,349 distinct blocks from 240
seeds per shape. The 60 strongest were scored **on half B alone**, fitting their factors on the
half that produced them and reading the answer off the half that did not.

**27 of those 60 clear both nulls**, and the best of them outranks all but twelve of the 5,459
curated gene sets. They are not a rediscovery of cholesterol - of the 100 genes in
`block_down_025`, two are in the 436-gene cholesterol vocabulary, which is what chance gives.

The knockouts recurring across the strongest down-blocks are:

    MED1, MED24, PRDM14, SMARCA4, SOX2, SUPT4H1   (22 of 22 blocks)
    TGFBR2, KDM2B, KIF1B                          (18)
    IGF2R, MED13L, STAG2, SALL4, POLB             (14-17)

Read as biology this is coherent - core pluripotency factors (SOX2, PRDM14, SALL4), Mediator
(MED1, MED24, MED13L), SWI/SNF (SMARCA4), cohesin (STAG2), elongation (SUPT4H1), and Activin/Nodal
signalling (TGFBR2, with INHBA recurring among the down genes) - and the suggestive annotations
point the same way: `TRANSCRIPTIONAL REGULATION OF PLURIPOTENT STEM CELLS`, `TRANSCRIPTION
PREINITIATION COMPLEX ASSEMBLY`, `REGULATION OF DNA-TEMPLATED TRANSCRIPTION ELONGATION`.

**But that reading is not established.** A hypergeometric sweep of the 16-gene core set against
the curated library gives a best uncorrected p of 2.9e-3 over 351 testable sets - a **corrected p
of 1.0**. With 145 units the test has almost no power, so it neither confirms nor refutes the
interpretation. What *is* established is the thing the null tests: the block is a real pair-level
interaction, 198x its pairing null, held out on the replicate half it was not derived from. Its
membership is a hypothesis for the next experiment, not a result.

### 3. Position on the chromosome, decaying with distance

| window | cells marked | gain/read | x pairing null | survives |
|---|---:|---:|---:|---|
| within 100 kb | 458 | 5.536e-07 | 315.5 | both |
| within 1,000 kb | 3,918 | 8.903e-08 | 37.8 | both |
| within 10,000 kb | 26,843 | 1.697e-08 | 5.8 | neither |
| same chromosome | 152,255 | 4.654e-10 | 0.1 | neither |

A clean monotone decay over four orders of magnitude in window size, with the target itself
excluded throughout. Knocking out a gene moves its close neighbours and nothing further away.
This objective cannot say whether that is cis-regulatory biology or the reagent disturbing a
locus rather than silencing a transcript; it can only say that position matters, sharply, within
about 100 kb.

## What does not carry pair-level signal

These are negative results from hypotheses that were scored and permuted, not gaps:

| hypothesis | gain/read | x pairing null | x gene null | verdict |
|---|---:|---:|---:|---|
| `coexpressed_against_top200` (control cells) | 1.149e-06 | 10.2 | 884.0 | genes only |
| `trrust_target` (k is a known regulator of g) | 1.545e-07 | 34.2 | 275.2 | genes only |
| `paralog_ge_20` | 9.532e-09 | 6.2 | 12.7 | neither |
| `paralog_ge_80` | 3.772e-10 | 1.0 | 2.3 | neither |
| `trrust_regulator` (g regulates k) | 8.228e-09 | 3.4 | 10.2 | neither |
| `same_coexpression_module` | -1.629e-10 | -0.0 | -0.0 | neither |

Three of these are worth stating plainly.

**Baseline co-expression predicts which genes move, but not under which knockout.** It beats the
gene null by 884x and the pairing null by only 10x, failing the strict test. Genes that travel
with a knocked-out gene in control cells are unusual genes that respond to perturbation
generally - the pairing carries little. Only having both nulls makes that distinction visible;
with one null this would have been reported as a hit.

**Curated regulatory edges do not predict the response.** TRRUST's directed network, in the
direction that should matter most (the knockout is a recorded regulator of the measured gene),
clears the gene null but not the pairing null. The reverse direction does neither.

**Paralogy does nothing, at any identity threshold.** 0%, 20%, 50% and 80% are all flat. Whatever
buffering or compensation paralogues provide, it does not show in this readout.

Protein complexes are mixed: 2 of 153 clear both nulls (`DNMT1-associated protein complex`, 985x
its pairing null on 5 cells; `HCF-1 complex`, 14x on 17), and several more clear one. The marked
counts are small enough that these should be treated as leads.

## Reading the table

`pairs.tsv`, one row per hypothesis, ranked by gain. `origin` separates `listed` (annotation,
genome position) from `discovered` (blocks, co-expression). `held_out` is `both` for a hypothesis
that has seen neither replicate half and `a_to_b` for one derived from half A. `survives` is the
strict verdict against both null maxima; `note` records why a row was not permuted or not scored.

## Honest limits

* **Correlation, not causation, within a pair.** A positive gain says the knockout and the gene
  move together. It does not say the knockout caused the gene to move rather than both responding
  to something upstream.
* **25 of the 103 survivors mark fewer than 50 of the 2.6 million cells.** Their pairing null is
  near-degenerate, so their *ratios* inflate - `RESPONSE TO INTERLEUKIN-8` reaches 36,777x on six
  marked cells with a gain of 4.2e-08, four thousand times below the on-target effect. Rank by
  gain, not by ratio; the ratio columns are there to show separation, not size.
* **Gene sets were permuted only in the top 1,500 by gain** (every hypothesis in every other
  family was permuted whatever it scored, so the negative results above are fully supported).
  4,082 low-scoring gene sets carry no null and are marked as such in `note`.
* **The block interpretation is unconfirmed**, as set out above.
* **Blocks have a fixed shape.** The search is told how many knockouts and genes a block holds;
  it is never told which. A real module of a different size is found only approximately.
