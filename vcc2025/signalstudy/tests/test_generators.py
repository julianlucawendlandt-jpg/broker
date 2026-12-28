"""The candidate generators: every proposal is a supported partition of the units it was given."""
from __future__ import annotations

import numpy as np
from data.adapters.utils.discovery import Budget

from signalstudy.generators import Context
from signalstudy.generators.clusters import ClusterModule, Embedding, kmeans
from signalstudy.generators.factorisation import FactorisationModule, bands_of
from signalstudy.generators.genesets import GeneSetModule, GeneSets, coverage, load_gmt
from signalstudy.generators.subgroups import SubgroupModule, conditions_of

PARAMS = {"min_support": 10, "subgroup_depth": 2, "subgroup_beam": 8, "n_components": 3,
          "component_bands": 4, "factor_genes": 80, "cluster_k": 3}


def context_of(tensor, layout) -> Context:
    return Context(unit_keys=tensor.unit_keys, sequences=layout.sequences, layout=layout,
                   counts=tensor.counts,
                   levels={f.name: layout.levels_of(f.name) for f in layout.fields})


def test_conditions_cover_every_field(tensor, layout):
    found = conditions_of(context_of(tensor, layout))
    assert {c.attribute for c in found} == {f.name for f in layout.fields}
    ordered = [c for c in found if c.attribute == "knockdown_efficacy"]
    assert [c.operator for c in ordered] == [">="] * 3
    assert [c.level for c in ordered] == [1, 2, 3]


def test_categorical_fields_give_equality_conditions(tensor, layout):
    found = conditions_of(context_of(tensor, layout))
    batch = [c for c in found if c.attribute == "dominant_batch"]
    assert batch and {c.operator for c in batch} == {"=="}


def test_subgroups_are_supported_partitions(tensor, layout):
    context = context_of(tensor, layout)
    found = SubgroupModule().generate(context, PARAMS, Budget(max_seconds=30),
                                      np.random.default_rng(0))
    assert found
    for proposal in found:
        inside = len(proposal.members)
        assert min(inside, context.n_units - inside) >= PARAMS["min_support"]
        assert proposal.family == "subgroup"
        assert len(proposal.label) <= 80


def test_subgroups_never_repeat_an_attribute(tensor, layout):
    found = SubgroupModule().generate(context_of(tensor, layout), PARAMS, Budget(max_seconds=30),
                                      np.random.default_rng(0))
    for proposal in found:
        used = [part.split(">=")[0].split("==")[0] for part in proposal.label.split(" & ")]
        assert len(used) == len(set(used))


def test_subgroup_depth_zero_proposes_nothing(tensor, layout):
    found = SubgroupModule().generate(context_of(tensor, layout), {**PARAMS,
                                                                   "subgroup_depth": 0},
                                      Budget(max_seconds=30), np.random.default_rng(0))
    assert found == []


def test_factorisation_bands_are_supported(tensor, layout):
    context = context_of(tensor, layout)
    found = FactorisationModule().generate(context, PARAMS, Budget(max_seconds=60),
                                           np.random.default_rng(1))
    assert found
    for proposal in found:
        inside = len(proposal.members)
        assert min(inside, context.n_units - inside) >= PARAMS["min_support"]
        assert "non-negative factorisation" in proposal.detail


def test_bands_of_handles_a_mass_of_ties():
    values = np.array([0.0] * 40 + [1.0] * 20)
    found = bands_of(values, 4, 10)
    assert [len(members) for _, members in found] == [40, 20]


def test_kmeans_returns_k_clusters():
    rng = np.random.default_rng(4)
    points = np.concatenate([rng.normal(0, 0.1, (30, 3)), rng.normal(5, 0.1, (30, 3))])
    labels = kmeans(points, 2, rng)
    assert set(labels) == {0, 1}
    assert sorted(np.bincount(labels)) == [30, 30]


def test_the_gated_families_propose_nothing_without_their_input(tensor, layout):
    context = context_of(tensor, layout)
    budget, rng = Budget(max_seconds=10), np.random.default_rng(0)
    assert GeneSetModule().generate(context, PARAMS, budget, rng) == []
    assert ClusterModule().generate(context, PARAMS, budget, rng) == []


