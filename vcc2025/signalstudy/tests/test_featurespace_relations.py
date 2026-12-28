"""The relation generator: markings, support, conjunctions, and the zero that shapes it all.

The decisive test here is the last one. A rule that resolves to the same gene set for every
knockout is a property of the measured gene alone, however it was written, and the objective must
score it at nothing. That is why a feature vector is not a hypothesis, and why every family in the
generator is a function of both rows.
"""
from __future__ import annotations

import numpy as np
import pytest

from signalstudy.featurespace import relations, statistics
from signalstudy.featurespace.table import FeatureTable
from signalstudy.pairs.objective import Baseline, marked_gain

N_UNITS, N_GENES = 20, 200


@pytest.fixture
def built():
    """A table of 200 genes: four chromosomes, a numeric column, and a set column."""
    rng = np.random.default_rng(7)
    genes = tuple(f"G{i:03d}" for i in range(N_GENES))
    table = FeatureTable(genes=genes)
    table.add_categorical("chromosome", [f"chr{i % 8 + 1}" for i in range(N_GENES)], "test")
    table.add_categorical("biotype", ["protein_coding"] * N_GENES, "test")
    table.add_numeric("basal_mean", rng.normal(size=N_GENES), "test")
    table.add_numeric("gene_length", rng.integers(500, 50_000, size=N_GENES).astype(float),
                      "test")
    table.add_sets("corum_complexes",
                   [frozenset({f"C{i % 7}"}) for i in range(N_GENES)], "test")
    return table


@pytest.fixture
def axis(built):
    return relations.Axis.of(built.genes[:N_UNITS], built)


def test_the_axis_rejects_a_knockout_the_table_does_not_hold(built):
    with pytest.raises(KeyError, match="not rows of the feature table"):
        relations.Axis.of(("NOT_A_GENE",), built)


def test_shared_category_marks_exactly_the_genes_holding_the_unit_s_value(built, axis):
    marker = relations.Marker(built, axis)
    rule = relations.Rule("shared_category", "same chromosome", ("chromosome",))
    marked = marker.mark(rule)
    for unit, row in enumerate(axis.rows):
        mine = built.categorical["chromosome"][row]
        assert set(marked[unit].tolist()) == set(
            np.flatnonzero(built.categorical["chromosome"] == mine).tolist())


def test_shared_element_marks_every_gene_sharing_a_set_member(built, axis):
    marker = relations.Marker(built, axis)
    rule = relations.Rule("shared_element", "same complex", ("corum_complexes",))
    marked = marker.mark(rule)
    for unit, row in enumerate(axis.rows):
        mine = built.sets["corum_complexes"][row]
        expected = {position for position, values in enumerate(built.sets["corum_complexes"])
                    if values & mine}
        assert set(marked[unit].tolist()) == expected


def test_bounded_difference_marks_both_sides_of_the_unit_s_value(built, axis):
    marker = relations.Marker(built, axis)
    values = built.numeric["basal_mean"]
    rule = relations.Rule("bounded_difference", "gap", ("basal_mean",), (0.1, 0.5))
    marked = marker.mark(rule)
    for unit, row in enumerate(axis.rows):
        gap = np.abs(values - values[row])
        assert set(marked[unit].tolist()) == set(np.flatnonzero((gap >= 0.1)
                                                                & (gap <= 0.5)).tolist())


def test_both_high_marks_nothing_for_a_unit_outside_the_tail(built, axis):
    marker = relations.Marker(built, axis)
    rule = relations.Rule("both_high", "both high", ("basal_mean",), (0.25,))
    marked = marker.mark(rule)
    cut = np.quantile(built.numeric["basal_mean"], 0.75)
    for unit, row in enumerate(axis.rows):
        if built.numeric["basal_mean"][row] >= cut:
            assert len(marked[unit])
        else:
            assert not len(marked[unit])


def test_a_column_with_one_value_produces_no_shared_category_rule(built):
    rules = relations.generate(built, np.random.default_rng(0))
    assert not [r for r in rules if r.columns == ("biotype",)]
    assert [r for r in rules if r.columns == ("chromosome",)]


