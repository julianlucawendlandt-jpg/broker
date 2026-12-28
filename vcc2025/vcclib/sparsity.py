"""The sparsity guard, in its own module so it costs nothing to depend on.

The matrix is about 1.9 billion non-zeros over 221 273 x 18 080. Dense in float32 that is
roughly 15 GiB, and in float64 twice that: a single accidental `.toarray()` in the wrong place
turns a working phase into one that dies, or worse, swaps for an hour and then dies.

`assert_sparse` is therefore called at the boundary of every function that takes a matrix, and
it names its caller so the one line that densified is identified rather than guessed at. Eight
modules do that, and most of them never open an HDF5 file; keeping the guard here rather than
in `adata` is what stops every one of them from needing h5py to import.

The one place densification is expected is inside the official scorer, which builds a dense
frame per pseudobulk call. That is its business and not something this project can change,
which is why the arena's size is a measured budget rather than an afterthought.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy import sparse

from .errors import DensificationError


def assert_sparse(matrix: Any, where: str) -> sparse.csr_matrix:
    """`matrix` as CSR, raising `DensificationError` if it is dense.

    Called at the boundary of every function that takes a matrix. The error names the caller,
    so the one line that densified is identified rather than guessed at.
    """
    if isinstance(matrix, np.ndarray) or not sparse.issparse(matrix):
        shape = getattr(matrix, "shape", "?")
        raise DensificationError(f"{where}: expected a sparse matrix, got "
                                 f"{type(matrix).__name__} of shape {shape}")
    return matrix.tocsr() if matrix.format != "csr" else matrix
