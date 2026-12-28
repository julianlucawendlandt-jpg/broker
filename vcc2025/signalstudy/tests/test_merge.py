"""Merging the splits.

The part worth testing hardest is `ragged_gather`: it rebuilds the non-zero positions of a
selected set of rows, and an off-by-one there would not crash, it would silently shift every
gene's counts into the wrong column.
"""
from __future__ import annotations

import h5py
import numpy as np
import pytest
from scipy import sparse

from signalstudy.merge import plan, ragged_gather, write
from vcclib.errors import DataContractError

GENES = ["A", "B", "C", "D"]


def _h5ad(path, barcodes, targets, matrix, genes=GENES) -> object:
    with h5py.File(path, "w") as f:
        f.attrs["encoding-type"] = "anndata"
        csr = sparse.csr_matrix(np.asarray(matrix, dtype=np.float32))
        x = f.create_group("X")
        x.attrs["encoding-type"] = "csr_matrix"
        x.attrs["shape"] = np.array(csr.shape, dtype=np.int64)
        x.create_dataset("data", data=csr.data.astype(np.float32))
        x.create_dataset("indices", data=csr.indices.astype(np.int32))
        x.create_dataset("indptr", data=csr.indptr.astype(np.int64))
        vlen = h5py.special_dtype(vlen=str)
        for key, index, cols in (("obs", barcodes, {"target_gene": targets,
                                                    "guide_id": [f"{t}_g" for t in targets],
                                                    "batch": ["b1"] * len(targets)}),
                                 ("var", genes, {})):
            group = f.create_group(key)
            group.attrs["_index"] = "_index"
            group.create_dataset("_index", data=np.asarray(index, dtype=object), dtype=vlen)
            for name, values in cols.items():
                node = group.create_group(name)
                node.attrs["encoding-type"] = "categorical"
                cats, codes = np.unique(np.asarray(values, dtype=str), return_inverse=True)
                node.create_dataset("categories", data=np.asarray(cats, dtype=object), dtype=vlen)
                node.create_dataset("codes", data=codes.astype(np.int32))
    return path


@pytest.mark.parametrize("starts,lengths", [
    ([0, 5, 9], [3, 2, 4]),
    ([2], [0]),
    ([0, 1], [0, 3]),
    ([7, 0], [1, 1]),
])
def test_ragged_gather_matches_the_obvious_loop(starts, lengths):
    runs = [np.arange(s, s + n) for s, n in zip(starts, lengths, strict=True) if n]
    expected = np.concatenate(runs or [np.empty(0, dtype=np.int64)])
    assert ragged_gather(np.array(starts), np.array(lengths)).tolist() == expected.tolist()


def test_ragged_gather_on_nothing():
    assert ragged_gather(np.array([], dtype=np.int64), np.array([], dtype=np.int64)).size == 0


def test_the_shared_control_pool_is_kept_once(tmp_path):
    """The reason this module exists: the same controls ship in every split."""
    shared = ["ctrl1", "ctrl2"]
    a = _h5ad(tmp_path / "a.h5ad", [*shared, "p1"], ["non-targeting", "non-targeting", "G1"],
              [[1, 0, 0, 0], [0, 2, 0, 0], [0, 0, 3, 0]])
    b = _h5ad(tmp_path / "b.h5ad", [*shared, "p2"], ["non-targeting", "non-targeting", "G2"],
              [[1, 0, 0, 0], [0, 2, 0, 0], [0, 0, 0, 4]])
    chosen = plan([a, b], lambda _: None)
    assert [len(r) for r in chosen["kept"]] == [3, 1]
    assert chosen["dropped"][1]["n_dropped"] == 2
    assert chosen["dropped"][1]["dropped_by_target"] == {"non-targeting": 2}
    assert chosen["obs"]["target_gene"].tolist() == ["non-targeting", "non-targeting", "G1", "G2"]


