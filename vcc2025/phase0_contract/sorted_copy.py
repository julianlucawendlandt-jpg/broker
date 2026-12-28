"""Write the row-permuted copy of the matrix that the later phases read.

    python -m phase0_contract.sorted_copy --input train.h5ad --index out/phase0/cell_index.npz \
        --out out/phase0/sorted.h5ad

Phase 0 sorts the cells by (target gene, guide, batch) and persists that order. With the matrix
stored in it, a perturbation's cells are one contiguous span and an arena side is read as a
handful of large reads; read from the file as distributed, the same side is tens of thousands of
scattered single-row reads, because a perturbation's cells are spread over all 48 batches.

What that buys, measured rather than assumed: the gain is in the *peak memory* and the size of
the reads, not in wall time. On this dataset an arena call at rung 100 took 200 s reading the
file as distributed and 197 s reading the sorted copy — the scorer's own differential expression
dominates the wall time at every rung measured, and the number of threads it is given matters
far more than the layout it reads from. The copy earns its disk because a large rung built from
scattered rows hits the per-worker memory cap while the same rung built from contiguous spans
does not.

This is split out of `phase0_contract.run` so the copy can be written, or rewritten, without
re-running the two streaming passes. It writes block by block, so peak memory is one block and
not the 15 GB matrix, and it is idempotent: the same input and the same index give the same
file.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from vcclib.adata import BLOCK_ROWS, write_sorted
from vcclib.errors import VccError
from vcclib.index import CellIndex
from vcclib.manifest import Manifest


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="phase0_contract.sorted_copy", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True, help="the h5ad as distributed")
    parser.add_argument("--index", type=Path, required=True, help="phase 0's cell_index.npz")
    parser.add_argument("--out", type=Path, required=True, help="the copy to write")
    parser.add_argument("--block-rows", type=int, default=BLOCK_ROWS)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    started = time.time()
    index = CellIndex.load(args.index)
    if not args.quiet:
        print(f"permuting {index.n_cells} rows into {args.out} ...", flush=True)
    record = Manifest.start("phase0_sorted_copy", 0, {"input": args.input, "index": args.index,
                                                      "out": args.out,
                                                      "block_rows": args.block_rows})
    with record.timed("write_sorted"):
        path = write_sorted(args.input, args.out, index.permutation,
                            block_rows=args.block_rows)
    record.add_input("cell_index", args.index)
    record.outputs["sorted.h5ad"] = {"path": str(path), "bytes": path.stat().st_size,
                                     "sha256": None}
    record.note("the copy is not checksummed: its provenance is the input's checksum plus the "
                "permutation in cell_index.npz, both recorded in phase 0's manifest")
    record.write(args.out.parent / "manifest_sorted_copy.json")
    if not args.quiet:
        print(f"wrote {path} ({path.stat().st_size / 2 ** 30:.1f} GiB) in "
              f"{time.time() - started:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VccError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(2)
