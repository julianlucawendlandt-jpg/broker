"""Layer 2: read the training h5ad without ever holding its count matrix dense.

The training matrix is 221k cells x 18k genes with about 1.9e9 non-zeros. Dense, that is
roughly 16 GB in float32 and 32 GB in float64; a single accidental `.toarray()` ends the run
and possibly the machine. Every function here either streams the matrix in row blocks or
reads a contiguous span of rows, and `assert_sparse` guards the boundaries.

Discovery goes through h5py rather than through AnnData. Phase 0's job is to *find out* what
the file contains — the encoding of `X`, the dtype, which `obs` columns exist — and asking the
library that normalises those things away is the wrong instrument. AnnData is used where it is
the right instrument: building the small in-memory objects the official scorer is handed.
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import h5py
import numpy as np
from scipy import sparse

from .errors import DataContractError
from .parallel import check_memory
from .sparsity import assert_sparse

#: Rows per block when streaming the matrix. 2048 rows of ~8.7k non-zeros each is about 140 MB
#: of float64 working memory, comfortably inside a worker's cap.
BLOCK_ROWS = 2048

#: How many non-zeros `MatrixSpec` samples to decide whether the values are integer counts.
#: The spec requires knowing this: thinning and pseudobulk need raw counts.
INTEGRALITY_SAMPLE = 2_000_000

#: Categories beyond this many are summarised by count rather than listed in the data report.
MAX_LISTED_CATEGORIES = 64


@dataclass(frozen=True)
class MatrixSpec:
    """What `X` actually is, as read from the file rather than assumed."""

    encoding: str
    shape: tuple[int, int]
    dtype: str
    nnz: int
    indices_dtype: str
    indptr_dtype: str
    sampled_nonzeros: int
    all_sampled_integral: bool
    sampled_min: float
    sampled_max: float

    @property
    def density(self) -> float:
        rows, cols = self.shape
        return self.nnz / (rows * cols) if rows and cols else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"encoding": self.encoding, "n_obs": self.shape[0], "n_vars": self.shape[1],
                "dtype": self.dtype, "nnz": self.nnz, "density": self.density,
                "indices_dtype": self.indices_dtype, "indptr_dtype": self.indptr_dtype,
                "sampled_nonzeros": self.sampled_nonzeros,
                "all_sampled_integral": self.all_sampled_integral,
                "sampled_min": self.sampled_min, "sampled_max": self.sampled_max}


@dataclass(frozen=True)
class ObsColumn:
    """One `obs` column: how it is encoded and what it holds."""

    name: str
    encoding: str
    dtype: str
    n_unique: int
    categories: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        listed = (list(self.categories) if len(self.categories) <= MAX_LISTED_CATEGORIES
                  else list(self.categories[:MAX_LISTED_CATEGORIES]))
        return {"name": self.name, "encoding": self.encoding, "dtype": self.dtype,
                "n_unique": self.n_unique, "categories": listed,
                "categories_truncated": len(self.categories) > MAX_LISTED_CATEGORIES}


@contextmanager
def open_h5ad(path: str | Path) -> Iterator[h5py.File]:
    """The file open for reading. Nothing is loaded; the handle is what is yielded."""
    handle = h5py.File(str(path), "r")
    try:
        yield handle
    finally:
        handle.close()


def matrix_spec(handle: h5py.File, key: str = "X") -> MatrixSpec:
    """What `handle[key]` is, including whether a sample of its values is integral."""
    node = handle[key]
    if isinstance(node, h5py.Dataset):
        raise DataContractError([f"{key} is a dense dataset of shape {node.shape}; this "
                                 "analysis requires a sparse matrix"])
    encoding = str(node.attrs.get("encoding-type", "unknown"))
    shape = tuple(int(v) for v in node.attrs["shape"])
    data, indices, indptr = node["data"], node["indices"], node["indptr"]
    sample = data[: min(int(data.shape[0]), INTEGRALITY_SAMPLE)]
    values = np.asarray(sample, dtype=np.float64)
    return MatrixSpec(encoding=encoding, shape=(shape[0], shape[1]), dtype=str(data.dtype),
                      nnz=int(data.shape[0]), indices_dtype=str(indices.dtype),
                      indptr_dtype=str(indptr.dtype), sampled_nonzeros=len(values),
                      all_sampled_integral=bool(np.all(values == np.round(values))),
                      sampled_min=float(values.min()) if len(values) else float("nan"),
                      sampled_max=float(values.max()) if len(values) else float("nan"))


def dataframe_columns(handle: h5py.File, key: str) -> list[str]:
    """The column names of an AnnData dataframe group, in the file's own order."""
    node = handle[key]
    order = node.attrs.get("column-order")
    if order is None:
        return sorted(k for k in node if k != node.attrs.get("_index", "_index"))
    return [c.decode() if isinstance(c, bytes) else str(c) for c in order]