def test_the_merged_matrix_holds_the_right_counts(tmp_path):
    a = _h5ad(tmp_path / "a.h5ad", ["c1", "p1"], ["non-targeting", "G1"],
              [[1, 0, 2, 0], [0, 3, 0, 0]])
    b = _h5ad(tmp_path / "b.h5ad", ["c1", "p2"], ["non-targeting", "G2"],
              [[1, 0, 2, 0], [0, 0, 0, 5]])
    out = tmp_path / "merged.h5ad"
    chosen = plan([a, b], lambda _: None)
    shape = write([a, b], out, chosen, 1, lambda _: None)
    assert (shape["n_obs"], shape["n_var"]) == (3, 4)
    with h5py.File(out, "r") as f:
        m = sparse.csr_matrix((f["X"]["data"][:], f["X"]["indices"][:], f["X"]["indptr"][:]),
                              shape=tuple(f["X"].attrs["shape"])).toarray()
        assert m.tolist() == [[1, 0, 2, 0], [0, 3, 0, 0], [0, 0, 0, 5]]
        assert [x.decode() for x in f["var"]["_index"][:]] == GENES
        assert [x.decode() for x in f["obs"]["_index"][:]] == ["c1", "p1", "p2"]


def test_a_different_gene_axis_is_refused(tmp_path):
    a = _h5ad(tmp_path / "a.h5ad", ["c1"], ["non-targeting"], [[1, 0, 0, 0]])
    b = _h5ad(tmp_path / "b.h5ad", ["p1"], ["G1"], [[1, 0, 0]], genes=["A", "B", "C"])
    with pytest.raises(DataContractError, match="var index differs"):
        plan([a, b], lambda _: None)


def test_blocking_does_not_change_the_result(tmp_path):
    rng = np.random.default_rng(0)
    dense = (rng.random((11, 4)) < 0.5) * rng.integers(1, 9, (11, 4))
    a = _h5ad(tmp_path / "a.h5ad", [f"c{i}" for i in range(11)],
              ["non-targeting"] * 2 + [f"G{i}" for i in range(9)], dense)
    seen = []
    for block in (1, 3, 100):
        out = tmp_path / f"m{block}.h5ad"
        write([a], out, plan([a], lambda _: None), block, lambda _: None)
        with h5py.File(out, "r") as f:
            seen.append(sparse.csr_matrix(
                (f["X"]["data"][:], f["X"]["indices"][:], f["X"]["indptr"][:]),
                shape=tuple(f["X"].attrs["shape"])).toarray().tolist())
    assert seen[0] == seen[1] == seen[2] == dense.tolist()


def test_the_control_pool_is_never_an_eligible_unit(tmp_path):
    """Phase 0 counts the controls as a perturbation and Phase 1 does not. The pooled profile
    across units is the baseline every gain is measured against, so letting the control pool in
    as a unit would put the reference inside the thing it references."""
    import json as _json

    from signalstudy.run import _control_label, _phase1
    (tmp_path / "data_report.json").write_text(_json.dumps({"control_label": "non-targeting"}),
                                               encoding="utf-8")
    header = ("target_gene\tn_cells\tn_guides\tn_batches\tmedian_total_umi\tmean_total_umi\t"
              "median_genes_detected\tmedian_mito_fraction\ttarget_measured\t"
              "knockdown_log2_fold_change\tbasal_expression\teffect_l2\tn_cells_ge_min\n")
    rows = "".join(f"{g}\t500\t2\t4\t5\t5\t5\t0.1\ttrue\t-2.0\t1.0\t1.0\t{ok}\n"
                   for g, ok in (("SOX2", "true"), ("MYC", "true"), ("non-targeting", "true"),
                                 ("TINY", "false")))
    (tmp_path / "perturbations.tsv").write_text(header + rows, encoding="utf-8")
    assert _control_label(tmp_path) == "non-targeting"

    class Args:
        phase0 = str(tmp_path)
        phase1 = ""
        root_seed = 20251218
    seed, eligible = _phase1(Args(), lambda _: None)
    assert seed == 20251218
    assert eligible == ["MYC", "SOX2"]          # no control, and TINY is below the cell floor