def test_raw_coordinates_are_never_differenced(built):
    built.add_numeric("tss", np.arange(N_GENES, dtype=float), "test")
    rules = relations.generate(built, np.random.default_rng(0))
    assert not [r for r in rules
                if r.family == "bounded_difference" and r.columns == ("tss",)]
    # but the tails are still offered, which are a real pair question on a coordinate
    assert [r for r in rules if r.family == "both_high" and r.columns == ("tss",)]


def test_support_is_judged_on_the_whole_marking():
    """At the study's own scale - 292 knockouts by 18,080 genes - so the floor actually bites."""
    real = relations.Axis(units=tuple(f"K{i}" for i in range(292)),
                          rows=tuple(range(292)), n_genes=18_080)
    def flat(per_unit: int) -> list[np.ndarray]:
        return [np.arange(per_unit, dtype=np.int32) for _ in range(real.n_units)]
    assert not relations.within_support(flat(1), real)         # 292 cells, under the floor
    assert not relations.within_support(flat(18_080), real)    # everything, over the ceiling
    assert relations.within_support(flat(900), real)           # about 5%
    # The bounds are on the whole marking, not on any one unit's share of it, and they are
    # inclusive: one gene per unit either side of the floor decides it.
    import math
    per_unit = math.ceil(relations.SUPPORT_FLOOR * real.n_cells / real.n_units)
    assert relations.within_support(flat(per_unit), real)
    assert not relations.within_support(flat(per_unit - 1), real)
    assert relations.within_support(flat(int(relations.SUPPORT_CEILING * real.n_genes)), real)


def test_a_conjunction_is_checked_on_itself_not_on_its_parts(built, axis):
    """Two rules can each pass support and their conjunction fall outside it. The conjunction is
    the hypothesis being tested, so it is the conjunction that is judged - which means every rule
    the generator yields satisfies the bounds in its own right."""
    marker = relations.Marker(built, axis)
    parents = [relations.Rule("shared_category", "same chromosome", ("chromosome",)),
               relations.Rule("both_high", "both high", ("basal_mean",), (0.25,))]
    assert all(relations.within_support(marker.mark(p), axis) for p in parents)
    made = list(relations.conjunctions(parents, marker, axis, np.random.default_rng(0), depth=2))
    assert made
    for rule in made:
        assert relations.within_support(marker.mark(rule), axis)
    # A conjunction that marks nothing is outside the bounds and is never yielded.
    assert not relations.within_support([np.array([], dtype=np.int32)] * axis.n_units, axis)


def test_a_conjunction_never_joins_two_rules_over_the_same_column(built, axis):
    marker = relations.Marker(built, axis)
    parents = [relations.Rule("both_high", "high", ("basal_mean",), (0.25,)),
               relations.Rule("both_low", "low", ("basal_mean",), (0.25,)),
               relations.Rule("shared_category", "chrom", ("chromosome",))]
    for rule in relations.conjunctions(parents, marker, axis, np.random.default_rng(0), depth=2):
        columns = [p.all_columns for p in rule.parts]
        assert len({c for part in columns for c in part}) == sum(len(c) for c in columns)


def test_a_conjunction_marks_the_intersection(built, axis):
    marker = relations.Marker(built, axis)
    left = relations.Rule("shared_category", "chrom", ("chromosome",))
    right = relations.Rule("both_high", "high", ("basal_mean",), (0.25,))
    both = relations.Rule("conjunction", "both", (), (), (left, right))
    marked = marker.mark(both)
    for unit, (a, b) in enumerate(zip(marker.mark(left), marker.mark(right), strict=True)):
        assert set(marked[unit].tolist()) == set(a.tolist()) & set(b.tolist())


def test_the_knockout_side_power_count_is_the_units_a_rule_touches(axis):
    marked = [np.array([1, 2], dtype=np.int32) if unit < 7 else np.array([], dtype=np.int32)
              for unit in range(axis.n_units)]
    assert relations.knockouts_separated(marked) == 7
    assert relations.distinct_markings(marked) == 2


