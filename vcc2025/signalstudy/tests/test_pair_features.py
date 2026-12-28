"""The pair-feature builders: do they mark the cells they claim to?"""
from __future__ import annotations

import gzip

import numpy as np
import pytest

from signalstudy.annotations import SymbolMap
from signalstudy.pairs import discovered, features

TARGETS = ["SOX2", "POU5F1", "NANOG", "ACTB", "GAPDH"]
GENES = ["SOX2", "POU5F1", "NANOG", "ACTB", "GAPDH", "SOX3", "MYC", "TP53", "LIN28A", "KLF4"]


@pytest.fixture
def axes():
    return features.Axes.of(TARGETS, GENES, SymbolMap.empty())


def test_the_self_feature_marks_the_knocked_out_gene_only(axes):
    made = features.self_feature(axes)
    assert [rows.tolist() for rows in made.marked] == [[0], [1], [2], [3], [4]]
    assert made.n_marked == 5


def test_a_group_marks_only_the_units_inside_it(axes):
    groups = {"PLURI": frozenset({"SOX2", "POU5F1", "NANOG", "LIN28A"})}
    made, = features.from_groups(axes, groups, family="gene set", source="x", prefix="set",
                                 min_marked=1)
    inside = [0, 1, 2, 8]
    assert made.marked[0].tolist() == inside          # SOX2 is in the group
    assert made.marked[1].tolist() == inside
    assert made.marked[3].tolist() == []              # ACTB is not
    assert made.n_units_touched == 3


def test_a_group_with_no_unit_inside_produces_nothing(axes):
    groups = {"OTHER": frozenset({"MYC", "TP53"})}
    assert features.from_groups(axes, groups, family="gene set", source="x", prefix="set",
                                min_marked=1) == []


def test_min_marked_drops_a_hypothesis_too_small_to_judge(axes):
    groups = {"PLURI": frozenset({"SOX2", "POU5F1"})}
    assert features.from_groups(axes, groups, family="gene set", source="x", prefix="set",
                                min_marked=1000) == []


def test_a_directed_relation_marks_the_right_side(axes):
    forward = {"SOX2": frozenset({"MYC", "KLF4"})}
    made = features.from_edges(axes, forward, name="t", family="regulation", detail="d")
    assert made.marked[0].tolist() == [6, 9]
    assert made.marked[1].tolist() == []


def test_paralogue_cut_offs_are_nested(tmp_path, axes):
    path = tmp_path / "paralogs.tsv"
    path.write_text(
        "ensembl_gene_id\texternal_gene_name\thsapiens_paralog_ensembl_gene\t"
        "hsapiens_paralog_associated_gene_name\thsapiens_paralog_perc_id\n"
        "E1\tSOX2\tE9\tSOX3\t85.0\n"
        "E1\tSOX2\tE8\tKLF4\t25.0\n", encoding="utf-8")
    made = {f.name: f for f in features.paralog_features(axes, path)}
    assert made["paralog_ge_0"].marked[0].tolist() == [5, 9]
    assert made["paralog_ge_50"].marked[0].tolist() == [5]
    assert made["paralog_ge_80"].marked[0].tolist() == [5]
    assert set(made["paralog_ge_80"].marked[0]) <= set(made["paralog_ge_0"].marked[0])


def test_genome_position_is_read_from_a_gtf(tmp_path, axes):
    path = tmp_path / "mini.gtf.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write("#comment\n")
        for name, chrom, start in (("SOX2", "chr3", 181_711_925), ("MYC", "chr8", 127_735_434),
                                   ("TP53", "chr8", 127_800_000), ("ACTB", "chr7", 5_527_151)):
            fh.write(f"{chrom}\tHAVANA\tgene\t{start}\t{start + 1000}\t.\t+\t.\t"
                     f'gene_id "X"; gene_name "{name}";\n')
    positions = features.gene_positions(path)
    assert positions["SOX2"] == ("chr3", 181_711_925)
    made = {f.name: f for f in features.cis_features(axes, positions, str(path))}
    assert made == {} or "same_chromosome" in made


def test_neighbourhood_features_take_the_top_by_correlation(axes):
    values = np.zeros((axes.n_units, axes.n_bins), dtype=np.float32)
    values[0, [6, 7]] = [0.9, 0.8]            # SOX2 correlates with MYC then TP53
    values[0, 9] = -0.95                      # and anti-correlates with KLF4
    found = discovered.CoExpression(values=values, n_cells=100, source="test")
    made = {f.name: f for f in discovered.neighbourhood_features(axes, found, sizes=(2,))}
    assert set(made["coexpressed_with_top2"].marked[0].tolist()) == {6, 7}
    assert 9 in made["coexpressed_against_top2"].marked[0].tolist()


def test_a_planted_block_is_recovered(axes):
    """Alternating thresholding must find a block nobody named."""
    rng = np.random.default_rng(3)
    deviation = rng.normal(0.0, 0.05, size=(30, 400))
    units, genes = list(range(5)), list(range(20, 60))
    deviation[np.ix_(units, genes)] += 2.0
    found = discovered.blocks(deviation, np.random.default_rng(1),
                              shapes=((5, 40),), seeds=40, steps=10)
    assert found
    best_units, best_genes, score, tail = found[0]
    assert tail == "up"
    assert set(best_units.tolist()) == set(units)
    assert len(set(best_genes.tolist()) & set(genes)) >= 38
    assert score > 1.5