def test_a_gene_set_library_produces_membership_candidates(tmp_path, tensor, layout):
    context = context_of(tensor, layout)
    keys = list(context.unit_keys)
    lines = ["SET_A\thttp://x\t" + "\t".join(keys[:20]),
             "SET_TINY\thttp://x\t" + "\t".join(keys[:3]),
             "SET_B\thttp://x\t" + "\t".join(keys[20:45])]
    path = tmp_path / "library.gmt"
    path.write_text("\n".join(lines), encoding="utf-8")
    sets = load_gmt(path)
    assert len(sets) == 2            # SET_TINY names 3 genes, below MIN_SET_GENES
    assert coverage(sets, keys) == 45
    found = GeneSetModule(sets).generate(context, PARAMS, Budget(max_seconds=10),
                                         np.random.default_rng(0))
    assert sorted(p.label for p in found) == ["SET_A", "SET_B"]
    assert len(found[0].members) in (20, 25)


def test_an_embedding_produces_cluster_candidates(tensor, layout):
    context = context_of(tensor, layout)
    rng = np.random.default_rng(6)
    vectors = np.concatenate([rng.normal(0, 0.2, (context.n_units // 2, 4)),
                              rng.normal(4, 0.2, (context.n_units - context.n_units // 2, 4))])
    embedding = Embedding(source="synthetic", keys=context.unit_keys, vectors=vectors)
    found = ClusterModule(embedding).generate(context, {**PARAMS, "cluster_k": 2},
                                              Budget(max_seconds=20), np.random.default_rng(0))
    assert found
    assert all(p.family == "cluster" for p in found)


def test_a_partial_embedding_is_refused(tensor, layout):
    context = context_of(tensor, layout)
    embedding = Embedding(source="partial", keys=context.unit_keys[:-1],
                          vectors=np.zeros((context.n_units - 1, 3)))
    assert ClusterModule(embedding).generate(context, PARAMS, Budget(max_seconds=10),
                                             np.random.default_rng(0)) == []


def test_sets_with_identical_membership_collapse(tmp_path, tensor, layout):
    """The GO library holds many sets with the same genes, and two sets that differ in the genome
    can still name the same units. Either way they induce one grouping and so hash to one
    canonical key, which EC-01 allows only once."""
    context = context_of(tensor, layout)
    keys = list(context.unit_keys)
    lines = ["SET_A\tx\t" + "\t".join(keys[:20]),
             "SET_A_COPY\tx\t" + "\t".join(keys[:20]),
             "SET_A_PLUS\tx\t" + "\t".join([*keys[:20], "GENE_NOT_A_UNIT"]),
             "SET_B\tx\t" + "\t".join(keys[20:45])]
    path = tmp_path / "library.gmt"
    path.write_text("\n".join(lines), encoding="utf-8")
    sets = load_gmt(path)
    assert len(sets) == 3 and sets.duplicates == 1      # SET_A_COPY folded away at load
    found = GeneSetModule(sets).generate(context, PARAMS, Budget(max_seconds=10),
                                         np.random.default_rng(0))
    # SET_A_PLUS differs in the genome but names the same units, so it collapses here instead.
    assert sorted(p.label for p in found) == ["SET_A", "SET_B"]
    note = next(p.detail for p in found if p.label == "SET_A")
    assert "also named by 1 other set over these units" in note


def test_membership_is_read_off_an_index_not_scanned(tensor, layout):
    """The walk is over the sets' genes, not over the units, so a library whose symbols are
    absent costs nothing and one whose symbols are present is found exactly."""
    context = context_of(tensor, layout)
    keys = list(context.unit_keys)
    sets = GeneSets(source="x", names=("HIT", "MISS"),
                    members=(frozenset(k.upper() for k in keys[:30]),
                             frozenset({"NOT_A_UNIT_1", "NOT_A_UNIT_2", "NOT_A_UNIT_3",
                                        "NOT_A_UNIT_4", "NOT_A_UNIT_5"})))
    found = GeneSetModule(sets).generate(context, PARAMS, Budget(max_seconds=10),
                                         np.random.default_rng(0))
    assert [p.label for p in found] == ["HIT"]
    assert sorted(found[0].members.tolist()) == list(range(30))
