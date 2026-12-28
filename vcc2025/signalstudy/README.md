# Feature signal analysis — VCC 2025 training split

One question: **which properties of a knocked-down gene predict the expression profile its
knockdown produces?**

One deliverable: `signal.tsv`, a ranked list of candidate features, each with its cross-replicate
gain in nats per read, its stability, and — for anything the run screened out — why. No model
scoring, no ceiling normalisation, no submission format; those belong to the recoverability
study in the sibling phase packages.

## What it is built on

The framework's discovery subsystem, imported and not modified:

| Imported from | Used for |
| --- | --- |
| `data.discovery.objectives.cross_rep_gain`, `group_gain` | every score in the study |
| `data.discovery_runs.run_discovery` | the adaptive run, screening, stability, the stop rule |
| `data.adapters.utils.discovery` | the module contract, `RedundancyFilter`, EC-01 .. EC-08 |
| `data.adapters.utils.learned.score_artifact` | a candidate's per-unit values |
| `data.contracts` | `LoadedDataset`, `Manifest`, `UnitRecord` |
| `data.discovery.patterns.scores` | the batched objective |
| `core.types.content_hash` | the frozen list's digest, the tensor's digest |
| `vcclib` (recoverability study) | seeds, tables, manifests, HDF5 streaming, the split halves |

Nothing under `src/` is touched. Where this study needed behaviour the framework does not offer —
batching the objective over hundreds of binary partitions, matching candidates by set overlap
instead of by key — it is added here, on top of the framework's own primitives.

## All three splits (`merge.py`)

The released test and validation files hold disjoint perturbations but **the same 38,176 control
cells**, barcode for barcode. `signalstudy.merge` concatenates the splits with the controls
counted once and reports what it dropped, so a duplicate that is not the control pool would show
rather than disappear.

    python -m signalstudy.merge --input train.h5ad --input test.h5ad \
        --input validation.h5ad --out merged.h5ad

That takes the dataset to 414,694 cells and the unit axis from 145 knockouts to 292. The whole
chain is `run_merged.sh`; `RESULTS_PAIRS_MERGED.md` reports it, including the three defects the
larger dataset exposed in this code.

## The pair level (`pairs/`)

The study above asks what makes a *unit* carry signal - a perturbation, or a gene. `pairs/` asks
the interaction question instead: what property of a **(knockout, measured gene) pair** predicts
that this gene moves when that gene is knocked out.

    python -m signalstudy.pairs.run --phase0 <phase0> --tensor <counts.npz> \
        --annotations <annotations> --gencode <gtf.gz> --source <sorted.h5ad> --out <dir>

It needs its own objective. The framework's `group_gain` takes labels per unit and fits one
distribution over bins per group of units, so a bin's group cannot depend on the unit - which is
precisely what a pair property is. `pairs/objective.py` fits a multiplicative factor per level
over the pooled gene profile instead, and is built so that a property of the measured gene alone
and a property of the knockout alone both score **exactly zero**: the questions the unit-level
study already answers cannot be re-earned here. Both zeros are tested.

Hypotheses are listed (CORUM complexes, TRRUST edges, Ensembl paralogues, GENCODE position, and
every one of 14,985 curated gene sets) and discovered (control-cell co-expression neighbourhoods
and modules, and blocks of knockouts and genes found by alternating thresholding on one replicate
half and scored on the other). Each is judged against two permutations - one that re-deals the
marked gene sets to different knockouts, one that swaps in random genes - and the knocked-out
gene's own readout is excluded from every hypothesis but the on-target reference.

See `RESULTS_PAIRS.md`.

## The mapping

| Framework concept | This study |
| --- | --- |
| unit | one perturbation (145 of them) |
| bin | one measured gene |
| reads over bins | the perturbation's pseudobulk UMI counts |
| replicate | the two Phase 1 split halves of that perturbation's cells |
| grouping | the candidate: a label per perturbation |
| baseline | pooled across all perturbations; controls are not units |
| score | `gain_per_read`, nats per UMI, cross-replicate |

Shared expression cancels, because the baseline is the pooled distribution: what a gain measures
is what the grouping explains *beyond the average perturbation*. And the model is fitted on one
half and scored on the other, so a grouping that only fits sampling noise earns nothing.

## The one thing the specification and the framework disagree about

The specification treats a candidate as a label vector. The framework does not: a `Candidate`
carries a *learned artifact* — `kmer_set`, `pwm`, `shapelet` or `gapped_pair` — and the
orchestrator derives the candidate's per-unit values from it with `score_artifact` against the
unit's sequence. Those values are what `screen` tests for constancy and what
`drop_redundant_candidates` correlates. Shipping an artifact that described something other than
the grouping scored would mean ranking on one quantity and de-duplicating on another, and the
single-run design rests on that de-duplication being real.

