"""Layer 1: the pre-registered candidate list, frozen.

The list is frozen so that the ranked output cannot be read as the result of a search over
which properties to test. `DIGEST` is the content hash of the declarations below; it is written
into the run's provenance record together with the git commit, and a change to any declaration
changes it.

Two kinds of entry:

* `ATTRIBUTES` are derivable from the expression data and the Phase 0 contract alone, so they
  are built and scored on every run.
* `GATED` need an external annotation the box does not hold. They are declared here rather than
  left out, so the ranked table is read against the full pre-registered list and the absences
  are visible. Each says what it needs and what is wrong with the usual source of it.

`effect_magnitude` is very nearly the outcome: the response is the perturbation's profile and
this is the size of that profile's departure from the pooled one. It will rank at or near the
top and that is not a finding, so it carries `scale_reference=True` and the report labels it.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from core.types import content_hash

#: Quantile count for a continuous attribute unless its declaration overrides it.
DEFAULT_QUANTILES = 4

#: Fewest perturbations a group may hold. With 145 units a smaller group is not estimable, and
#: the gain it earns is noise the stratified comparison cannot separate from signal.
MIN_SUPPORT = 10


@dataclass(frozen=True)
class Attribute:
    """One pre-registered property of the knocked-down gene.

    `source` names where the value comes from: a column of Phase 0's `perturbations.tsv`, or a
    `derived:` key this study computes in `tensor.basal_statistics` / `tensor.dominant_batch`.
    `kind` decides how the value becomes a grouping: `quantile` bins it, `binary` takes it as
    given, `categorical` collapses rare levels together.
    """

    name: str
    source: str
    kind: str                       # quantile | binary | categorical
    description: str
    quantiles: int = DEFAULT_QUANTILES
    scale_reference: bool = False

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "source": self.source, "kind": self.kind,
                "description": self.description, "quantiles": self.quantiles,
                "scale_reference": self.scale_reference}


ATTRIBUTES: tuple[Attribute, ...] = (
    Attribute("knockdown_efficacy", "knockdown_log2_fold_change", "quantile",
              "log2 fold change of the target gene's own expression against the controls; how "
              "well the reagent worked"),
    Attribute("target_basal_expression", "basal_expression", "quantile",
              "the target gene's mean normalised expression in the control cells"),
    Attribute("target_basal_dispersion", "derived:basal_dispersion", "quantile",
              "the target gene's dispersion across control cells, variance over mean of the "
              "normalised counts"),
    Attribute("target_detection_rate", "derived:basal_detection_rate", "quantile",
              "the share of control cells in which the target gene is detected at all"),
    Attribute("cells_per_perturbation", "n_cells", "quantile",
              "how many cells carry this perturbation; a measurement property, not a biological "
              "one, and the first thing a gain must be checked against"),
    Attribute("median_depth", "median_total_umi", "quantile",
              "the median total UMI count of this perturbation's cells"),
    Attribute("dominant_batch", "derived:dominant_batch", "categorical",
              "the batch holding most of this perturbation's cells, rare batches collapsed "
              "together"),
    Attribute("effect_magnitude", "effect_l2", "quantile",
              "the L2 norm of the perturbation's delta against the control profile",
              scale_reference=True),
)

#: The transposed mapping's attributes: properties of a *readout* gene, asked against the
#: question of which perturbations move it. The unit count (every measured gene) sits inside the
#: discovery subsystem's design range, so stability selection works there without the override
#: the perturbation mapping needs.
#:
#: Deliberately absent: anything built from the gene's responses across perturbations, such as
#: its mean absolute effect. That is the outcome of the transposed mapping under another name,
#: and `effect_magnitude` is already as close to the outcome as this study goes.
GENE_ATTRIBUTES: tuple[Attribute, ...] = (
    Attribute("gene_basal_expression", "derived:gene_basal_expression", "quantile",
              "the gene's mean normalised log expression across the control cells"),
    Attribute("gene_basal_dispersion", "derived:gene_basal_dispersion", "quantile",
              "the variance of that expression across control cells"),
    Attribute("gene_detection_rate", "derived:gene_detection_rate", "quantile",
              "the share of control cells detecting the gene"),
    Attribute("gene_pooled_abundance", "derived:gene_pooled_abundance", "quantile",
              "the gene's share of all reads pooled over the perturbations, which is the bin "
              "weight the objective itself gives it"),
)

#: Attributes that describe the gene itself rather than how it was measured. Each needs an
#: external annotation file, so each is declared here and contributed only when its source was
#: supplied; `annotations.Annotations.build` records the coverage it achieved. They apply to both
#: mappings: for the perturbation mapping the gene is the knockdown target, for the transposed
#: mapping it is the readout gene, and the property asked about is the same property of the same
#: kind of object.
#:
#: Over 145 units the minimum-support rule collapses most of these towards a binary split - 21 of
#: the 145 targets are transcription factors and 24 regulate anything in TRRUST - and the encoder
#: renumbers whatever levels survive. Over the 16,038 gene units they have room to keep four.
ANNOTATION_ATTRIBUTES: tuple[Attribute, ...] = (
    Attribute("transcription_factor", "annotation:tf_census", "binary",
              "whether the gene is a sequence-specific DNA-binding transcription factor. The "
              "census is curated across many cell types at once, so it says nothing about "
              "whether the factor is active in H1 embryonic stem cells"),
    Attribute("protein_complex", "annotation:corum", "quantile",
              "how many annotated protein complexes the gene is a subunit of, zero included. "
              "Complex catalogues are assembled largely from HeLa and HEK293 pull-downs"),
    Attribute("paralog_presence", "annotation:paralogs", "quantile",
              "the percentage identity of the gene's closest paralogue, zero when it has none. "
              "Paralogy is a property of the genome rather than of a cell line, so this is the "
              "one annotated attribute whose source carries no cell-type mismatch"),
    Attribute("regulatory_out_degree", "annotation:trrust", "quantile",
              "how many distinct genes the gene is recorded as regulating, zero included. "
              "Literature-curated rather than inferred, which softens but does not remove the "
              "circularity of scoring a perturbation screen against a regulatory network"),
)

#: What is still gated, and why. Four entries left this table when their sources arrived and are
#: now in `ANNOTATION_ATTRIBUTES` above; these three have no data on the analysis host.
GATED: Mapping[str, Mapping[str, str]] = {
    "pluripotency_network": {
        "needs": "membership of the core pluripotency network",
        "provenance": "this is the one annotation whose usual source is matched to H1, so it is "
                      "the most valuable of the gated set"},
    "stem_cell_essentiality": {
        "needs": "an essentiality score for the target in H1",
        "provenance": "published essentiality is measured in cancer lines; using it for H1 is a "
                      "known mismatch and must be flagged wherever it appears"},
    "gene_embedding_cluster": {
        "needs": "a pretrained per-gene embedding, clustered",
        "provenance": "an embedding trained on expression data encodes basal expression, which "
                      "`target_basal_expression` already tests; the redundancy filter is what "
                      "separates the two"},
}

#: The content hash of the frozen list; written into the provenance record of every run.
DIGEST = content_hash({"attributes": [a.as_dict() for a in ATTRIBUTES],
                       "gene_attributes": [a.as_dict() for a in GENE_ATTRIBUTES],
                       "annotation_attributes": [a.as_dict() for a in ANNOTATION_ATTRIBUTES],
                       "gated": {k: dict(v) for k, v in GATED.items()},
                       "min_support": MIN_SUPPORT})


def declared(mapping: str) -> tuple[Attribute, ...]:
    """The frozen list for one mapping: `perturbations` or `genes`."""
    if mapping == "perturbations":
        return ATTRIBUTES
    if mapping == "genes":
        return GENE_ATTRIBUTES
    raise KeyError(f"no mapping {mapping!r}; mappings: perturbations, genes")


def annotated(mapping: str, available: Sequence[str]) -> tuple[Attribute, ...]:
    """The frozen list for `mapping`, plus every annotated attribute whose source was supplied.

    An annotated attribute is never declared without its values: a declared attribute with no
    data would be encoded as a single constant level, screened out as `CONSTANT`, and read in the
    table as "tested, found nothing" when it was never tested at all.
    """
    extra = tuple(a for a in ANNOTATION_ATTRIBUTES if a.name in set(available))
    return (*declared(mapping), *extra)


def by_name(name: str) -> Attribute:
    found = {a.name: a for a in (*ATTRIBUTES, *GENE_ATTRIBUTES, *ANNOTATION_ATTRIBUTES)}
    if name not in found:
        raise KeyError(f"no pre-registered attribute {name!r}; known: {sorted(found)}")
    return found[name]
