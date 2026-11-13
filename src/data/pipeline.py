"""Layer 6: manifest -> build -> specs -> core.planner.run -> tables and run record.

The only module that calls the core's analysis, and only through `core.planner.run`.

    python -m data.pipeline MANIFEST --out DIR [--cache DIR] [--overwrite]

Exit 0 on success, 2 for invalid input (DataError, or the core's InvalidSpec / InvalidDataset).
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from core import planner
from core.types import InvalidDataset, InvalidSpec

from . import export, manifest, qc, specs, store
from .adapters import base
from .contracts import DataError, RunReport


def run(manifest_path: str, out_dir: str, cache_dir: str | None = None,
        overwrite: bool = False) -> RunReport:
    """Analyse one dataset and write every table (all specs concatenated) and run.json.
    DataError before any work if out_dir holds files and overwrite is False."""
    if os.path.isdir(out_dir) and os.listdir(out_dir) and not overwrite:
        raise DataError(f"output folder {out_dir} is not empty (pass overwrite to replace)")
    m = manifest.load(manifest_path)
    result, hit = store.cached_build(m, cache_dir)
    adapter = base.get(m.adapter)
    built = specs.build(result.dataset, result.catalog, adapter.analysis_defaults, m.analysis)
    tables: dict[str, list] = {name: [] for name in export.SCHEMAS}
    results = []
    for spec in built:
        rs = planner.run(result.dataset, spec)
        results.append(rs)
        for name, rows in export.tables(rs, m.dataset_id, specs.spec_id(spec)).items():
            tables[name] += rows
    tables.update(qc.tables(result.qc, m.dataset_id))
    paths = {os.path.basename(p)[:-4]: p for p in export.write(tables, out_dir)}
    paths["run"] = export.write_run_record(out_dir, m, result, built, results, build_hit=hit)
    return RunReport(dataset_id=m.dataset_id, build_hit=hit,
                     spec_ids=tuple(specs.spec_id(s) for s in built), paths=paths)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data.pipeline",
                                     description="Run the recoverability analysis on a dataset.")
    parser.add_argument("manifest")
    parser.add_argument("--out", required=True)
    parser.add_argument("--cache", default=None)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = run(args.manifest, args.out, args.cache, args.overwrite)
    except (DataError, InvalidSpec, InvalidDataset) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    for name in sorted(report.paths):
        print(report.paths[name])
    return 0


if __name__ == "__main__":
    sys.exit(main())
