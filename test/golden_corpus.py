"""The golden corpus of the separation spec (section 10.1): outputs recorded before phase 1 and
compared after every phase (test_golden.py).

    python test/golden_corpus.py [TARGET [CASE ...]]
        write TARGET/<case>.json (default test/golden/, every case) from the current code;
        the case "stepdiscovery" is the patterns file. Cases are independent: run several
        processes for several cases.

For every case: the dataset content hash, the QC report, the catalog (with each plant's output
at delta 0.5), the spec ids for an empty [analysis], every table file and run.json of
`pipeline.run`, and, for the workflow fixture, the patterns file of step discovery
(seed 0, share 0.3).

Cases: the conformance fixtures of the built-in adapters, and the fixture of every published
adapter of the repository's adapter_store (one without and one with applied discovery), served
from a temporary copy of it.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GOLDEN = os.path.join(HERE, "golden")
STORE = os.path.join(ROOT, "adapter_store")
STORED = ("mpra_polysome_stored", "mpra_polysome_discovered")
BUILTIN = ("ribo", "mpra_polysome", "workflow_runs")


def _jsonable(x: Any) -> Any:
    if isinstance(x, np.ndarray):
        return [_jsonable(v) for v in x.tolist()]
    if isinstance(x, Mapping):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_jsonable(v) for v in x]
    if isinstance(x, float):
        return x if np.isfinite(x) else repr(x)
    if isinstance(x, np.generic):
        return _jsonable(x.item())
    return x


@contextlib.contextmanager
def stored_home() -> Iterator[str]:
    """A temporary copy of the published adapters, served as the adapter store."""
    from data.adapters import base
    with tempfile.TemporaryDirectory() as tmp:
        home = os.path.join(tmp, "adapter_store")
        os.makedirs(home)
        for name in STORED:
            shutil.copytree(os.path.join(STORE, name), os.path.join(home, name))
        before = dict(base._store)
        base.use_store(home, before.get("hooks"))
        try:
            yield home
        finally:
            base.use_store(before.get("home"), before.get("hooks"))


def fixture(name: str, folder: str) -> str:
    """The manifest path of the fixture of adapter `name`, written into `folder`."""
    from data.adapters import base, mpra, ribo, workflow
    builtin = {"ribo": ribo, "mpra_polysome": mpra, "workflow_runs": workflow}
    if name in builtin:
        return builtin[name].conformance_fixture(folder)
    return base.get(name).conformance_fixture(folder)


def catalog_record(build: Any) -> list[dict]:
    ds = build.dataset
    return [{"name": h.name, "components": list(h.components), "stratum": h.stratum,
             "extra_baseline": list(h.extra_baseline), "description": h.description,
             "plant": None if h.plant is None else _jsonable(
                 {c: np.asarray(v) for c, v in h.plant(ds, 0.5).items()})}
            for h in build.catalog]


def defaults_of(build: Any, manifest: Any) -> dict:
    """The merged analysis defaults of a build (before phase 1: the adapter's)."""
    try:
        from data import materialize
        from data.features import base as fbase
    except ImportError:
        from data.adapters import base
        return dict(base.for_manifest(manifest).analysis_defaults)
    from data.adapters import base
    spec = fbase.get(*build.features) if build.features else fbase.default_for(
        base.for_manifest(manifest))
    return materialize.defaults(base.for_manifest(manifest), spec)


def case(name: str, work: str) -> dict:
    from data import assemble, manifest, pipeline, specs, store
    path = fixture(name, os.path.join(work, "fixture"))
    m = manifest.load(path)
    b = assemble.build(m)
    built = specs.build(b.dataset, b.catalog, defaults_of(b, m), m.analysis)
    out_dir = os.path.join(work, "run")
    report = pipeline.run(path, out_dir)
    tables = {}
    for table, p in sorted(report.paths.items()):
        with open(p, encoding="utf-8") as fh:
            text = fh.read()
        tables[table] = json.loads(text) if table == "run" else text
    return {"content_hash": b.dataset.content_hash, "qc": store._qc_json(b.qc),
            "catalog": catalog_record(b), "spec_ids": [specs.spec_id(s) for s in built],
            "provenance": _jsonable(dict(b.dataset.provenance)), "tables": tables,
            "units": [[u.id, u.group, u.length, u.anchor] for u in b.dataset.units]}


def patterns(work: str) -> dict:
    """Step discovery on the workflow fixture, seed 0, share 0.3."""
    from data import stepdiscovery
    from data.adapters import workflow
    path = os.path.join(work, "runs.jsonl")
    os.makedirs(work, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in workflow.fixture_runs()))
    runs = workflow.load_runs([(path, "runs.jsonl")])
    spec = stepdiscovery.StepDiscoverySpec(seed=0, share=0.3)
    if hasattr(stepdiscovery, "find"):          # from phase 3: find, then the learned set
        return stepdiscovery.find(runs, (), spec)
    return stepdiscovery.discover(runs, spec)


def patterns_view(doc: dict) -> dict:
    """What must stay the same of a step-discovery result: each pattern's name, strand,
    artifact, module, score and support, the strands' records, the discovery cases and the
    versions. Takes a patterns file, or the learned_set.json of a learned set (from phase 3)."""
    if doc.get("format", "").startswith("learned-set"):
        scorer = doc["scorer"]
        return {"patterns": [{k: f[k] for k in ("name", "strand", "artifact", "module", "score",
                                                "support")} for f in doc["features"]],
                "strands": scorer["strands"], "versions": sorted(scorer["versions"]),
                "discovery_cases": sorted(doc["consumed"])}
    return {"patterns": [{k: p[k] for k in ("name", "strand", "artifact", "module", "score",
                                            "support")} for p in doc["patterns"]],
            "strands": doc["strands"], "versions": sorted(doc["versions"]),
            "discovery_cases": sorted(doc["discovery_cases"])}


CASES = (*BUILTIN, *STORED, "stepdiscovery")


def record(name: str, work: str) -> Any:
    """The golden record of one case."""
    if name == "stepdiscovery":
        return _jsonable(patterns(os.path.join(work, "steps")))
    if name in STORED:
        with stored_home():
            return _jsonable(case(name, os.path.join(work, name)))
    return _jsonable(case(name, os.path.join(work, name)))


def file_of(name: str) -> str:
    return "stepdiscovery_patterns.json" if name == "stepdiscovery" else f"{name}.json"


def write(target: str = GOLDEN, names: Sequence[str] = CASES) -> list[str]:
    """Write each case's record as soon as it is made; return the paths. Learned sets the
    fixtures write go to a temporary LEARNED_HOME unless one is set."""
    os.makedirs(target, exist_ok=True)
    written = []
    with tempfile.TemporaryDirectory() as work:
        os.environ.setdefault("LEARNED_HOME", os.path.join(work, "learned_store"))
        for name in names:
            data = record(name, work)
            path = os.path.join(target, file_of(name))
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(data, fh, indent=1, sort_keys=True)
                fh.write("\n")
            written.append(path)
    return written


if __name__ == "__main__":
    sys.path[:0] = [os.path.join(ROOT, "src"), HERE]
    args = sys.argv[1:]
    for p in write(args[0] if args else GOLDEN, args[1:] or CASES):
        print(p)
