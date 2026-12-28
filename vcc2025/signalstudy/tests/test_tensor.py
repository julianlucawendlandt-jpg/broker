"""The tensor, the seed path it reuses from Phase 1, and the two mappings built on it."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import sparse

from signalstudy import inputs
from signalstudy import tensor as tn
from vcclib.errors import DataContractError


def test_split_path_matches_phase1():
    """Pinned: Phase 1 draws a perturbation's split from
    `root(seed).then(phase=..., scheme=...).then(rep=...).then(pert=...)`, and the tensor's two
    replicates are only Phase 1's halves if this path is the same one."""
    path = tn.split_path(20251218, "TMSB4X", replicate=0)
    assert path.text == "phase1/scheme=cells/rep=0/pert=TMSB4X"
    assert path.root_seed == 20251218
    assert tn.split_path(20251218, "TMSB4X", replicate=3).text.endswith("rep=3/pert=TMSB4X")


def test_the_seed_path_is_phase1_s_own_construction():
    """Built the same way Phase 1 builds it, from the same primitives, as a cross-check that the
    two studies have not drifted apart."""
    from vcclib.seeds import SeedPath
    expected = (SeedPath.root(20251218).then(phase="phase1", scheme="cells")
                .then(rep=0).then(pert="SOX2"))
    assert tn.split_path(20251218, "SOX2").keys == expected.keys


def test_a_tensor_round_trips(tmp_path, tensor):
    path = tensor.save(tmp_path / "t.npz")
    back = tn.CountsTensor.load(path)
    assert back.digest == tensor.digest
    assert back.unit_keys == tensor.unit_keys
    assert np.array_equal(back.counts, tensor.counts)


def test_the_digest_follows_the_counts(tensor):
    bumped = np.array(tensor.counts)
    bumped[1, 2, 3] += 1
    other = tn.CountsTensor(counts=bumped, unit_keys=tensor.unit_keys,
                            bin_names=tensor.bin_names)
    assert other.digest != tensor.digest


def test_a_mis_shaped_tensor_is_refused(tensor):
    with pytest.raises(DataContractError):
        tn.CountsTensor(counts=tensor.counts[:, :-1, :], unit_keys=tensor.unit_keys,
                        bin_names=tensor.bin_names)


def test_basal_statistics_round_trip(tmp_path, basal):
    path = basal.save(tmp_path / "b.npz")
    back = tn.BasalStats.load(path)
    assert back.n_cells == basal.n_cells
    assert back.target_sum == basal.target_sum
    assert back.of(str(basal.gene_names[4])) == basal.of(str(basal.gene_names[4]))
    assert all(np.isnan(v) for v in back.of("NOT_A_GENE"))


def test_a_normalised_matrix_is_refused():
    """The objective is multinomial over reads, so a log-normalised matrix would produce a
    number that looks like a gain and means nothing."""
    whole = sparse.csr_matrix(np.array([[1.0, 2.0], [3.0, 0.0]]))
    assert list(tn._column_sums(whole, "test")) == [4, 2]
    logged = sparse.csr_matrix(np.array([[0.693, 1.1], [1.38, 0.0]]))
    with pytest.raises(DataContractError, match="not raw integer counts"):
        tn._column_sums(logged, "test")


def test_the_transposed_mapping_reuses_the_same_reads(tensor, basal):
    found = inputs.genes(tensor, basal, min_reads=1)
    assert found.mapping == "genes"
    assert found.tensor.counts.sum() == tensor.counts.sum()
    assert len(found.tensor.unit_keys) == len(tensor.bin_names)
    assert found.tensor.bin_names == tensor.unit_keys
    assert set(found.values) == {a.name for a in found.declared}
    assert list(found.tensor.unit_keys) == sorted(found.tensor.unit_keys)


def test_the_transposed_mapping_drops_thin_genes(tensor, basal):
    found = inputs.genes(tensor, basal, min_reads=10 ** 9)
    assert found.tensor.unit_keys == ()
    assert "hold fewer than" in found.notes[0]