def index_name(handle: h5py.File, key: str) -> str:
    """The name of a dataframe group's index column."""
    raw = handle[key].attrs.get("_index", "_index")
    return raw.decode() if isinstance(raw, bytes) else str(raw)


def read_strings(node: h5py.Dataset) -> np.ndarray:
    """A string dataset as a NumPy unicode array (h5py gives bytes for variable-length)."""
    values = node.asstr()[:] if h5py.check_string_dtype(node.dtype) else node[:]
    return np.asarray(values, dtype=object).astype(str)


def read_obs_column(handle: h5py.File, name: str, key: str = "obs") -> np.ndarray:
    """One `obs` column as a flat array; a categorical is expanded to its string values."""
    node = handle[key][name]
    if isinstance(node, h5py.Group):
        if str(node.attrs.get("encoding-type", "")) != "categorical":
            raise DataContractError([f"obs/{name} is a group this reader does not know: "
                                     f"{dict(node.attrs)}"])
        categories = read_strings(node["categories"])
        codes = np.asarray(node["codes"][:], dtype=np.int64)
        out = np.where(codes >= 0, categories[np.clip(codes, 0, None)], "")
        return np.asarray(out, dtype=str)
    return read_strings(node) if h5py.check_string_dtype(node.dtype) else np.asarray(node[:])


def describe_obs_column(handle: h5py.File, name: str, key: str = "obs") -> ObsColumn:
    """`name`'s encoding, dtype and distinct values, without holding the column twice."""
    node = handle[key][name]
    if isinstance(node, h5py.Group):
        categories = read_strings(node["categories"])
        return ObsColumn(name=name, encoding="categorical", dtype=str(node["codes"].dtype),
                         n_unique=len(categories), categories=tuple(categories))
    values = read_obs_column(handle, name, key)
    unique = np.unique(values)
    listed = tuple(str(v) for v in unique[:MAX_LISTED_CATEGORIES * 4])
    return ObsColumn(name=name, encoding="array", dtype=str(node.dtype),
                     n_unique=len(unique), categories=listed)


def var_names(handle: h5py.File) -> np.ndarray:
    """The measured gene identifiers, in the file's order (the scorer requires this order)."""
    return read_strings(handle["var"][index_name(handle, "var")])


def obs_names(handle: h5py.File) -> np.ndarray:
    """The cell barcodes, in the file's order."""
    return read_strings(handle["obs"][index_name(handle, "obs")])


def iter_row_blocks(handle: h5py.File, key: str = "X",
                    block_rows: int = BLOCK_ROWS) -> Iterator[tuple[int, sparse.csr_matrix]]:
    """(first row, block) over the whole matrix, in row order, as CSR blocks.

    The one pass Phase 0 needs: per-cell totals, genes detected and mitochondrial fraction all
    come from this, and nothing else reads the whole matrix.
    """
    node = handle[key]
    if str(node.attrs.get("encoding-type", "")) != "csr_matrix":
        raise DataContractError([f"{key} is {node.attrs.get('encoding-type')!r}; streaming by "
                                 "row block needs csr_matrix"])
    n_rows, n_cols = (int(v) for v in node.attrs["shape"])
    indptr = np.asarray(node["indptr"][:], dtype=np.int64)
    data, indices = node["data"], node["indices"]
    for start in range(0, n_rows, block_rows):
        stop = min(start + block_rows, n_rows)
        lo, hi = int(indptr[start]), int(indptr[stop])
        block = sparse.csr_matrix(
            (np.asarray(data[lo:hi], dtype=np.float32),
             np.asarray(indices[lo:hi], dtype=np.int32),
             indptr[start:stop + 1] - lo),
            shape=(stop - start, n_cols))
        check_memory("adata.iter_row_blocks")
        yield start, block


def read_rows(handle: h5py.File, rows: Sequence[int], key: str = "X") -> sparse.csr_matrix:
    """The given rows as a CSR matrix, in the order given.

    Rows are fetched as contiguous runs of the sorted row numbers, so reading a perturbation's
    cells from a file sorted by perturbation costs one read rather than one per cell.
    """
    node = handle[key]
    n_rows, n_cols = (int(v) for v in node.attrs["shape"])
    wanted = np.asarray(rows, dtype=np.int64)
    if wanted.size and (wanted.min() < 0 or wanted.max() >= n_rows):
        raise DataContractError([f"row index out of range for a matrix of {n_rows} rows"])
    if wanted.size == 0:
        return sparse.csr_matrix((0, n_cols), dtype=np.float32)
    indptr = np.asarray(node["indptr"][:], dtype=np.int64)
    order = np.argsort(wanted, kind="stable")
    ordered = wanted[order]
    pieces: list[sparse.csr_matrix] = []
    for first, last in _runs(ordered):
        lo, hi = int(indptr[first]), int(indptr[last + 1])
        pieces.append(sparse.csr_matrix(
            (np.asarray(node["data"][lo:hi], dtype=np.float32),
             np.asarray(node["indices"][lo:hi], dtype=np.int32),
             indptr[first:last + 2] - lo),
            shape=(last + 1 - first, n_cols)))
    stacked = sparse.vstack(pieces, format="csr") if len(pieces) > 1 else pieces[0]
    inverse = np.empty(len(order), dtype=np.int64)
    inverse[order] = np.arange(len(order))
    out = stacked[inverse]
    check_memory("adata.read_rows")
    return assert_sparse(out, "adata.read_rows")


