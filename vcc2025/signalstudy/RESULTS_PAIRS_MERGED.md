# Pair-level signal on the merged dataset: 292 knockouts

The same analysis as `RESULTS_PAIRS.md`, on all three released splits instead of the training
split alone. The unit axis doubles from 145 knockouts to 292, which turns the first run into a
hypothesis and this one into its test.

| | training only | all three splits |
|---|---:|---:|
| cells | 221,273 | **414,694** |
| perturbations in the file | 151 | **301** |
| eligible units | 145 | **292** |
| reads in the tensor | 10,376,438,864 | **21,390,914,398** |
| hypotheses posed | 5,678 | **7,394** |
| clearing both nulls | 108 | **215** |

## How the splits were merged

The three files hold disjoint perturbations - the only `target_gene` they share is
`non-targeting` - but **the same control pool**: all 38,176 control cells carry identical
barcodes in every file, verified cell by cell. Concatenating naively would count them three
times, bending the pooled gene profile that every gain is measured against and tripling the
controls' weight in the basal statistics and the co-expression matrix. `signalstudy.merge`
de-duplicates by barcode and reports what it drops: **the only duplicates were the control pool**,
38,176 from test and 38,176 from validation, nothing else.

All 48 batches are shared across the splits and the 18,080-gene axis is identical in order, so
these are partitions of one experiment by perturbation, not separate experiments.

Phase 1 was not re-run. It cost 19.8 hours on the training split and the tensor does not need it:
it persisted its scores but not its split assignments, so `signalstudy.tensor` regenerates the
replicate halves from the same seed path. The root seed is held at Phase 1's own `20251218`, and
the check that this was sound is that **all 145 original units appear in the merged tensor with
byte-identical per-unit read totals** (maximum difference 0).

## Three defects found and fixed, two of which were in the published run

The doubled dataset exposed bugs that 145 units had hidden. All three are now pinned by tests.

**1. A symbol alias merged two measured genes.** Ensembl lists `TAZ` only as a synonym of
`WWTR1`, because tafazzin's current symbol is `TAFAZZIN`. This dataset measures `TAZ` and `WWTR1`
as separate genes, and the knockout called `TAZ` is tafazzin - so canonicalisation silently
turned a mitochondrial cardiolipin remodeller into a Hippo-pathway coactivator, and every
annotation lookup for that unit asked about the wrong gene. `SymbolMap.pinned` now refuses any
alias that would merge two genes the dataset holds apart, while still applying harmless renames
such as `MFSD10` to `SLC75A1`. The visible signature of the fix: the run now excludes **292 cells
across 292 units**, exactly one each, where before it excluded 146 for 145 units because `TAZ`
matched two columns.

**2. The co-expression matrix was not a correlation.** `correlation()` takes the gene column
positions of the knocked-out genes, because that is what the cross-product's rows are. `build`
passed `range(len(columns))` instead, so every covariance was divided by an unrelated gene's
standard deviation. **64 % of the published matrix's values lay outside [-1, 1], with a maximum of
11,940.** Corrected, the matrix runs from -0.46 to exactly 1.00, with 1.00 on the diagonal where
each target correlates with itself, and `test_streamed_correlation_matches_numpy_and_stays_a_
correlation` checks it against `np.corrcoef`.

This changes a reported negative result. With the broken matrix, no co-expression feature cleared
both nulls and `RESULTS_PAIRS.md` concluded that baseline co-expression "predicts which genes
move, but not under which knockout". On the corrected matrix **three co-expression features clear
both nulls** at 292 units. That conclusion was drawn from a quantity that was not co-expression
and does not stand.

**3. Co-expression densified a block and broke the memory cap.** 4,096 cells by 18,080 genes is
592 MiB, against the framework's 3,000 MiB resident cap. The pass is now fully sparse - the
targets' columns are picked by a sparse selection product - and peaks at 1.27 GiB.

## What replicated

Judged on the 82 non-block hypotheses that cleared both nulls at 145 units and could be posed
again at 292: **52 replicated, a rate of 63.4 %**. The 30 that did not are small or marginal sets
(`BIOCARTA_PS1_PATHWAY`, `CELL BODY`, `CELLULAR RESPONSE TO RADIATION`, `HCF-1 complex`).