def test_block_features_mark_the_block_and_nothing_else(axes):
    found = [(np.array([0, 2]), np.array([3, 4, 5]), 1.5, "up")]
    made, = discovered.block_features(axes, found, "half_a", 10)
    assert made.marked[0].tolist() == [3, 4, 5]
    assert made.marked[1].tolist() == []
    assert made.marked[2].tolist() == [3, 4, 5]
    assert made.family in __import__("signalstudy.pairs.run",
                                     fromlist=["DERIVED"]).DERIVED


def test_the_knocked_out_genes_own_readout_is_removed(axes):
    """Every relation holds between a gene and itself, and the on-target effect is an order of
    magnitude larger than anything else in the data. If it were left in, each hypothesis would be
    ranked for containing it."""
    groups = {"PLURI": frozenset({"SOX2", "POU5F1", "NANOG", "LIN28A"})}
    made, = features.from_groups(axes, groups, family="gene set", source="x", prefix="set",
                                 min_marked=1)
    assert 0 in made.marked[0].tolist()                       # SOX2's own bin, before
    stripped = features.without_self(axes, made)
    assert 0 not in stripped.marked[0].tolist()               # and after
    assert stripped.marked[0].tolist() == [1, 2, 8]
    assert stripped.marked[1].tolist() == [0, 2, 8]           # POU5F1 keeps SOX2, drops its own
    assert stripped.n_marked == made.n_marked - made.n_units_touched


def test_removing_the_self_readout_leaves_an_unrelated_feature_alone(axes):
    forward = {"SOX2": frozenset({"MYC", "KLF4"})}
    made = features.from_edges(axes, forward, name="t", family="regulation", detail="d")
    assert features.without_self(axes, made).marked[0].tolist() == made.marked[0].tolist()


def test_an_alias_that_would_merge_two_measured_genes_is_refused():
    """The TAZ defect. Ensembl lists `TAZ` only as a synonym of `WWTR1`, because tafazzin is now
    `TAFAZZIN`. This dataset measures both `TAZ` and `WWTR1` as separate genes, so applying that
    alias merges a mitochondrial cardiolipin remodeller into a Hippo-pathway coactivator - and
    the knockout called `TAZ` is tafazzin.
    """
    from signalstudy.annotations import SymbolMap
    raw = SymbolMap(canonical={"TAZ": "WWTR1", "WWTR1": "WWTR1", "MFSD10": "SLC75A1"},
                    source="test")
    measured = ["TAZ", "WWTR1", "MFSD10", "SOX2"]
    assert raw.of("TAZ") == "WWTR1"                   # the hazard, before
    pinned = raw.pinned(measured)
    assert pinned.of("TAZ") == "TAZ"                  # and after: each keeps its own identity
    assert pinned.of("WWTR1") == "WWTR1"
    # An alias whose target is not measured is harmless and still applied, so annotation written
    # against the current symbol keeps matching.
    assert pinned.of("MFSD10") == "SLC75A1"
    assert pinned.of("SOX2") == "SOX2"


def test_pinning_keeps_the_two_genes_in_separate_columns():
    from signalstudy.annotations import SymbolMap
    raw = SymbolMap(canonical={"TAZ": "WWTR1", "WWTR1": "WWTR1"}, source="test")
    genes = ["TAZ", "WWTR1", "SOX2"]
    merged = features.Axes.of(["TAZ"], genes, raw)
    assert merged.bins_of()["WWTR1"] == [0, 1]        # two distinct genes under one key
    kept = features.Axes.of(["TAZ"], genes, raw.pinned(genes))
    assert kept.bins_of()["TAZ"] == [0]
    assert kept.bins_of()["WWTR1"] == [1]
    assert features.self_feature(kept).marked[0].tolist() == [0]


def test_streamed_correlation_matches_numpy_and_stays_a_correlation():
    """The defect this guards: `cross`'s rows are the knocked-out genes' columns, so their
    moments must be read from those positions. Indexing by `range(len(targets))` instead divides
    each covariance by an unrelated gene's standard deviation, and the published 145-unit run
    carried a 'correlation' matrix with 64 % of its values outside [-1, 1] and a maximum of
    11,940.
    """
    rng = np.random.default_rng(17)
    cells = rng.random((400, 12)) * rng.integers(0, 2, (400, 12))
    columns = [7, 2, 11]                       # the knocked-out genes, not the first three
    cross = cells[:, columns].T @ cells
    found = discovered.correlation(cross, cells.sum(axis=0), (cells ** 2).sum(axis=0),
                                   len(cells), columns)
    expected = np.corrcoef(cells, rowvar=False)[columns]
    assert found.shape == (3, 12)
    assert np.abs(found).max() <= 1.0 + 1e-12
    assert np.allclose(found, expected, atol=1e-9)
    assert np.allclose(np.diag(found[:, columns]), 1.0, atol=1e-9)


def test_correlation_is_zero_where_a_gene_never_varies():
    cells = np.ones((50, 4))
    cells[:, 1] = np.arange(50)
    found = discovered.correlation(cells[:, [1]].T @ cells, cells.sum(axis=0),
                                   (cells ** 2).sum(axis=0), 50, [1])
    assert found[0, 0] == 0.0 and found[0, 2] == 0.0
    assert found[0, 1] == pytest.approx(1.0)
