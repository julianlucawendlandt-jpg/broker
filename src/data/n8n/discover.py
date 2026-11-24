"""Step discovery on an n8n snapshot: find step patterns on one half of the cases, confirm them
on the other half with the evaluation core.

1. One version's records (default: the one with the most records), each with its trajectory.
2. `encode`: every run's steps as aligned strands (outcome-blind, on all records).
3. The split, by case: a seeded share of the cases is used for discovery, the rest only for
   confirmation. A case's runs never straddle the split, so nothing a module saw is confirmed
   on itself.
4. Discovery: every registered pattern module on every strand of the discovery runs. The units
   are the runs, grouped by case (`DiscoveryData.groups`), and their profile is the outcome
   (one read in the bin `success` or the failure stage). Candidates are screened and deduplicated
   as the adapter discovery does (EC-03 .. EC-05, EC-08), pooled over strands and modules, and
   the best `max_features` by score become run features.
5. The confirmation runs as EvalData: the run features (presence of the pattern in a run), and
   the case attributes from the input node as slices (booleans; categories with at most
   MAX_LEVELS values; numbers split at the median). `evalcore.run.analyse` then tests them.
"""
from __future__ import annotations

import dataclasses
import hashlib
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from core import rng as streams
from evalcore.types import EvalData

from ..adapters.build.discover import Limits, call, drop_redundant_candidates, screen
from ..adapters.utils.discovery import (
    BudgetExceeded,
    DiscoveryData,
    DiscoveryError,
    Strand,
    params_problems,
)
from ..adapters.utils.learned import score_artifact
from ..contracts import DataError
from ..discovery import registry
from . import build, encode
from .mapping import N8nMapping

MODULES = ("kmer_assoc", "gapped_pair")
# Module parameters for step strands: short patterns over a few dozen steps, presence only,
# no positional windows and no periodic spacing (positions are steps, not nucleotides).
MODULE_PARAMS = {
    "kmer_assoc": {"k_min": 1, "k_max": 3, "window_len": 0, "aggregates": "presence"},
    "gapped_pair": {"k": 1, "gap_max": 20, "gap_block": 2, "max_modulus": 0},
}
MIN_BIN = 10                    # failure stages with fewer runs share the bin "other"
MAX_LEVELS = 12                 # a categorical case attribute with more values is not sliced
SUCCESS = "success"


@dataclass(frozen=True)
class DiscoverSpec:
    version: str | None = None          # None: the version with the most records
    discovery_share: float = 0.5        # share of the cases used for discovery
    max_features: int = 30              # run features passed on to confirmation
    min_support_share: float = 0.02     # fewest discovery runs with (and without) a pattern
    min_support: int = 10
    max_seconds: float = 120.0          # per module call
    max_candidates: int = 25            # per module call
    dedupe_rho: float = 0.95            # pooled over strands and modules (EC-08)
    modules: tuple = MODULES
    seed: int = 0


def short_name(path: str) -> str:
    """A strand path without the usual n8n wrapping."""
    for long, short in (("data.main[][].json.", "out."), ("data.ai_tool[][].json.", "tool_out."),
                        ("inputOverride.ai_tool[][].json.", "tool_in."),
                        ("data.ai_languageModel[][].json.", "llm_out."),
                        ("inputOverride.ai_languageModel[][].json.", "llm_in."),
                        ("metadata.subNodeExecutionData.", "agent.")):
        if path.startswith(long):
            return short + path[len(long):]
    return path


def pattern_label(artifact: Mapping[str, Any], code: encode.StrandCode) -> str:
    """The pattern in the strand's values."""
    if artifact["kind"] == "kmer_set":
        body = " | ".join(f"[{encode.label(code, m)}]" for m in artifact["kmers"])
    elif artifact["kind"] == "gapped_pair":
        body = (f"[{encode.label(code, artifact['a'])}] then [{encode.label(code, artifact['b'])}]"
                f" {artifact['gap_min']}-{artifact['gap_max']} steps later")
    else:
        body = artifact["kind"]
    window = artifact.get("window")
    if window:
        body += f" in {window['anchor']}[{window['start']},{window['end']}]"
    return f"{short_name(code.name)}: {body}"