So the grouping is put **into** the sequence. `encoding.py` builds a short ACGT string per unit:

* a **unary level field** per pre-registered attribute — level `l` as `l` copies of `C` then
  padding — read back by `kmer_set(k=1, kmers=["C"], mode="count")` windowed to that slot. This
  carries an ordered, multi-level grouping, and freezes its cut points into the data at build
  time instead of refitting them on every subsample.
* a **barcode field** — each unit's own code — read back by
  `kmer_set(k=width, kmers=[...], mode="presence")`. This carries an arbitrary binary partition.

Two consequences, both real limitations rather than implementation details:

1. **Discovered candidates are binary.** A unit's string is fixed before the run starts, so a
   grouping whose levels are discovered during the run can only be carried by the barcode slot,
   and that slot carries membership. A discovered four-band grouping is emitted as its four band
   indicators.
2. **Discovered candidates are extensional.** The artifact lists the members found, not the rule
   that found them, so it does not generalise to a unit the run never saw. The rule is in the
   `how_built` column. This is exactly why stability across subsamples — which re-derives the
   rule and matches candidates by overlap — is the selection control, and the artifact is only
   the record.

A partition too large for a `kmer_set` to name (above 4096 members) cannot be written at all. At
145 units that never happens; the transposed mapping over ~18k genes reaches it, and such a
proposal is counted in `n_unnameable` rather than truncated.

## What is in the run, and what is not

**Pre-registered**, frozen in `attributes.py` with the digest in `provenance.json`: knockdown
efficacy, target basal expression, target basal dispersion, target detection rate, cells per
perturbation, median depth, dominant batch, effect magnitude. `effect_magnitude` is nearly the
outcome and will rank at or near the top; it is marked `scale_reference` in the table and that is
not a finding.

**Discovery families**

| Family | State | Why |
| --- | --- | --- |
| Subgroup discovery | runs | conjunctions of up to three conditions on the encoded attributes, beam search |
| Matrix factorisation | runs | non-negative factorisation of the deviation matrix, basis on one half, loadings on the other |
| Gene-set membership | **gated** | no pathway, complex or hallmark library is on this machine; `load_gmt` is written and tested, and is handed nothing |
| Embedding clusters | **gated** | no gene embedding is on this machine; `kmeans` is written and tested |
| Sequence patterns | **not run** | `KmerAssocModule` and `GappedPairModule` want promoter or CDS sequence in `sequence_field`. No genome sequence is here, and the field holds the attribute string instead, so running them would rediscover the attribute encoding rather than find motifs. Running them on that would be a result about this package's own encoding. |

The specification ranks gene-set membership first by value per unit of work, and it is the family
that is absent. That is the largest single gap in this run and it is a missing input, not a
missing implementation.

**Factorisation is the one family whose gain is not fully out of sample.** The objective scores
both ordered replicate pairs, so the direction that fits on the half the loadings were read from
sees a grouping derived from the data it is fitted on. The table marks the family
`not_out_of_sample` and stability is what the selection rests on there.

## The blocking guard, and the override

`run_discovery` refuses a run whose strength subsamples would hold fewer than
`MIN_SUBSAMPLE_UNITS = 1000` units; the subsystem was dimensioned for datasets of thousands. At
145 units the run does not start, so `min_subsample_units` is passed explicitly as **30**, and
every other setting is taken to the edge of its allowed range: `cap` 0.8 (116 units consumed, 29
never inside selection), `strength.subsample` 0.8, `strength.b` 50, `schedule` (0.2, 0.4, 0.6).

**Stability over 145 units is coarser than the mechanism was designed for.** It is still the right
selection control — it re-runs the generator on subsamples and asks whether the candidate comes
back — it is simply less sharp here than on a transcript-scale dataset. The override is recorded
in `run.json`, in `provenance.json` and in the manifest's notes.

## The second mapping

`--mapping genes` transposes: units are measured genes, bins are perturbations. It asks which
properties of a *readout* gene determine which perturbations move it. No second pass over the
matrix is needed — it is the same counts seen the other way round — and the unit count sits inside
the subsystem's design range, so stability selection works there without any override. Its
attributes are the gene's basal expression, dispersion, detection rate and pooled abundance;
nothing built from the gene's responses across perturbations, because that is the outcome.

## The blind spot

