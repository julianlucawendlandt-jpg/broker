# Feature signal analysis — the biology-aware runs

Two further runs of the same pipeline, with external gene annotation and a gene-set library
supplied. Same counts tensors, same Phase 1 split halves as `INDEPENDENT` replicates, same
`objectives.cross_rep_gain` untouched, same permutation null. The only change is the candidate
space: four attributes that describe the gene itself, and 14,985 gene sets.

| | perturbation mapping | transposed gene mapping |
|---|---|---|
| run id | `r_7c9f8cd76af9` | `r_4deb2f177649` |
| units × bins | 145 × 18,080 | 16,038 × 145 |
| rows / ranked / STRONG | 200 / 172 / 106 | 200 / 189 / 111 |
| STRONG **and** above its own null's max | **86 of 172** | **104 of 189** |
| `min_subsample_units` | 30 (floor is 1000) | 1000, not overridden |
| wall time | 890 s | 4,954 s |
| parity, recomputed vs recorded gain | max abs error **0.0** | max abs error **0.0** |

Frozen list `attributes.DIGEST = 24c8dd6b121baab469d0557efc3eefe6` — a new freeze, because four
attributes joined the pre-registered set. The earlier `72c83040…` still pins the eight
expression-derived attributes of the first two runs.

Annotation coverage, after canonicalising every symbol through Ensembl 116 (97,087 aliases):
transcription factors 21 of 145 targets, complex subunits 85, paralogues 116, recorded regulators
25. Canonicalisation is not cosmetic — an unmatched symbol reads downstream as "not a
transcription factor, in no complex, no paralogue", a false negative. It recovered `TAZ` →
`TAFAZZIN` and moved three of the four coverage counts up by one.

## Result 1 — the crude annotations carry nothing on the perturbation side

All four annotated attributes score a strength of 1.00 and all four sit **inside their own
permutation null**:

| rank | attribute | gain/read | gain ÷ null median | verdict |
|---|---|---|---|---|
| 39 | `paralog_presence` | 9.549e-5 | 1.1 | inside its null |
| 42 | `protein_complex` | 9.238e-5 | 1.2 | inside its null |
| 48 | `transcription_factor` | 3.221e-5 | 1.4 | inside its null |
| — | `regulatory_out_degree` | — | — | screened `REDUNDANT` |

This does not change the earlier conclusion, it sharpens it. Of the pre-registered attributes only
`effect_magnitude` (the scale reference, 4.3), `median_depth` (2.6) and `cells_per_perturbation`
(1.6) clear their nulls. Knowing that a knocked-down gene is a transcription factor, or is in a
complex, or has a close paralogue tells you next to nothing about the shape of the response it
produces — at least not as a single flat label over 145 perturbations.

## Result 2 — specific gene sets do carry signal, and the comparison is shape-fair

Nine gene sets are both STRONG and above their own null's maximum, with ratios 3.1 to 6.6:
`CHROMATIN` (5.0), `CHROMATIN ORGANIZATION` (4.8), `TRANSCRIPTION COREGULATOR ACTIVITY` (6.6),
`POSITIVE REGULATION OF RNA BIOSYNTHETIC PROCESS` (4.2 and 5.9), `NEGATIVE REGULATION OF GENE
EXPRESSION` (4.2), `REGULATION OF CELL CYCLE` (3.9), `REGULATION OF RNA METABOLIC PROCESS` (3.2),
`REGULATION OF CELL DIFFERENTIATION` (3.1).

The ratio is shape-dependent — a two-group split has a smaller null than a four-group split — so
ratios normally do not compare across rows. Here two rows happen to have almost the same shape,
which makes one comparison fair and decisive:

| candidate | group sizes | null median | gain/read | ratio |
|---|---|---|---|---|
| `transcription_factor` | 97 / 19 | 2.314e-5 | 3.221e-5 | **1.4** |
| `TRANSCRIPTION COREGULATOR ACTIVITY` | 98 / 18 | 2.023e-5 | 1.340e-4 | **6.6** |

Same shape, nearly the same null, four times the gain. "Is this a transcription factor" is too
coarse a question; "is this a transcription coregulator", or "is this a chromatin protein", is
not. The annotation that matters is the specific functional one, not the broad census.

`protein_complex` behaves the same way in reverse: weak alone (1.2) but present in most of the
top-ranked conjunctions, reaching 16.7 when combined with `effect_magnitude>=3`. Treat those with
care — `effect_magnitude` is nearly the outcome, so anything conjoined with it inherits part of
its circularity. The honest reading is that complex membership *refines* an effect-magnitude split
rather than standing on its own.

## Result 3 — the transposed mapping finds one pathway, from four independent libraries

This is the clearest result of the whole study. Asking which properties of a *readout* gene decide
which perturbations move it, over 16,038 genes with stability selection inside its design range,
the answer is cholesterol and sterol biosynthesis — and it arrives from GO, Reactome,
WikiPathways and MSigDB Hallmark independently.

