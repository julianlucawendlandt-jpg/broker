# Pair-level feature space

The earlier pair study asked a short list of curated questions: is the measured gene in the same
complex as the knocked-out one, the same pathway, the same 100 kb window. That samples only what a
database happens to record as a relation, which is the same bias the published models inherit.
This package replaces the list with a generator.

Unchanged from the earlier study, deliberately: **the pair objective, the counts tensor, the
Phase 1 split halves, and the two-null design**. What is new is where the hypotheses come from, and
the statistics a large candidate set requires.

## The constraint that shapes everything

The pair objective scores any property of one gene alone at **exactly zero**. At `pseudocount=0`
the level factors sit at 1.0 and the gain is machine epsilon; at the 0.5 the study uses the residue
is about 2e-11 nats per read against about 1e-3 for a planted interaction.

So a feature vector is not a hypothesis. "Genes with high GC" is a property of the measured gene;
marking it earns nothing, and that is the objective working rather than failing. Every rule here is
a function of **both** rows - a shared value, a bounded difference, a match, a shared element.
`tests/test_featurespace_relations.py` pins this down: a rule that resolves to the same gene set for
every knockout scores five orders of magnitude below a planted interaction on the same data.

## What is here

| module | what it does |
|---|---|
| `gtf.py` | gene models from a GENCODE GTF: position, structure, neighbourhood |
| `promoter.py` | the window around each canonical TSS, and what it is made of |
| `table.py` | the per-gene feature table, every column naming its source |
| `relations.py` | the generator: five families, conjunctions, support bounds, the frozen digest |
| `reference.py` | the relations that must reproduce, and the directional ones |
| `statistics.py` | two-stage nulls, exact permutation p-values, Benjamini-Hochberg |
| `work.py` | a fork-based parallel map, for work whose shared state is large and read-only |
| `unitlevel.py` | the same table as unit-level attributes, for the existing subgroup search |
| `sequence.py` | the framework's own k-mer modules, pointed at the promoters |

## Running it

```sh
python -m signalstudy.featurespace.run \
  --phase0      out/phase0_merged \
  --tensor      out/signal_merged/counts_tensor.npz \
  --basal       out/signal_merged/counts_tensor_basal.npz \
  --annotations annotations \
  --gencode     annotations/gencode.v50.annotation.gtf.gz \
  --genome      annotations/GRCh38.primary_assembly.genome.fa.gz \
  --promoters   out/featurespace/promoters.npz \
  --out         out/featurespace
```

`--table-only` stops after `features.tsv`, which is the right first step: the table takes under two
minutes with a warm promoter cache and unblocks everything else. `--promoters` caches the extracted
windows, so the 3 GB genome is streamed once rather than once per run.

Three outputs:

* **`features.tsv`** - one row per measured gene, 106 columns, with a `.json` sidecar naming every
  column's source, its coverage, and whether it is response-derived.
* **`relations.tsv`** - every relation generated, scored or excluded, with the reason either way:
  the support floor, the support ceiling, a duplicate marking, or redundancy.
* **`run.json`** - root seed, git commit, the frozen generator digest, the feature-table digest,
  draw counts, and the counts-tensor checksum.

The unit-level re-run over the same table is a flag on the existing runner, off by default:

```sh
python -m signalstudy.run ... --extra-features out/featurespace/features.tsv
```

## No feature may be computed from perturbed cells

Expression comes from the control cells only, through Phase 0's basal statistics. Anything derived
from the response - cross-perturbation variance, effect magnitude, how many genes were called
differentially expressed - is the outcome, and a relation built on it is circular.

There is one declared exception. The brief asks for three knockout-only columns - knockdown
efficacy, cells per perturbation, median depth - which describe how a perturbation was measured
rather than the gene. They are listed in `table.RESPONSE_DERIVED`, and **every relation that touches
one is flagged in `relations.tsv`**, so a survivor resting on them can never be mistaken for
biology.

## Two stages, and why only the second is reportable

Fifty draws cannot resolve a p-value past about 1 in 51. That is fine for 1,675 hypotheses and
useless for twenty thousand, so every relation is screened at 50 draws and only what clears the
screen is confirmed at 1,000. The screen is: the gain exceeds the 95th percentile of **both** nulls.
A relation must beat both, so its reportable p-value is the larger of the two.

Benjamini-Hochberg runs over every relation that was **scored** - the set of hypotheses actually
tested - with anything unconfirmed entering at p = 1, so the denominator never quietly shrinks to
the survivors. Relations dropped at generation were never tested and are written with their reason
rather than counted.

There is an interaction between the two that the brief does not anticipate, and the run reports it
rather than hiding it. With B = 1,000 draws the smallest p-value a permutation test can return is
1/(B+1) = 1/1001. BH rejects up to the largest rank k with p(k) <= k*q/m, so a block of n relations
all sitting at that floor passes only when

    1/1001 <= n * 0.05 / m,   that is   n >= m / (1001 * 0.05) = m / 50.05

For m = 20,498 relations that is **n >= 410**. A single relation cannot be certified at this
resolution however large its ratio against the null - not because it is weak, but because 1,000
draws cannot produce a small enough number. Either several hundred relations clear the floor
together, or none is certified. `run.json` records `p_value_floor` and `smallest_p_value` so this
is checkable from the output, and the result section states which of the two happened.

## What is absent, and why

* **Motif relations.** "k is a transcription factor and g's promoter carries a motif matching k's
  binding family" needs a position-weight-matrix library (JASPAR 2024, HOCOMOCO v12) mapped to
  binding families. None is on disk. The TRRUST edges are the recorded-target form of the same
  claim and are scored; the motif form is reported as a declared gap, not skipped silently.
* **Raw coordinates are never differenced.** A difference of `tss` between two chromosomes is not a
  distance, and reporting it as one would manufacture a relation out of an arithmetic accident.
  Genomic proximity enters through the reference relations, which are restricted to one chromosome.
* **5-mers are a set, not 1,024 columns.** The brief asks for 5-mer counts; 1,024 numeric columns of
  mostly zeros answer no question this objective can score, while "k and g share this 5-mer" is
  exactly the shape it wants. The counts are thresholded into a set and the threshold is recorded.

## The reference relations

`self`, `within_100kb`, `within_1mb` and the sterol gene sets are scored on every run and are never
dropped to save time. On-target at 1.345e-4 nats per read is the scale; proximity is a known-good
positive control. If either fails to reproduce, the run is broken rather than interesting.