def _runs(sorted_rows: np.ndarray) -> Iterator[tuple[int, int]]:
    """Contiguous runs [first, last] of an ascending, duplicate-free row index."""
    breaks = np.flatnonzero(np.diff(sorted_rows) != 1)
    starts = np.concatenate([[0], breaks + 1])
    stops = np.concatenate([breaks, [len(sorted_rows) - 1]])
    for a, b in zip(starts, stops, strict=True):
        yield int(sorted_rows[a]), int(sorted_rows[b])


def write_sorted(source: str | Path, destination: str | Path, permutation: np.ndarray,
                 block_rows: int = BLOCK_ROWS) -> Path:
    """Write a copy of `source` whose rows are `permutation`, streaming block by block.

    Phase 0 sorts the cells by (target gene, guide, batch) once; with the matrix stored in
    that order, a perturbation's cells are a contiguous span and every later phase reads them
    in one go instead of gathering scattered rows. The copy is written with h5py directly, one
    block of rows at a time, so peak memory is one block and not the 15 GB matrix.

    `var` and `uns` are copied verbatim; `obs` is written with its rows permuted.
    """
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(destination.name + ".tmp")
    permutation = np.asarray(permutation, dtype=np.int64)
    with open_h5ad(source) as src, h5py.File(str(tmp), "w") as dst:
        for name, value in src.attrs.items():
            dst.attrs[name] = value
        for group in ("var", "uns", "varm", "varp"):
            if group in src:
                src.copy(group, dst, name=group)
        _write_permuted_obs(src, dst, permutation)
        _write_permuted_x(src, dst, permutation, block_rows)
    tmp.replace(destination)
    return destination


def _write_permuted_obs(src: h5py.File, dst: h5py.File, permutation: np.ndarray) -> None:
    """`obs` with its rows permuted, keeping each column's encoding."""
    out = dst.create_group("obs")
    for name, value in src["obs"].attrs.items():
        out.attrs[name] = value
    for name in src["obs"]:
        node = src["obs"][name]
        if isinstance(node, h5py.Group):
            group = out.create_group(name)
            for key, value in node.attrs.items():
                group.attrs[key] = value
            node.copy("categories", group, name="categories")
            group.create_dataset("codes", data=np.asarray(node["codes"][:])[permutation])
        else:
            column = np.asarray(node[:])[permutation]
            out.create_dataset(name, data=column, dtype=node.dtype)
            for key, value in node.attrs.items():
                out[name].attrs[key] = value


def _write_permuted_x(src: h5py.File, dst: h5py.File, permutation: np.ndarray,
                      block_rows: int) -> None:
    """`X` with its rows permuted, appended block by block as CSR."""
    node = src["X"]
    n_rows, n_cols = (int(v) for v in node.attrs["shape"])
    if len(permutation) != n_rows:
        raise DataContractError([f"permutation has {len(permutation)} entries for "
                                 f"{n_rows} rows"])
    out = dst.create_group("X")
    for name, value in node.attrs.items():
        out.attrs[name] = value
    data = out.create_dataset("data", shape=(0,), maxshape=(None,),
                              dtype=node["data"].dtype, chunks=(1 << 20,))
    indices = out.create_dataset("indices", shape=(0,), maxshape=(None,),
                                 dtype=node["indices"].dtype, chunks=(1 << 20,))
    offsets = [0]
    with open_h5ad(src.filename) as reader:
        for start in range(0, n_rows, block_rows):
            rows = permutation[start:start + block_rows]
            block = read_rows(reader, rows)
            written = int(data.shape[0])
            data.resize((written + block.nnz,))
            indices.resize((written + block.nnz,))
            data[written:] = block.data
            indices[written:] = block.indices
            offsets.extend((np.asarray(block.indptr[1:], dtype=np.int64) + written).tolist())
            check_memory("adata.write_sorted")
    out.create_dataset("indptr", data=np.asarray(offsets, dtype=np.int64))
    out.attrs["shape"] = np.array([n_rows, n_cols], dtype=np.int64)