| rank | gene set | units in set | gain ÷ null median |
|---|---|---|---|
| 2 | `CHOLESTEROL METABOLISM WITH BLOCH AND KANDUTSCH-RUSSELL PATHWAYS` (WikiPathways) | 33 | **137.6** |
| 3 | `CHOLESTEROL BIOSYNTHESIS PATHWAY IN HEPATOCYTES` (WikiPathways) | 28 | 117.5 |
| 7 | `CHOLESTEROL BIOSYNTHESIS` (Reactome) | 20 | 103.7 |
| 28 | `ACTIVATION OF GENE EXPRESSION BY SREBF (SREBP)` (Reactome) | 34 | 102.5 |
| 29 | `REGULATION OF CHOLESTEROL BIOSYNTHESIS BY SREBP` (Reactome) | 45 | 93.1 |
| 8 | `SECONDARY ALCOHOL BIOSYNTHETIC PROCESS` (GO BP) | 26 | 89.3 |
| 6 | `HALLMARK_CHOLESTEROL_HOMEOSTASIS` (MSigDB) | 48 | 82.3 |
| 10 | `METABOLISM OF STEROIDS` (Reactome) | 103 | 57.7 |
| 14 | `HALLMARK_MTORC1_SIGNALING` (MSigDB) | 113 | 42.8 |
| 16 | `SMALL MOLECULE BIOSYNTHETIC PROCESS` (GO BP) | 283 | 33.9 |
| 19 | `METABOLISM OF LIPIDS` (Reactome) | 544 | 23.1 |

Three things make this more than a single lucky set:

1. **It is not one set counted many times.** The sets span 20 to 544 units and the redundancy
   walk kept them at |rho| ≤ 0.9, so they are overlapping but genuinely different partitions.
   Exactly one near-duplicate, `STEROL METABOLIC PROCESS`, was screened out as `REDUNDANT`.
2. **The ratio decays as the set broadens** — 104 for the tight 20-gene Reactome core, 58 at 103
   genes, 34 at 283, 23 at 544. That is the signature of a localised signal being diluted by
   unrelated members, not of an artefact that would grow with set size.
3. **The pathway's regulator surfaces independently.** SREBP is the master transcriptional
   controller of cholesterol biosynthesis, and both SREBP sets rank near the top on their own.

The mechanistic reading is that these genes form a tightly co-regulated module: because SREBP
drives them together, they move together across almost any perturbation, which makes "which
perturbations move this gene" highly predictable from membership alone. It is a statement about
co-regulation, not about any single perturbation.

On this side the annotated attributes do clear their nulls, because 16,038 units give them real
support: `paralog_presence` 4.5, `transcription_factor` 5.3, `protein_complex` 3.5. Only
`regulatory_out_degree` stays inside its null. Gene sets account for 90 of the 104 candidates that
pass both tests.

## What this changes about the earlier runs

The first two runs concluded that only measurement properties cleared their nulls and read as a
negative result about biology. With the annotation in hand that conclusion needs splitting in two:

* **On the perturbation side it holds, and is now better founded.** Four real biological
  annotations were tested and none of them separates response profiles beyond its own null. The
  gene sets that do survive are about chromatin and transcriptional regulation, and their effect
  is modest (ratios 3–7 against 1.4 for the TF census).
* **On the gene side it was wrong, and the missing library was the reason.** The family the
  specification ranked first by value per unit of work was the one family that had no data. With
  it, the strongest candidate in the table after `gene_detection_rate` is a 33-gene cholesterol
  pathway at 137 times its null.

## Still not covered

* **Three attributes remain gated**: `pluripotency_network`, `stem_cell_essentiality` and
  `gene_embedding_cluster`. No source for these is on the host. Published essentiality is measured
  in cancer lines and remains **a known mismatch for H1 ESC** wherever it is used.
* **No embedding**, so the cluster family still proposes nothing.
* **Sequence patterns did not run.** GENCODE's GTF and genome FASTA are on hand, so promoter
  sequence is now obtainable, but `sequence_field` currently carries this study's encoded
  attribute string. Pointing it at promoter sequence means running the framework's own
  `KmerAssocModule` and `GappedPairModule` instead of this module — a separate run, not a flag.
* **The (perturbation, gene) pair level is still untested.** Every candidate is one integer label
  per unit, so no property of a *pair* can be expressed — including the obvious biological ones,
  such as whether a readout gene responds to a perturbation because the two share a complex or a
  pathway. The cholesterol result is a property of the readout gene alone; it does not say which
  perturbations move it, only that membership predicts the pattern.
* **Stability over 145 units is still coarser than the mechanism was designed for.** The
  perturbation run lowers the floor from 1,000 to 30 and measures stability over 93 units per
  subsample. The gene run does not override the floor.

## Commands

```bash
python -m signalstudy.run --phase0 <phase0> --phase1 <phase1> \
  --tensor <out>/counts_tensor.npz --annotations <annotations> --out <out_bio>

python -m signalstudy.run --phase0 <phase0> --phase1 <phase1> \
  --tensor <out>/counts_tensor.npz --annotations <annotations> --mapping genes \
  --min-subsample-units 1000 --component-bands 5 --out <out_bio_genes>
```
