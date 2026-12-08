"""Layer 4: find step patterns in workflow runs and write them as a learned set (`data.learned`,
scorer `workflow_strand`, exclusion DROP by `meta:case`; separation spec 6.5).

    python -m data.stepdiscovery MANIFEST [--share 0.5] [--seed 0] [--max-patterns 30]
                                          [--min-support 10]

prints the learned set's id; name it in the manifest's [features] learned_sets.

1. The runs of the analysed versions, their steps encoded as aligned strands
   (`adapters.workflow.encode`, outcome-blind).
2. The split, by case: a seeded share of the cases (`adapters.workflow.in_discovery`) is used for
   discovery; the learned set consumes those cases, so `materialize` drops their runs and
   nothing is tested on what it was found on.
3. Discovery: every requested module on every strand of the discovery runs. Units are runs,
   grouped by case (`DiscoveryData.groups`), their profile the outcome (one count in the bin
   `success` or the failure stage; stages with fewer than MIN_BIN runs share `other`).
   Candidates are screened (EC-03 .. EC-05) and deduplicated over strands and modules (EC-08),
   and the best `max_patterns` by score are written, named "step." + `steps.pattern_label`.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import math
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from core import rng

from . import learned, steps
from .adapters import base, workflow
from .adapters.utils.discovery import (
    BudgetExceeded,
    DiscoveryData,
    DiscoveryError,
    Limits,
    Strand,
    call,
    drop_redundant_candidates,
    params_problems,
    screen,
)
from .contracts import DataError, LoadedDataset
from .discovery import registry

MIN_BIN = 10                    # failure stages with fewer discovery runs share the bin "other"
MAX_NAME = 120                  # a pattern's name is cut to this length
# Module parameters for step strands: short patterns over a few dozen steps, presence only,
# no positional windows and no periodic spacing (positions are steps, not nucleotides).
MODULE_PARAMS: dict[str, dict[str, Any]] = {
    "kmer_assoc": {"k_min": 1, "k_max": 3, "window_len": 0, "aggregates": "presence"},
    "gapped_pair": {"k": 1, "gap_max": 20, "gap_block": 2, "max_modulus": 0},
}


@dataclass(frozen=True)
class StepDiscoverySpec:
    share: float = 0.5                  # share of the cases used for discovery
    seed: int = 0
    max_patterns: int = 30
    min_support: int = 10               # fewest discovery runs with (and without) a pattern ...
    min_support_share: float = 0.02     # ... or this share of them, whichever is larger
    modules: tuple = ("kmer_assoc", "gapped_pair")
    max_seconds: float = 120.0          # per module call
    max_candidates: int = 25            # per module call
    dedupe_rho: float = 0.95

    def problems(self) -> list[str]:
        out = []
        if not 0 < self.share < 1:
            out.append(f"share {self.share} not in (0, 1)")
        if self.max_patterns < 1 or self.min_support < 1 or self.max_candidates < 1:
            out.append("max_patterns, min_support and max_candidates must be at least 1")
        if not 0 < self.dedupe_rho <= 1:
            out.append(f"dedupe_rho {self.dedupe_rho} not in (0, 1]")
        return out


def bins(labels: Sequence[str]) -> list[str]:
    """success, the failure stages with at least MIN_BIN runs (most frequent first), other."""
    counts = Counter(labels)
    failures = sorted((s for s in counts if s != "success" and counts[s] >= MIN_BIN),
                      key=lambda s: (-counts[s], s))
    return ["success", *failures, "other"]


def pattern_name(label: str, taken: set) -> str:
    """"step." + label, cut to MAX_NAME (with a hash of the label) and made unique."""
    name = workflow.STEP + label
    if len(name) > MAX_NAME:
        name = name[:MAX_NAME - 9] + " #" + hashlib.sha256(label.encode()).hexdigest()[:6]
    first, k = name, 2
    while name in taken:
        name, k = f"{first} #{k}", k + 1
    taken.add(name)
    return name


def _found(versions: Sequence[str], discovery_cases: Sequence[str], enc: Any,
           patterns: Sequence[Mapping[str, Any]], info: Mapping[str, Any]) -> dict[str, Any]:
    used = sorted({p["strand"] for p in patterns})
    return {"versions": sorted(versions), "discovery_cases": sorted(discovery_cases),
            "strands": {s: workflow.strand_record(enc.strands[s]) for s in used},
            "patterns": [dict(p) for p in patterns], "info": dict(info)}


def find(runs: Mapping[str, workflow.Run], versions: Sequence[str], spec: StepDiscoverySpec,
         progress: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """The step patterns of these runs (of `versions`; empty: all): {versions, discovery_cases,
    strands (the records of the strands the patterns use), patterns, info}."""
    say = progress or (lambda _text: None)
    problems = spec.problems()
    offered = registry.modules(testing=True)
    problems += [f"no discovery module {m!r} (modules: {sorted(offered)})"
                 for m in spec.modules if m not in offered]
    if problems:
        raise DataError("; ".join(problems))
    selected = workflow.select(runs, tuple(versions))
    if not any(runs[u].steps for u in selected):
        raise DataError("the runs have no steps")
    disc_cases = sorted({runs[u].case for u in selected
                         if workflow.in_discovery(runs[u].case, spec.share, spec.seed)})
    held = set(disc_cases)
    rows = np.array([k for k, u in enumerate(selected) if runs[u].case in held], dtype=np.int64)
    if not len(rows) or len(rows) == len(selected):
        raise DataError("the split left no case for discovery or for testing; change the share "
                        "or the seed")
    say(f"encoding the steps of {len(selected)} runs")
    enc = workflow.encode(runs, selected)
    labels = ["success" if runs[selected[k]].success else runs[selected[k]].stage for k in rows]
    found_bins = bins(labels)
    index = {b: j for j, b in enumerate(found_bins)}
    counts = np.zeros((1, len(rows), len(found_bins)), dtype=np.int64)
    for j, b in enumerate(labels):
        counts[0, j, index.get(b, index["other"])] = 1
    info: dict[str, Any] = {"runs": len(selected), "discovery_runs": len(rows),
                            "discovery_cases": len(disc_cases), "share": spec.share,
                            "seed": spec.seed, "bins": found_bins, "encoding": dict(enc.info)}
    strands = {name: Strand(sequences=tuple(code.sequences[k] for k in rows),
                            alphabet=code.alphabet, legend=code.legend)
               for name, code in enc.strands.items()}
    if not strands:
        info["note"] = "no strand varies between runs"
        return _found(versions, disc_cases, enc, [], info)
    first = next(iter(strands))
    data = DiscoveryData(
        unit_keys=np.array([selected[k] for k in rows]), sequences=strands[first].sequences,
        alphabet=strands[first].alphabet, counts=counts, bin_labels=tuple(found_bins),
        replicate_ids=("runs",), strands=strands,
        groups=np.array([runs[selected[k]].case for k in rows]))

    support = max(spec.min_support, math.ceil(spec.min_support_share * len(rows)))
    limits = Limits(max_seconds=spec.max_seconds, max_candidates=spec.max_candidates)
    pool: list[tuple[str, str, Any]] = []
    values: list[np.ndarray] = []
    errors: dict[str, str] = {}
    dropped: Counter = Counter()
    for module_name in spec.modules:
        module = offered[module_name]
        props = module.info.params_schema.get("properties", {})
        params = {k: v for k, v in {**module.info.defaults, **MODULE_PARAMS.get(module_name, {}),
                                    "min_support": support,
                                    "dedupe_rho": spec.dedupe_rho}.items() if k in props}
        bad = params_problems(module.info.params_schema, params)
        if bad:
            raise DataError(f"{module_name}: {'; '.join(bad)}")
        for name in strands:
            say(f"{module_name} on {name}")
            sdata = data.strand(name)
            gen = rng.derive(spec.seed, "step-discovery", module_name, name)
            try:
                cs = call(module, sdata, params, gen, limits)
            except (DiscoveryError, BudgetExceeded, ValueError) as err:
                errors[f"{module_name} on {name}"] = str(err)[:200]
                continue
            valid, gone, vals = screen(cs, sdata, module.info.artifact_kinds)
            dropped.update(d.reason for d in gone)
            for c, v in zip(valid, vals, strict=True):
                pool.append((name, module_name, c))
                values.append(v)
    kept: list[Any] = []
    if pool:
        say(f"{len(pool)} candidates; deduplicating")
        renamed = [dataclasses.replace(c, canonical_key=f"c{j:05d}")
                   for j, (_, _, c) in enumerate(pool)]
        kept, redundant = drop_redundant_candidates(
            renamed, np.array(values), spec.dedupe_rho,
            rng.derive(spec.seed, "step-discovery", "dedupe"))
        dropped["REDUNDANT"] += len(redundant)
    kept = sorted(kept, key=lambda c: (-c.score, c.canonical_key))[:spec.max_patterns]

    patterns: list[dict[str, Any]] = []
    taken: set = set()
    for c in kept:
        strand, module_name, original = pool[int(c.canonical_key[1:])]
        code = enc.strands[strand]
        patterns.append({
            "name": pattern_name(steps.pattern_label(original.artifact, code), taken),
            "strand": strand, "artifact": dict(original.artifact), "module": module_name,
            "score": float(c.score), "support": int(c.support),
            "aliases": list(code.aliases)})
    info.update(min_support=support, candidates=len(pool), dropped=dict(dropped),
                module_errors=errors)
    return _found(versions, disc_cases, enc, patterns, info)


def learned_set(found: Mapping[str, Any], spec: StepDiscoverySpec, source: Mapping[str, Any],
                root: str | None = None) -> learned.LearnedSet:
    """The learned set of a `find` result: scorer workflow_strand, DROP by meta:case."""
    if not found["patterns"]:
        raise DataError("step discovery found no pattern; nothing to write")
    cases = found["discovery_cases"]
    key = "meta:case"
    features = [{**p, "label": p["name"][len(workflow.STEP):], "status": "FOUND"}
                for p in found["patterns"]]
    data = learned.document(
        adapter=workflow.ADAPTER.name, unit_contract=base.unit_contract(workflow.ADAPTER),
        source=source,
        discovery={"run_id": None, "module": {"name": "stepdiscovery", "version": "1.0.0"},
                   "params": {"modules": list(spec.modules), "max_patterns": spec.max_patterns,
                              "min_support": spec.min_support,
                              "min_support_share": spec.min_support_share,
                              "dedupe_rho": spec.dedupe_rho},
                   "scheme": {"type": "case_split", "share": spec.share, "seed": spec.seed},
                   "outcome_blind": False, "info": found["info"]},
        scorer={"kind": "workflow_strand", "versions": list(found["versions"]),
                "strands": dict(found["strands"])},
        exclusion="DROP", key=key, n=len(cases),
        consumed_sha256=learned.consumed_sha256(key, cases), features=features)
    return learned.create(data, cases, root)


def discover(loaded: LoadedDataset, spec: StepDiscoverySpec,
             progress: Callable[[str], Any] | None = None,
             root: str | None = None) -> learned.LearnedSet:
    """Find step patterns on a loaded workflow-runs dataset and write them as a learned set."""
    if loaded.adapter.name != workflow.ADAPTER.name:
        raise DataError(f"step discovery takes a {workflow.ADAPTER.name} dataset, not "
                        f"{loaded.adapter.name}")
    found = find(loaded.raw.runs, tuple(loaded.params.get("versions", ())), spec, progress)
    return learned_set(found, spec, {"dataset_id": loaded.manifest.dataset_id,
                                     "manifest_fingerprint": loaded.manifest.fingerprint}, root)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data.stepdiscovery",
                                     description="Find step patterns in workflow runs and write "
                                                 "them as a learned set.")
    parser.add_argument("manifest", help="manifest of a workflow_runs dataset")
    parser.add_argument("--share", type=float, default=0.5)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-patterns", type=int, default=30)
    parser.add_argument("--min-support", type=int, default=10)
    args = parser.parse_args(argv)
    spec = StepDiscoverySpec(share=args.share, seed=args.seed, max_patterns=args.max_patterns,
                             min_support=args.min_support)
    from . import assemble, manifest
    try:
        loaded = assemble.load(manifest.load(args.manifest))
        found = discover(loaded, spec, progress=lambda t: print(t, file=sys.stderr))
    except DataError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print(found.id)
    print(f'[features] learned_sets = ["{found.id}"]', file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
