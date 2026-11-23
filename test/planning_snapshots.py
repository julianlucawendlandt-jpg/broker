"""Snapshots of the analysis path taken before experiment planning v1 was added (planning spec
section 9, RG-02, RG-05, RG-06; DP-10; SV-06).

The files in `snapshots/planning/` were written once, by `python test/planning_snapshots.py`,
against the code before any planning module existed. They are not regenerated afterwards: a
test that compares against them fails when the analysis path changes, and that is the point.
"""
from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import os
import sys
import tempfile
from collections.abc import Mapping
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SNAPSHOTS = os.path.join(HERE, "snapshots", "planning")

# RG-02: the functions planning reuses; their signatures are frozen.
FROZEN = ("core.forecast.forecast", "core.forecast.information_matrix",
          "core.forecast.signal_from_plant", "core.forecast.gain_distribution",
          "core.forecast.power_from", "core.design.choose", "core.design.cost",
          "core.power.estimate", "core.simulate.simulate", "core.planner.run")


def plain(obj: Any) -> Any:
    """A JSON form of any core value that is equal for two values exactly when `values_equal`
    holds: floats by repr (NaN equal to NaN), arrays with dtype and shape, mappings as sorted
    pairs, dataclasses by type name and every compared field."""
    if obj is None or isinstance(obj, bool | str):
        return obj
    if isinstance(obj, int | np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        return {"float": repr(float(obj))}
    if isinstance(obj, np.ndarray):
        return {"dtype": obj.dtype.str, "shape": list(obj.shape),
                "values": [plain(v) for v in obj.ravel().tolist()]}
    if isinstance(obj, Mapping):
        items = [[plain(k), plain(v)] for k, v in obj.items()]
        return {"map": sorted(items, key=lambda kv: json.dumps(kv[0], sort_keys=True))}
    if isinstance(obj, frozenset | set):
        return {"set": sorted((plain(v) for v in obj), key=lambda v: json.dumps(v,
                                                                              sort_keys=True))}
    if isinstance(obj, list | tuple):
        return [plain(v) for v in obj]
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {"type": type(obj).__name__,
                "fields": {f.name: plain(getattr(obj, f.name))
                           for f in dataclasses.fields(obj) if f.compare}}
    raise TypeError(f"no snapshot form for a {type(obj).__name__}")


def _resolve(dotted: str) -> Any:
    module, name = dotted.rsplit(".", 1)
    return getattr(__import__(module, fromlist=[name]), name)


def signatures() -> dict[str, str]:
    return {name: str(inspect.signature(_resolve(name))) for name in FROZEN}


def fixture_datasets() -> dict[str, Any]:
    """The existing test datasets: Tiny and a small Synthetic (test/inputs.py)."""
    import inputs
    return {"tiny": inputs.tiny(), "synthetic": inputs.synthetic(U=100, N=100, beta=20.0)[0]}


def fixture_specs() -> dict[str, Any]:
    import inputs
    small = {"n_perm": 9, "n_boot": 20, "n_sim": 5, "depth_fractions": (1.0, 0.5)}
    return {"tiny": inputs.tiny_spec(**small, bin_widths=(1, 2)),
            "synthetic": inputs.spec(**small, bin_widths=(1, 4))}


def hashes() -> dict[str, str]:
    from core.types import AnalysisSpec
    return {"AnalysisSpec()": AnalysisSpec().content_hash,
            **{name: ds.content_hash for name, ds in fixture_datasets().items()}}


def digest(obj: Any) -> str:
    """SHA-256 of `plain(obj)`: equal digests mean `values_equal` values."""
    text = json.dumps(plain(obj), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def results() -> dict[str, dict[str, str]]:
    """Per fixture, `planner.run` with its spec: provenance and every outcome, as digests keyed
    "task/hypothesis", so a difference names its task."""
    from core import planner
    specs = fixture_specs()
    out = {}
    for name, ds in fixture_datasets().items():
        rs = planner.run(ds, specs[name])
        out[name] = {"provenance": digest(rs.provenance),
                     **{f"{t}/{h}": digest(o) for (t, h), o in rs.outcomes.items()}}
    return out


def run_tables_text() -> dict[str, str]:
    """{table: TSV text} of `export.run_tables` on the TinyRibo fixture (test/data_inputs.py),
    with every spec the adapter builds, run at small sample sizes."""
    import data_inputs
    from core import planner
    from data import assemble, export, manifest, specs
    from data.adapters import base
    with tempfile.TemporaryDirectory() as folder:
        m = manifest.load(data_inputs.tiny_ribo(folder))
        b = assemble.build(m)
    analysis = {**m.analysis, "n_perm": 9, "n_boot": 20, "n_sim": 5}
    built = specs.build(b.dataset, b.catalog, base.for_manifest(m).analysis_defaults, analysis)
    rs = [(specs.spec_id(s), planner.run(b.dataset, s)) for s in built]
    tables = export.run_tables(rs, m.dataset_id, b.qc)
    return {name: export.tsv_text(name, rows) for name, rows in tables.items()}


def export_schemas() -> dict[str, Any]:
    from data import export
    return {"SCHEMAS": {k: list(v) for k, v in export.SCHEMAS.items()},
            "HEADERS": {k: list(v) for k, v in export.HEADERS.items()}}


def api_paths() -> dict[str, str]:
    """Every path of the OpenAPI schema as canonical JSON text."""
    from service.app import create_app
    paths = create_app().openapi()["paths"]
    return {p: json.dumps(op, sort_keys=True, ensure_ascii=False) for p, op in paths.items()}


CAPTURES = {"signatures": signatures, "hashes": hashes, "results": results,
            "run_tables": run_tables_text, "export_schemas": export_schemas,
            "api_paths": api_paths}


def load(name: str) -> Any:
    with open(os.path.join(SNAPSHOTS, f"{name}.json"), encoding="utf-8") as fh:
        return json.load(fh)


def capture(names: tuple[str, ...] = tuple(CAPTURES)) -> None:
    os.makedirs(SNAPSHOTS, exist_ok=True)
    for name in names:
        with open(os.path.join(SNAPSHOTS, f"{name}.json"), "w", encoding="utf-8",
                  newline="\n") as fh:
            json.dump(CAPTURES[name](), fh, indent=1, sort_keys=True, ensure_ascii=False)
            fh.write("\n")


if __name__ == "__main__":
    sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "src")]
    capture(tuple(sys.argv[1:]) or tuple(CAPTURES))
    print(f"wrote {SNAPSHOTS}")
