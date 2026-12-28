"""Merge the challenge's splits into one dataset.

    python -m signalstudy.merge --input train.h5ad --input test.h5ad \
        --input validation.h5ad --out merged.h5ad

The three released files hold disjoint *perturbations* but **the same control pool**: all 38,176
`non-targeting` cells carry identical barcodes in every file. Concatenating naively would count
them three times, which would bend the pooled gene profile every pair-level gain is measured
against, and would triple the weight of the controls in the basal statistics and in the
co-expression matrix.

So rows are de-duplicated by barcode, first file wins, and the run reports what it dropped and
from which perturbation - if anything but the control pool is ever dropped, that is a finding
about the data and it will show in the log rather than disappear.

The matrix is never held in memory. Each input is read in row blocks and appended to a growing
CSR, which for the three splits together is about 4.2 billion non-zeros.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import h5py
import numpy as np

from vcclib.errors import DataContractError

from .errors import SignalError

#: HDF5 variable-length string type, for the index columns and the column order.
_VLEN = h5py.special_dtype(vlen=str)

#: Rows read from an input at a time.
BLOCK = 8192

#: obs columns the merged file must carry, because Phase 0 requires them.
REQUIRED = ("target_gene", "guide_id", "batch")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="merge VCC splits into one h5ad")
    p.add_argument("--input", action="append", required=True,
                   help="an input .h5ad; repeat, first wins on duplicate barcodes")
    p.add_argument("--out", required=True)
    p.add_argument("--block", type=int, default=BLOCK)
    p.add_argument("--quiet", action="store_true")
    return p


def ragged_gather(starts: np.ndarray, lengths: np.ndarray) -> np.ndarray:
    """Indices of the runs `[starts[i], starts[i] + lengths[i])`, concatenated.

    The row-by-row alternative is a Python loop over 415,000 rows; this is the same thing in one
    cumulative sum.
    """
    starts = np.asarray(starts, dtype=np.int64)
    lengths = np.asarray(lengths, dtype=np.int64)
    keep = lengths > 0
    starts, lengths = starts[keep], lengths[keep]
    total = int(lengths.sum())
    if total == 0:
        return np.empty(0, dtype=np.int64)
    out = np.ones(total, dtype=np.int64)
    out[0] = starts[0]
    if len(starts) > 1:
        ends = np.cumsum(lengths)[:-1]
        out[ends] = starts[1:] - (starts[:-1] + lengths[:-1]) + 1
    return np.cumsum(out)


def _categorical(node: h5py.Group) -> np.ndarray:
    if str(node.attrs.get("encoding-type", "")) == "categorical":
        categories = np.asarray([c.decode() if isinstance(c, bytes) else str(c)
                                 for c in node["categories"][:]], dtype=object)
        codes = np.asarray(node["codes"][:], dtype=np.int64)
        return np.where(codes >= 0, categories[np.clip(codes, 0, None)], "")
    return np.asarray([v.decode() if isinstance(v, bytes) else str(v) for v in node[:]],
                      dtype=object)


def _strings(node: h5py.Dataset) -> np.ndarray:
    return np.asarray([v.decode() if isinstance(v, bytes) else str(v) for v in node[:]],
                      dtype=object)


def _write_categorical(group: h5py.Group, name: str, values: np.ndarray) -> None:
    categories, codes = np.unique(values.astype(str), return_inverse=True)
    node = group.create_group(name)
    node.attrs["encoding-type"] = "categorical"
    node.attrs["encoding-version"] = "0.2.0"
    node.attrs["ordered"] = False
    node.create_dataset("categories", data=np.asarray(categories, dtype=object),
                        dtype=_VLEN)
    node.create_dataset("codes", data=codes.astype(np.int32))


def plan(paths: Sequence[str | Path], say: Callable[[str], None]) -> dict[str, object]:
    """Which rows of which file survive de-duplication, and the shared gene axis."""
    genes: np.ndarray | None = None
    seen: set[str] = set()
    kept: list[np.ndarray] = []
    obs: dict[str, list[np.ndarray]] = {name: [] for name in (*REQUIRED, "_barcode")}
    dropped: list[dict[str, object]] = []
    for path in paths:
        with h5py.File(str(path), "r") as f:
            var_index = f["var"].attrs.get("_index", "_index")
            mine = _strings(f["var"][var_index])
            if genes is None:
                genes = mine
            elif not np.array_equal(genes, mine):
                raise DataContractError([
                    f"{path}: var index differs from the first input "
                    f"({len(mine)} genes against {len(genes)}); the splits cannot be "
                    "concatenated without realigning columns"])
            obs_index = f["obs"].attrs.get("_index", "_index")
            barcodes = _strings(f["obs"][obs_index])
            columns = {name: _categorical(f["obs"][name]) for name in REQUIRED}
            fresh = np.array([b not in seen for b in barcodes])
            seen.update(barcodes[fresh].tolist())
            kept.append(np.flatnonzero(fresh))
            for name in REQUIRED:
                obs[name].append(columns[name][fresh])
            obs["_barcode"].append(barcodes[fresh])
            gone = np.flatnonzero(~fresh)
            counts: dict[str, int] = {}
            for target in columns["target_gene"][gone]:
                counts[str(target)] = counts.get(str(target), 0) + 1
            dropped.append({"input": str(path), "n_rows": len(barcodes),
                            "n_kept": int(fresh.sum()), "n_dropped": len(gone),
                            "dropped_by_target": counts})
            say(f"  {Path(path).name}: {len(barcodes):,} cells, keeping {int(fresh.sum()):,}, "
                f"dropping {len(gone):,} already seen"
                + (f" ({', '.join(f'{k} x{v}' for k, v in sorted(counts.items())[:3])})"
                   if counts else ""))
    assert genes is not None
    return {"genes": genes, "kept": kept,
            "obs": {name: np.concatenate(parts) if parts else np.array([], dtype=object)
                    for name, parts in obs.items()},
            "dropped": dropped}


def write(paths: Sequence[str | Path], out: str | Path, chosen: dict[str, object],
          block: int, say: Callable[[str], None]) -> dict[str, object]:
    """Stream every kept row into one CSR matrix."""
    genes = chosen["genes"]                                  # type: ignore[index]
    kept = chosen["kept"]                                    # type: ignore[index]
    obs = chosen["obs"]                                      # type: ignore[index]
    n_obs = int(sum(len(rows) for rows in kept))
    n_var = len(genes)
    with h5py.File(str(out), "w") as g:
        g.attrs["encoding-type"] = "anndata"
        g.attrs["encoding-version"] = "0.1.0"
        x = g.create_group("X")
        x.attrs["encoding-type"] = "csr_matrix"
        x.attrs["encoding-version"] = "0.1.0"
        x.attrs["shape"] = np.array([n_obs, n_var], dtype=np.int64)
        data = x.create_dataset("data", shape=(0,), maxshape=(None,), dtype=np.float32,
                                chunks=(1 << 20,), compression=None)
        indices = x.create_dataset("indices", shape=(0,), maxshape=(None,), dtype=np.int32,
                                   chunks=(1 << 20,), compression=None)
        written = 0
        lengths: list[np.ndarray] = []
        started = time.monotonic()
        for path, rows in zip(paths, kept, strict=True):
            if not len(rows):
                continue
            with h5py.File(str(path), "r") as f:
                source = f["X"]
                indptr = source["indptr"][:]
                for start in range(0, len(rows), block):
                    chunk = rows[start:start + block]
                    lo, hi = int(indptr[chunk[0]]), int(indptr[chunk[-1] + 1])
                    local_d = source["data"][lo:hi]
                    local_j = source["indices"][lo:hi]
                    gather = ragged_gather(indptr[chunk] - lo,
                                           indptr[chunk + 1] - indptr[chunk])
                    data.resize((written + len(gather),))
                    indices.resize((written + len(gather),))
                    data[written:] = local_d[gather]
                    indices[written:] = local_j[gather]
                    written += len(gather)
                    lengths.append(indptr[chunk + 1] - indptr[chunk])
                    say(f"     {Path(path).name}: {min(start + block, len(rows)):,}/"
                        f"{len(rows):,} rows, {written:,} non-zeros, "
                        f"{time.monotonic() - started:.0f} s")
        rows_per_cell = (np.concatenate(lengths) if lengths
                         else np.empty(0, dtype=np.int64))
        x.create_dataset("indptr", data=np.concatenate(
            [[0], np.cumsum(rows_per_cell)]).astype(np.int64))
        obs_group = g.create_group("obs")
        obs_group.attrs["encoding-type"] = "dataframe"
        obs_group.attrs["encoding-version"] = "0.2.0"
        obs_group.attrs["_index"] = "_index"
        obs_group.attrs["column-order"] = np.asarray(REQUIRED, dtype=_VLEN)
        obs_group.create_dataset("_index", data=np.asarray(obs["_barcode"], dtype=object),
                                 dtype=_VLEN)
        for name in REQUIRED:
            _write_categorical(obs_group, name, obs[name])
        var_group = g.create_group("var")
        var_group.attrs["encoding-type"] = "dataframe"
        var_group.attrs["encoding-version"] = "0.2.0"
        var_group.attrs["_index"] = "_index"
        var_group.attrs["column-order"] = np.asarray([], dtype=_VLEN)
        var_group.create_dataset("_index", data=np.asarray(genes, dtype=object),
                                 dtype=_VLEN)
    return {"n_obs": n_obs, "n_var": n_var, "nnz": written}


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    say = (lambda _: None) if args.quiet else (lambda text: print(text, flush=True))
    for path in args.input:
        if not Path(path).exists():
            raise SignalError(f"{path}: no such file")
    say(f"1/2  planning the merge of {len(args.input)} inputs ...")
    chosen = plan(args.input, say)
    say("2/2  streaming the matrix ...")
    shape = write(args.input, args.out, chosen, int(args.block), say)
    report = {"inputs": chosen["dropped"], **shape, "out": str(args.out)}
    Path(str(args.out) + ".json").write_text(json.dumps(report, indent=2, sort_keys=True),
                                             encoding="utf-8")
    targets = np.unique(chosen["obs"]["target_gene"].astype(str))      # type: ignore[index]
    say(f"done: {shape['n_obs']:,} cells x {shape['n_var']:,} genes, {shape['nnz']:,} non-zeros, "
        f"{len(targets)} perturbations -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