**Cholesterol replicated completely: 18 of 18.** Every cholesterol, sterol and mevalonate
hypothesis that cleared both nulls at 145 units still clears them at 292, and they are now the
highest-gaining hypotheses in the table after the on-target reference:

| hypothesis | cells marked | gain/read | x pairing null |
|---|---:|---:|---:|
| `self` (on-target reference) | 292 | 1.345e-04 | 35,224 |
| SECONDARY ALCOHOL BIOSYNTHETIC PROCESS | 224 | 1.261e-05 | 370 |
| STEROL BIOSYNTHETIC PROCESS | 240 | 1.255e-05 | 537 |
| CHOLESTEROL METABOLISM, BLOCH AND KANDUTSCH-RUSSELL | 228 | 1.247e-05 | 343 |
| **`block_up_052`** (discovered) | 1,000 | **1.165e-05** | **599** |
| CHOLESTEROL BIOSYNTHESIS PATHWAY IN HEPATOCYTES | 204 | 1.154e-05 | 224 |
| **`block_up_047`** (discovered) | 1,000 | **1.136e-05** | **951** |
| ZYMOSTEROL METABOLIC PROCESS | 70 | 7.703e-06 | 569 |

**All 60 scored blocks now clear both nulls**, against 26 of 60 before.

## The discovered blocks, and a correction to how I compared them

Blocks are named by rank (`block_down_025`), so a name is not a stable identity across runs. My
first comparison counted the 145-run's down-blocks as failures to replicate because no hypothesis
of that *name* exists at 292 units. Judged by membership instead, they replicate well: the
145-run's `block_down_025` shares **73 of its 100 genes** with a 292-run down-block, and
`block_down_002` and `block_down_033` share 73 and 71. The earlier discovery held up; it is
simply outranked now.

What is new is that at 292 units the strongest blocks are **up**-blocks, which did not reach the
top 60 at all before. Their knockouts are strikingly consistent:

    DOT1L, KDM1A, SMARCA4, SMARCB1, SMARCE1, PRDM14, SALL4, SOX2, RNF40, WAC, MAX, ETV4, KIF20A

Three SWI/SNF subunits, two histone-modifying repressors, and the core pluripotency factors. The
genes going up are enriched for `NERVOUS SYSTEM DEVELOPMENT` at **p = 1.6e-26** (51 of 1,689, in
an 18,074-gene universe) and for `DNA-BINDING TRANSCRIPTION FACTOR ACTIVITY` at p = 8.6e-21.
Bonferroni over the whole library leaves both far inside significance.

Read as biology: removing chromatin repressors and pluripotency maintenance factors de-represses
neural and developmental transcription factors. Unlike the 145-unit run's block interpretation -
which I withdrew, because the curated test gave a corrected p of 1.0 - **this one is
statistically supported on the gene side.** It is also consistent with the down-blocks, which
hold germline and stem-specific genes: the same knockouts silence the stem programme and
de-repress the lineage programme, and the doubled unit axis makes the second direction visible.

The knockout side still has no curated support, and with 292 units the hypergeometric test over
the unit axis remains underpowered. The blocks' validity rests on the held-out null, as before.

## Honest limits

* **The gene-set count remains inflated by redundancy.** 7,394 hypotheses are not independent
  tests; two thirds of the library is Gene Ontology, which is nested, and the cholesterol finding
  still appears a dozen times under different names. No redundancy filter was applied here and no
  multiple-testing correction is made across the 1,675 permuted hypotheses.
* **The up/down asymmetry is unexplained.** Why the up-blocks only surface at 292 units is not
  something this analysis tested.
* **Replication is measured against a corrected baseline.** The 145-unit numbers quoted here come
  from a re-run with all three fixes applied, not from the figures in `RESULTS_PAIRS.md`; that
  file's co-expression conclusion is withdrawn above and its block counts were computed before
  the symbol fix.
* The limits listed in `RESULTS_PAIRS.md` - correlation rather than causation within a pair, the
  inflated ratios of hypotheses marking very few cells, gene sets permuted only in the top 1,500,
  and the fixed block shape - all still apply.