Neither mapping can express a property of a **(perturbation, gene) pair** — co-expression with
the target, shared complex membership, a known regulatory edge. A pair is not a unit of either
mapping. A large part of the biology plausibly sits there. The ranked table does not cover it and
should not be read as if it did.

## Running it

```
python -m signalstudy.run \
    --phase0  /data/vcc2025/out/phase0 \
    --phase1  /data/vcc2025/out/phase1 \
    --source  /data/vcc2025/out/phase0/sorted.h5ad --sorted-source \
    --out     /data/vcc2025/out/signal
```

The counts tensor is built on the first run and reused after that (`counts_tensor.npz`). The
transposed mapping reuses the same tensor:

```
python -m signalstudy.run --phase0 ... --phase1 ... --mapping genes \
    --tensor /data/vcc2025/out/signal/counts_tensor.npz --out /data/vcc2025/out/signal_genes
```

Tests: `python -m pytest` from this directory. Lint: `ruff check .`

## Outputs

| File | What |
| --- | --- |
| `signal.tsv` | the deliverable: one row per candidate, ranked, nothing omitted |
| `RESULTS.md` | the write-up of both runs, with what did not run and what cannot be asked |
| `provenance.json` | run id, frozen list and its digest, scheme record, overridden floor, layout, tensor digest, diagnostics, consumed units |
| `manifest.json` | root seed, git commit, package versions, input checksums, timings, notes |
| `counts_tensor.npz`, `counts_tensor_basal.npz` | the tensor and the control-cell gene statistics |
| `discovery_store/runs/<run_id>/` | written by `run_discovery`; `candidates.json`, `run.json`, `units.u64` |

Besides the columns the specification lists, each ranked row carries a **size-preserving
permutation null**: `null_median`, `null_p95`, `null_max`, `null_b` and the ratio
`gain_over_null`, from `--null-permutations` reshuffles (default 50) of which unit sits in which
group with the group sizes held fixed, seeded from the root seed. A gain of zero is the
model-level null, but it is not the null a reader needs: two replicate halves of one unit hold
nearly the same profile, so any partition earns a positive gain, and all 169 ranked candidates of
the perturbation run have one. The permutation asks instead whether *this* assignment beats an
arbitrary assignment of the same shape. It is per-candidate and comparable only with its own row's
gain, since a two-group split has a smaller null than a four-group split. In the perturbation run
78 of the 125 STRONG candidates sit inside their own null; see `RESULTS.md`.

`signal.tsv` is recomputed from each candidate's own artifact over exactly the units `units.u64`
says the run consumed, and the result is compared with the score the run recorded. A mismatch
raises `ParityError` and no table is written: either the artifact does not reproduce the grouping
it was scored on, or the tensor changed under the run, and both would make the table meaningless.

## Reproducing the two replicates

Phase 1 persisted its scores but not its split assignments, so the halves are **regenerated** from
`vcclib.splits.stratified_halves` under the same seed path,
`phase1/scheme=cells/rep=0/pert=<gene>`, from the same root seed. That is a reconstruction of
Phase 1's replicate 0, not a second split, and `tests/test_tensor.py::test_split_path_matches_phase1`
pins the path so the two studies cannot drift apart silently.

## External annotation

`--annotations <dir>` turns on the four attributes that describe the gene rather than how it was
measured. Each source is resolved by a glob in `annotations.SOURCES`; exactly one file must match,
so a run names the file it read instead of silently picking one of several, and a source that is
absent is simply not declared.

| attribute | source | what absence means |
|---|---|---|
| `transcription_factor` | `tf/*.csv`, the human TF census | not a transcription factor |
| `protein_complex` | `corum/*_clean.tsv` | a subunit of no annotated complex |
| `paralog_presence` | `biomart/*paralog*.tsv` | no paralogue, encoded as 0 % identity |
| `regulatory_out_degree` | `trrust/*.tsv` | regulates nothing on record |

Reading absence as a value rather than a gap is defensible for these four because each source aims
to be exhaustive over the genome. It is not defensible for an essentiality score or an embedding,
which is why those stay in `attributes.GATED`.

**Symbols are canonicalised first.** `biomart/*gene_id_symbol*.tsv` and `biomart/*synonym*.tsv`
build an alias table - 97,087 aliases for the data in hand - and both the unit keys and every
annotation symbol are mapped through it before any lookup. This is not housekeeping: an unmatched
symbol does not read as "unknown" downstream, it reads as "not a transcription factor, in no
complex, no paralogue", which is a false negative that quietly weakens the attribute. One of the
145 targets (`TAZ`, now `TAFAZZIN`) and 511 of the 18,080 measured genes carry a retired symbol;
recovering them moved complex membership from 84 to 85 units, paralogues from 115 to 116 and
regulators from 24 to 25.