def test_identical_markings_hash_alike_and_different_ones_do_not(axis):
    one = [np.array([1, 2], dtype=np.int32) for _ in range(axis.n_units)]
    same = [np.array([1, 2], dtype=np.int32) for _ in range(axis.n_units)]
    other = [np.array([1, 3], dtype=np.int32) for _ in range(axis.n_units)]
    assert relations.marking_digest(one) == relations.marking_digest(same)
    assert relations.marking_digest(one) != relations.marking_digest(other)


def test_the_specification_digest_is_stable_and_sensitive(built):
    one = relations.Specification(columns=built.columns, families=("shared_category",))
    assert one.digest == relations.Specification(columns=built.columns,
                                                 families=("shared_category",)).digest
    assert one.digest != relations.Specification(columns=built.columns,
                                                 families=("shared_category",),
                                                 max_depth=2).digest
    assert one.digest != relations.Specification(columns=built.columns[:3],
                                                 families=("shared_category",)).digest


def test_a_rule_digest_ignores_how_the_rule_was_phrased(built):
    one = relations.Rule("shared_category", "k and g share chromosome", ("chromosome",))
    other = relations.Rule("shared_category", "same chromosome, differently worded",
                           ("chromosome",))
    assert one.digest == other.digest


def test_a_relation_that_marks_the_same_genes_for_every_knockout_scores_nothing():
    """The constraint the whole package is built around.

    `both_high` on a column where every knockout sits in the tail resolves to one gene set,
    shared by all of them. However it is phrased, that is a property of the measured gene alone,
    and the objective scores it at zero - eight orders of magnitude below a planted interaction.
    A developer who marks "genes with high GC" and gets zeros is seeing this work, not fail.
    """
    rng = np.random.default_rng(11)
    shares = rng.dirichlet(np.full(N_GENES, 0.7))
    depth = rng.integers(40_000, 120_000, size=N_UNITS)
    counts = np.stack([np.stack([rng.multinomial(int(d), shares) for d in depth])
                       for _ in range(2)]).astype(np.float64)
    base = Baseline.of(counts)
    shared = np.arange(0, N_GENES, 4, dtype=np.int32)
    flat = [shared for _ in range(N_UNITS)]
    assert abs(marked_gain(base, flat).gain_per_read) < 1e-8

    # The same number of marked cells, but each unit's own set: a real interaction, planted.
    lifted = counts.copy()
    private = [rng.choice(N_GENES, len(shared), replace=False).astype(np.int32)
               for _ in range(N_UNITS)]
    for part in range(2):
        for unit, rows in enumerate(private):
            lifted[part, unit, rows] *= 3
    planted = marked_gain(Baseline.of(lifted), private).gain_per_read
    assert planted > 1e-3
    assert abs(marked_gain(base, flat).gain_per_read) < planted / 1e5


def test_the_screen_needs_both_nulls_beaten():
    high = statistics.NullDraws.of([0.1] * 50, 1.0)
    low = statistics.NullDraws.of([2.0] * 50, 1.0)
    assert statistics.clears(1.0, high, high)
    assert not statistics.clears(1.0, high, low)
    assert not statistics.clears(1.0, low, high)
    assert not statistics.clears(float("nan"), high, high)
    assert not statistics.clears(1.0, statistics.NullDraws.empty(), high)


def test_two_reference_relations_naming_different_sets_are_different_rules():
    """The digest ignores phrasing, which is right for a generated rule - its identity is its
    column and its bin - and wrong for a reference relation, whose identity is the gene set it
    names and nothing else. Without a key, every sterol set collided with `self`: same family,
    same column, no numbers, and 24 of them were silently dropped as one duplicate rule.
    """
    one = relations.Rule("reference", "k and g are both in CHOLESTEROL BIOSYNTHESIS",
                         ("ensembl_id",), key="set:CHOLESTEROL BIOSYNTHESIS")
    other = relations.Rule("reference", "k and g are both in STEROL METABOLISM",
                           ("ensembl_id",), key="set:STEROL METABOLISM")
    on_target = relations.Rule("reference", "g is k itself", ("ensembl_id",), key="self")
    assert len({one.digest, other.digest, on_target.digest}) == 3
    # and a generated rule, which carries no key, still collides across phrasings
    plain = relations.Rule("shared_category", "one wording", ("chromosome",))
    assert plain.digest == relations.Rule("shared_category", "another", ("chromosome",)).digest