def in_discovery(case: str, share: float, seed: int) -> bool:
    """Whether a case belongs to the discovery half: a seeded hash of its id below `share`."""
    h = hashlib.sha256(f"{seed}|discovery-split|{case}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2 ** 64 < share


def case_slices(attrs: Mapping[str, Mapping[str, Any]], cases: Sequence[str]
                ) -> tuple[dict[str, np.ndarray], dict[str, str]]:
    """(slices of these cases from their input attributes, why an attribute gave none)."""
    slices: dict[str, np.ndarray] = {}
    skipped: dict[str, str] = {}
    names = sorted({k for c in cases for k in attrs.get(c, {})})
    for name in names:
        values = [attrs.get(c, {}).get(name) for c in cases]
        if any(v is None for v in values):
            skipped[name] = "missing for some cases"
            continue
        distinct = sorted({encode.value_key(v) for v in values})
        if len(distinct) < 2:
            skipped[name] = "constant"
        elif all(isinstance(v, bool) for v in values):
            slices[name] = np.array(values, dtype=bool)
        elif all(isinstance(v, int | float) and not isinstance(v, bool) for v in values) \
                and len(distinct) > 2:
            median = float(np.median(np.array(values, dtype=np.float64)))
            cut = np.array(values, dtype=np.float64) > median
            if cut.any() and not cut.all():
                slices[f"{name}>{median:g}"] = cut
            else:
                skipped[name] = "no split at the median"
        elif len(distinct) <= MAX_LEVELS:
            keys = np.array([encode.value_key(v) for v in values])
            counts = Counter(keys.tolist())
            levels = distinct if len(distinct) > 2 else [min(distinct, key=lambda d: (counts[d],
                                                                                       d))]
            for level in levels:
                slices[f"{name}={level}"] = keys == level
        else:
            skipped[name] = f"{len(distinct)} values (at most {MAX_LEVELS} are sliced)"
    return slices, skipped


def _bins(labels: Sequence[str]) -> list[str]:
    counts = Counter(labels)
    failures = sorted((s for s in counts if s != SUCCESS and counts[s] >= MIN_BIN),
                      key=lambda s: (-counts[s], s))
    return [SUCCESS, *failures, "other"]


def run(snapshot: Mapping[str, Any], mapping: N8nMapping, spec: DiscoverSpec,
        progress: Callable[[str], Any] | None = None) -> tuple[EvalData, dict[str, Any]]:
    """(the confirmation EvalData with the discovered run features, info: the version, the
    split, the strands, every candidate and each feature's pattern)."""
    say = progress or (lambda _text: None)
    if not snapshot.get("trajectory"):
        raise DataError("the snapshot has no trajectories: pull with a mapping that sets "
                        '"trajectory": true')
    records = [r for r in snapshot["records"] if r.get("trajectory")]
    by_version = Counter(build.version_label(r, mapping) for r in records)
    if not by_version:
        raise DataError("no record has a trajectory")
    version = spec.version or by_version.most_common(1)[0][0]
    if version not in by_version:
        raise DataError(f"no version {version!r}; versions: {dict(by_version)}")
    records = sorted((r for r in records if build.version_label(r, mapping) == version),
                     key=lambda r: (str(r["started_at"]), int(r["execution"]), r["item"]))
    cases = [str(r["values"][mapping.case]) for r in records]
    ok = [build.success(r, mapping) for r in records]
    stages = [SUCCESS if s else build.stage(r, mapping, s) for r, s in zip(records, ok,
                                                                           strict=True)]

    say(f"encoding {len(records)} runs of version {version}")
    enc = encode.encode([r["trajectory"] for r in records])
    disc = np.array([in_discovery(c, spec.discovery_share, spec.seed) for c in cases])
    if disc.all() or not disc.any():
        raise DataError("the split left no case for discovery or for confirmation")
    rows = np.flatnonzero(disc)

    bins = _bins([stages[i] for i in rows])
    index = {b: j for j, b in enumerate(bins)}
    counts = np.zeros((1, len(rows), len(bins)), dtype=np.int64)
    for u, i in enumerate(rows):
        counts[0, u, index.get(stages[i], index["other"])] = 1
    strands = {name: Strand(sequences=tuple(code.sequences[i] for i in rows),
                            alphabet=code.alphabet, legend=code.legend)
               for name, code in enc.strands.items()}
    first = next(iter(strands))
    data = DiscoveryData(
        unit_keys=np.array([f"{records[i]['execution']}/{records[i]['item']}" for i in rows]),
        sequences=strands[first].sequences, alphabet=strands[first].alphabet, counts=counts,
        bin_labels=tuple(bins), replicate_ids=("runs",), strands=strands,
        groups=np.array([cases[i] for i in rows]))

    support = max(spec.min_support, math.ceil(spec.min_support_share * len(rows)))
    offered = registry.modules(testing=True)
    pool: list[tuple[str, str, Any]] = []
    values: list[np.ndarray] = []
    errors: dict[str, str] = {}
    dropped = Counter()
    for module_name in spec.modules:
        module = offered.get(module_name)
        if module is None:
            raise DataError(f"no discovery module {module_name!r}; modules: {sorted(offered)}")
        params = {**module.info.defaults, **MODULE_PARAMS.get(module_name, {}),
                  "min_support": support, "dedupe_rho": spec.dedupe_rho}
        problems = params_problems(module.info.params_schema, params)
        if problems:
            raise DataError(f"{module_name}: {'; '.join(problems)}")
        for name in strands:
            say(f"{module_name} on {short_name(name)}")
            sdata = data.strand(name)
            gen = streams.derive(spec.seed, "n8n-discover", module_name, name)
            try:
                cs = call(module, sdata, params, gen,
                          Limits(max_seconds=spec.max_seconds, max_candidates=spec.max_candidates))
            except (DiscoveryError, BudgetExceeded, ValueError) as err:
                errors[f"{module_name} on {name}"] = str(err)[:200]
                continue
            valid, gone, vals = screen(cs, sdata, module.info.artifact_kinds)
            dropped.update(d.reason for d in gone)
            for c, v in zip(valid, vals, strict=True):
                pool.append((name, module_name, c))
                values.append(v)

    say(f"{len(pool)} candidates; deduplicating")
    renamed = [dataclasses.replace(c, canonical_key=f"c{j:05d}") for j, (_, _, c) in
               enumerate(pool)]
    if pool:
        kept, redundant = drop_redundant_candidates(
            renamed, np.array(values), spec.dedupe_rho,
            streams.derive(spec.seed, "n8n-discover", "dedupe"))
        dropped["REDUNDANT"] += len(redundant)
    else:
        kept = []
    kept = sorted(kept, key=lambda c: (-c.score, c.canonical_key))[:spec.max_features]

    conf = np.flatnonzero(~disc)
    features: dict[str, np.ndarray] = {}
    described: dict[str, dict[str, Any]] = {}
    for c in kept:
        strand, module_name, original = pool[int(c.canonical_key[1:])]
        code = enc.strands[strand]
        x = score_artifact(original.artifact, code.sequences, code.alphabet)
        present = np.nan_to_num(x, nan=0.0) > 0
        name = f"F{len(described) + 1:02d}"
        entry = {"strand": strand, "aliases": list(code.aliases), "module": module_name,
                 "label": pattern_label(original.artifact, code),
                 "artifact": dict(original.artifact), "score": c.score, "support": c.support,
                 "share_of_confirmation_runs": float(present[conf].mean())}
        if present[conf].all() or not present[conf].any():
            entry["dropped"] = "constant on the confirmation runs"
        else:
            features[name] = present[conf]
        described[name] = entry

    conf_cases = sorted({cases[i] for i in conf})
    attrs: dict[str, dict[str, Any]] = {}
    for i in conf:
        attrs[cases[i]] = dict(records[i]["trajectory"].get("case_input", {}))
    slices, skipped = case_slices(attrs, conf_cases)
    slices = {s: v for s, v in slices.items() if s not in features}
    position = {c: j for j, c in enumerate(conf_cases)}
    evaldata = EvalData(
        cases=conf_cases, slices=slices, case=[position[cases[i]] for i in conf],
        version=[version] * len(conf),
        run=["/".join(str(records[i]["values"].get(f, "")) for f in mapping.run) for i in conf],
        success=[ok[i] for i in conf], stage=["" if ok[i] else stages[i] for i in conf],
        versions=(version,), features=features,
        source={"mapping": mapping.name, "workflow_id": mapping.workflow_id,
                "snapshot": snapshot["content_hash"], "split_seed": spec.seed,
                "discovery_share": spec.discovery_share})
    info = {
        "version": version, "versions": dict(by_version),
        "runs": {"discovery": int(disc.sum()), "confirmation": len(conf)},
        "cases": {"discovery": len({cases[i] for i in rows}), "confirmation": len(conf_cases)},
        "bins": bins, "min_support": support, "encoding": dict(enc.info),
        "strands": {name: {"short": short_name(name), "level": code.level,
                           "values": len(code.legend), "aliases": list(code.aliases)}
                    for name, code in enc.strands.items()},
        "candidates": len(pool), "dropped": dict(dropped), "module_errors": errors,
        "features": described, "case_attribute_slices": sorted(slices),
        "case_attributes_not_sliced": skipped}
    return evaldata, info