Adding these four changed `attributes.DIGEST` from `72c83040c6f811b0d929eafdb3a817ce` to
`24c8dd6b121baab469d0557efc3eefe6`. That is a new freeze and the runs that use it record it;
the earlier digest still pins the eight expression-derived attributes of the first two runs.

## The gene-set family at library scale

The GO-and-pathways library holds 31,318 sets, the largest naming 19,026 genes. Three things had
to change before it could be used:

1. **Size bounds.** A set naming most of the genome partitions nothing and a set of three cannot
   reach a support of ten, so only sets of 5 to 2,000 genes are considered: 16,872 of the 31,318.
2. **The walk runs over the sets, not the units.** Testing every unit symbol against every set is
   500 million membership tests per call at 16,038 gene units; indexing the units once and walking
   each set's genes is 1.9 million lookups.
3. **Identical groupings are collapsed.** 1,887 sets share their membership with another set
   outright and are folded away at load. Two further sets can differ in the genome and still name
   the same units, which happens often over 145 perturbations; those collapse at proposal time and
   the rule text says how many others coincided.

The third is not an optimisation. A candidate's key is a content hash of its member set, so two
proposals that induce one grouping are one candidate, and emitting both violates EC-01 and fails
the run with `DISCOVERY_MODULE_CONTRACT_VIOLATION`. `_score` therefore deduplicates by key across
*all* families - a gene set and a conjunction can name the same units - keeping the first in
proposal order, which is deterministic because the generators run in a fixed order. The count is
reported as `n_duplicate_groupings`.

What the support rule leaves is far smaller than the library: **304 of the sets are viable over
the 145 perturbations (244 distinct partitions)** and 11,980 over the 18,080 genes. No cap on the
number of sets is needed; the minimum-support rule is the filter.

## Two consequences of extensional keys, measured

A discovered candidate's key is a content hash of its member set, so the *same rule* applied to a
different prefix produces a *different key*. Two things follow, and both show up in the output:

1. **`first_step` and `strength_by_step` carry no information for a discovered candidate.** In
   the perturbation run every one of them reports the last step and `strength_by_step = NA|…|x`,
   while four of the five surviving pre-registered candidates report `first_step = 1` and
   `1|1|1`, because those do recur by exact key. Only the final step's strength means anything
   for a discovered candidate, and that is the one `status` is derived from.
2. **The run cannot stop `SATURATED` while a discovered family is active.** `stop_after` requires
   `set(current) <= set(previous)` by key, which extensional keys can never satisfy, so the run
   always consumes to `cap`. The production run reports `stop = CAP` for this reason and not
   because the candidates were still changing.

Neither weakens the selection: `merge` matches by member-set overlap *within* a step's strength
subsamples, which is where the stability measurement actually happens. Its strengths come back
graded rather than all-or-nothing, which is what shows the matching is working: in the
perturbation run the factorisation family spans 0.00 to 1.00 and only one of its 22 candidates
clears the 0.8 threshold, while the subgroup family puts 119 of 142 over it.

`merge` matches each subsample's candidates against the **reference set only**, never against
each other. `measure_strength` asks one question of the merge — for each reference candidate, in
how many subsamples does it reappear — and reads only `members[0]`, so a group holding no
reference candidate cannot affect a strength. Comparing the subsamples with one another is work
whose result is discarded, and it is quadratic in the units: at 16,038 gene units it was the
entire cost of a step. Removing it, caching each candidate's member set as unit keys and
precomputing the barcodes took a strength measurement from 451 s to 96 s.

## Known weaknesses

1. **The gene-set family is empty.** The highest-value family by the specification's own ranking
   contributed nothing, for want of a library file.
2. **Stability is coarse at 145 units**, as above.
3. **Discovered candidates do not generalise** beyond the units of the run; they are extensional.
4. **Factorisation is not fully out of sample.**
5. **`dominant_batch` is a weak summary.** Each perturbation's cells are spread over many
   batches; the modal batch may collapse to a single level under the support rule, in which case
   the attribute is dropped with a note rather than scored.
6. **The pair level is not covered at all.**
7. **Essentiality-style annotation, if ever supplied, comes from cancer lines** while this data is
   H1 embryonic stem cells. `attributes.GATED` records that against each gated entry, and the
   mismatch must be carried into any write-up that uses them.