def test_the_conjunction_draw_is_seeded_and_reaches_depth_three(built, axis):
    """The generated set must be fixed by the root seed, not by how long the search ran, and the
    budget must actually reach depth three rather than being spent entirely on depth two."""
    marker = relations.Marker(built, axis)
    parents = [relations.Rule("shared_category", "chrom", ("chromosome",)),
               relations.Rule("both_high", "high mean", ("basal_mean",), (0.25,)),
               relations.Rule("both_high", "high length", ("gene_length",), (0.25,)),
               relations.Rule("shared_element", "complex", ("corum_complexes",))]

    def draw(seed: int) -> list[str]:
        return [r.digest for r in relations.conjunctions(
            parents, marker, axis, np.random.default_rng(seed), depth=3, limit=40)]

    assert draw(5) == draw(5)
    made = list(relations.conjunctions(parents, marker, axis,
                                       np.random.default_rng(5), depth=3, limit=40))
    assert {r.depth for r in made} == {2, 3}
    for rule in made:
        assert relations.within_support(marker.mark(rule), axis)


def test_both_shared_element_paths_give_the_same_marking(built, axis):
    """`shared_element` has two implementations - a membership matrix for a column with few keys,
    concatenated index lists for one with many - and they must agree exactly. The matrix exists
    only because the index-list path took minutes per rule on the 1,024 promoter 5-mers; a faster
    path that marked different cells would be worse than a slow one.
    """
    rule = relations.Rule("shared_element", "same complex", ("corum_complexes",))
    masked = relations.Marker(built, axis)
    assert masked._element_masks("corum_complexes") is not None
    listed = relations.Marker(built, axis)
    relations.MASK_KEYS, original = 0, relations.MASK_KEYS
    try:
        assert listed._element_masks("corum_complexes") is None
        one, other = masked.mark(rule), listed.mark(rule)
    finally:
        relations.MASK_KEYS = original
    assert len(one) == len(other) == axis.n_units
    for left, right in zip(one, other, strict=True):
        assert left.tolist() == right.tolist()


def test_the_packed_count_matches_the_marking_it_stands_for(built, axis):
    """The conjunction search accepts or rejects a rule on `marked_cells` alone, so that count
    must equal the number of cells the rule's actual marking holds - for singles and, more to the
    point, for a conjunction built by ANDing two bit matrices."""
    marker = relations.Marker(built, axis)
    left = relations.Rule("shared_category", "chrom", ("chromosome",))
    right = relations.Rule("both_high", "high", ("basal_mean",), (0.25,))
    both = relations.Rule("conjunction", "both", (), (), (left, right))
    deep = relations.Rule("conjunction", "three", (), (),
                          (left, right, relations.Rule("shared_element", "complex",
                                                       ("corum_complexes",))))
    for rule in (left, right, both, deep):
        assert marker.marked_cells(rule) == sum(len(rows) for rows in marker.mark(rule))


def test_the_packed_marking_has_a_bit_for_every_marked_cell(built, axis):
    marker = relations.Marker(built, axis)
    rule = relations.Rule("shared_element", "complex", ("corum_complexes",))
    packed = marker.packed(rule)
    assert packed.shape == (axis.n_units, -(-axis.n_genes // 8))
    unpacked = np.unpackbits(packed, axis=1)[:, :axis.n_genes].astype(bool)
    for unit, rows in enumerate(marker.mark(rule)):
        assert np.flatnonzero(unpacked[unit]).tolist() == rows.tolist()
