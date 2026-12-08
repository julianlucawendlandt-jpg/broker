"""Layer 4: discovery runs on a dataset (separation spec 6.4; discovery spec section 7): the
request, the seeded unit order, the run with its strength measurement and stop rule, and a
learned set made of a selection of a run's candidates.

A run reads a LoadedDataset (its outcomes included) and writes a folder, once and atomically:

    <DISCOVERY_HOME>/runs/<run_id>/   candidates.json, run.json, units.u64

`DISCOVERY_HOME` defaults to `discovery_store/` at the repository root. A run never changes an
adapter, a feature spec or a dataset; `create_learned_set` turns a selection of its candidates
into an immutable learned set (scorer `sequence`, exclusion MASK, the run's units consumed),
which a feature selection then names. The package `data.discovery` holds only the discovery
modules.
"""
from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from . import learned
from .adapters import base
from .adapters.utils import spec as s
from .adapters.utils.discovered import canonical_json
from .adapters.utils.discovery import (
    Candidate,
    CandidateSet,
    DiscoveryData,
    DiscoveryError,
    DiscoveryModule,
    Limits,
    MergedCandidate,
    call,
    default_merge,
    drop_redundant_candidates,
    info_problems,
    number,
    params_problems,
    screen,
)
from .adapters.utils.learned import ALPHABET
from .adapters.utils.unitset import UnitSet, unit_ids64
from .contracts import LoadedDataset

RUNS_DIR = "runs"
CANDIDATES_FILE = "candidates.json"
RUN_FILE = "run.json"
UNITS_FILE = "units.u64"
MIN_SUBSAMPLE_UNITS = 1000
NAME_PREFIX = re.compile(r"[a-z][a-z0-9_]{0,19}\Z")
DROP_REASONS = ("INVALID_ARTIFACT", "NON_FINITE", "CONSTANT",      # EC-03 .. EC-05
                "REDUNDANT")                                        # EC-08
STOPS = ("SATURATED", "CAP", "EMPTY")
Event = Callable[[str, Mapping[str, Any]], None]      # (event type, data)
DEFAULT_HOME = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "discovery_store")

_served: list[str | None] = [None]


def use_home(path: str | None) -> None:
    """Keep discovery runs in `path` (None: DISCOVERY_HOME, else the default); the service sets
    it from its config, and worker processes from their payload."""
    _served[0] = path


def home(path: str | None = None) -> str:
    """The discovery store: `path`, else the one `use_home` set, else DISCOVERY_HOME, else
    discovery_store/ at the repository root."""
    return path or _served[0] or os.environ.get("DISCOVERY_HOME") or DEFAULT_HOME


def runs_dir(root: str | None = None) -> str:
    return os.path.join(home(root), RUNS_DIR)


# --- Request (7.1) -----------------------------------------------------------------------------

@dataclass(frozen=True)
class StrengthSpec:
    method: Literal["stability"] = "stability"
    b: int = 10                     # subsamples per step, 5 .. 50
    subsample: float = 0.5          # share of the consumed prefix per subsample, 0.3 .. 0.8
    threshold: float = 0.8          # STRONG at or above, 0.5 .. 1.0


@dataclass(frozen=True)
class SchemeRequest:
    type: Literal["adaptive", "blind", "insample"]
    seed: int                       # 0 .. 2**31 - 1
    cap: float = 0.5                # max consumed share of the discovery units, 0.05 .. 0.8
    schedule: tuple = (0.05, 0.1, 0.2, 0.4)       # cap appended if missing
    strength: StrengthSpec = StrengthSpec()
    saturation_tol: float = 0.05    # max strength change between steps, 0 .. 0.2
    redundancy_rho: float = 0.9     # EC-08 drops above this |Spearman rho|, 0.5 .. 1.0 (1: off)


@dataclass(frozen=True)
class Keys:
    keys: tuple


@dataclass(frozen=True)
class TopN:
    n: int
    include_weak: bool = False


@dataclass(frozen=True)
class AllStrong:
    include_weak: bool = False


Selection = Keys | TopN | AllStrong


@dataclass(frozen=True)
class DiscoveryRequest:
    module: str                     # registry name
    params: Mapping[str, Any]       # merged over info.defaults, then checked
    scheme: SchemeRequest
    max_candidates: int = 200       # 1 .. 2000
    max_seconds_per_call: float = 600.0
    name_prefix: str = "disc_"
    sequence_field: str | None = None             # unit field of the sequences; None: the
    #                                               counts' unit_field


def _in(v: Any, lo: float, hi: float, integer: bool = False) -> bool:
    ok = isinstance(v, int) and not isinstance(v, bool) if integer else number(v)
    return ok and lo <= v <= hi


def request_problems(request: DiscoveryRequest) -> list[str]:
    """Every way the request breaks the ranges of 7.1 and 7.2 (params aside)."""
    sc, st, problems = request.scheme, request.scheme.strength, []
    checks = [
        (sc.type in ("adaptive", "blind", "insample"), "scheme.type: adaptive, blind or insample"),
        (_in(sc.seed, 0, 2 ** 31 - 1, True), "scheme.seed: an integer in 0 .. 2**31 - 1"),
        (_in(sc.cap, 0.05, 0.8), "scheme.cap: a number in 0.05 .. 0.8"),
        (st.method == "stability", "scheme.strength.method: stability"),
        (_in(st.b, 5, 50, True), "scheme.strength.b: an integer in 5 .. 50"),
        (_in(st.subsample, 0.3, 0.8), "scheme.strength.subsample: a number in 0.3 .. 0.8"),
        (_in(st.threshold, 0.5, 1.0), "scheme.strength.threshold: a number in 0.5 .. 1.0"),
        (_in(sc.saturation_tol, 0, 0.2), "scheme.saturation_tol: a number in 0 .. 0.2"),
        (_in(sc.redundancy_rho, 0.5, 1.0), "scheme.redundancy_rho: a number in 0.5 .. 1.0"),
        (_in(request.max_candidates, 1, 2000, True), "max_candidates: an integer in 1 .. 2000"),
        (number(request.max_seconds_per_call) and request.max_seconds_per_call > 0,
         "max_seconds_per_call: a positive number"),
        (isinstance(request.name_prefix, str) and NAME_PREFIX.match(request.name_prefix)
         is not None, f"name_prefix: must match {NAME_PREFIX.pattern[:-2]}"),
        (request.sequence_field is None or (isinstance(request.sequence_field, str) and
                                            s.IDENTIFIER.match(request.sequence_field)),
         "sequence_field: a unit field name"),
    ]
    problems += [message for ok, message in checks if not ok]
    schedule = sc.schedule
    if not (isinstance(schedule, tuple | list) and 1 <= len(schedule) <= 10
            and all(number(f) for f in schedule)):
        problems.append("scheme.schedule: 1 .. 10 fractions")
    elif number(sc.cap) and not (all(0 < f <= sc.cap for f in schedule)
                                  and all(a < b for a, b in itertools.pairwise(schedule))):
        problems.append("scheme.schedule: strictly increasing fractions in (0, cap]")
    return problems


def steps_of(scheme: SchemeRequest) -> tuple[float, ...]:
    """The fractions of the steps: the schedule with cap appended if missing (adaptive); one
    step with every unit (blind, insample)."""
    if scheme.type != "adaptive":
        return (1.0,)
    schedule = tuple(float(f) for f in scheme.schedule)
    return schedule if schedule[-1] == scheme.cap else (*schedule, float(scheme.cap))


def scheme_record(scheme: SchemeRequest) -> dict[str, Any]:
    """The scheme as run.json and the discovery block record it (blind and insample: one step
    of every unit, so cap and schedule are 1)."""
    steps = steps_of(scheme)
    return {"type": scheme.type, "seed": scheme.seed, "cap": steps[-1], "schedule": list(steps),
            "strength": dataclasses.asdict(scheme.strength),
            "saturation_tol": scheme.saturation_tol, "redundancy_rho": scheme.redundancy_rho}



# --- The unit order (7.2) ---------------------------------------------------------------------

def order_units(unit_ids: np.ndarray, seed: int) -> np.ndarray:
    """The consumption order (I-9): the unit indices sorted by BLAKE2b (8 bytes) of the seed and
    the unit id, each eight bytes big-endian. Reads the ids only, never profiles."""
    prefix = int(seed).to_bytes(8, "big")
    keys = [hashlib.blake2b(prefix + int(u).to_bytes(8, "big"), digest_size=8).digest()
            for u in np.asarray(unit_ids, dtype=np.uint64)]
    return np.array(sorted(range(len(keys)), key=keys.__getitem__), dtype=np.int64)


def prefix_size(fraction: float, n: int) -> int:
    return math.ceil(fraction * n)

# --- Output checks (4.5) -----------------------------------------------------------------------

def merged_problems(merged: Any, sets: Sequence[CandidateSet]) -> list[str]:
    """EC-07: every member came from the set it is listed under, each set at most once."""
    if not (isinstance(merged, list) and all(isinstance(x, MergedCandidate) for x in merged)):
        return ["EC-07: merge must return a list of MergedCandidate"]
    for mc in merged:
        members = dict(mc.members)
        if tuple(sorted(members)) != tuple(mc.found_in) or len(set(mc.found_in)) != len(
                mc.found_in):
            return [(f"EC-07: {mc.canonical_key}: found_in must list each member's set once, "
                    "in order")]
        if any(not (isinstance(j, int) and 0 <= j < len(sets)
                    and any(c is m for c in sets[j].candidates)) for j, m in members.items()):
            return [f"EC-07: {mc.canonical_key}: a member is not a candidate of its set"]
    return []


# --- Calls, strength and the stop rule (7.3, 7.4) ----------------------------------------------

def measure_strength(module: DiscoveryModule, prefix: DiscoveryData, reference: CandidateSet,
                     spec: StrengthSpec, seed: int, step: int, params: Mapping[str, Any],
                     limits: Limits) -> dict[str, float]:
    """The strength in [0, 1] of every reference candidate: the share of `spec.b` subsamples of
    round(subsample x |prefix|) units whose candidates contain it, matched by `module.merge`
    if it has one, else by canonical key. Subsample j is drawn and extracted with
    default_rng([seed, 3, step, j])."""
    n = len(prefix.unit_keys)
    size = round(spec.subsample * n)
    sets = [reference]
    for j in range(spec.b):
        rng = np.random.default_rng([seed, 3, step, j])
        rows = np.sort(rng.choice(n, size=size, replace=False))
        sets.append(call(module, prefix.take(rows), params, rng, limits))
    merge = getattr(module, "merge", None) or default_merge
    try:
        merged = merge(sets)
    except Exception as err:            # noqa: BLE001 - the module's failure, reported
        raise DiscoveryError("DISCOVERY_MODULE_FAILED", [f"merge: {type(err).__name__}: {err}"]
                             ) from None
    problems = merged_problems(merged, sets)
    if problems:
        raise DiscoveryError("DISCOVERY_MODULE_CONTRACT_VIOLATION", problems)
    out = dict.fromkeys((c.canonical_key for c in reference.candidates), 0.0)
    for mc in merged:
        if 0 in mc.members:
            out[mc.members[0].canonical_key] = sum(1 for j in mc.found_in if j > 0) / spec.b
    return out


def status_of(strength: float, threshold: float) -> str:
    return "STRONG" if strength >= threshold else "WEAK"


def stop_after(previous: Mapping[str, float] | None, current: Mapping[str, float],
               threshold: float, tol: float) -> str | None:
    """SATURATED or EMPTY after a step whose candidates have strengths `current`, the previous
    executed step's being `previous` (None for the first step); None to continue."""
    if previous is None:
        return None
    if not previous and not current:
        return "EMPTY"
    shared = set(previous) & set(current)
    if (current and all(v >= threshold for v in current.values())
            and set(current) <= set(previous)
            and max(abs(current[k] - previous[k]) for k in shared) <= tol):
        return "SATURATED"
    return None


def final_order(candidates: Sequence[Candidate], strength: Mapping[str, float],
                threshold: float) -> list[Candidate]:
    """STRONG first, then strength descending, score descending, key ascending (defines TopN)."""
    return sorted(candidates, key=lambda c: (strength[c.canonical_key] < threshold,
                                             -strength[c.canonical_key], -c.score,
                                             c.canonical_key))


# --- run_discovery (7.3) -----------------------------------------------------------------------

@dataclass(frozen=True)
class RunInfo:
    run_id: str
    stop: str                       # SATURATED | CAP | EMPTY
    consumption: Mapping[str, Any]  # {fraction, n_units, steps, stop}
    n_candidates: int
    n_strong: int
    reused: bool = False            # the run existed; nothing was computed


def run_info(run: Mapping[str, Any], reused: bool) -> RunInfo:
    strong = [c for c in run["candidates"] if c["status"] == "STRONG"]
    return RunInfo(run_id=run["run_id"], stop=run["consumption"]["stop"],
                   consumption=dict(run["consumption"]), n_candidates=len(run["candidates"]),
                   n_strong=len(strong), reused=reused)


def read_json(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class _Clock:
    """Emits stage.finished with the time since the previous stage."""

    def __init__(self, emit: Event):
        self.emit, self.start = emit, time.perf_counter()

    def done(self, stage: str, **data: Any) -> None:
        now = time.perf_counter()
        self.emit("stage.finished", {"stage": stage, "status": "OK",
                                     "duration_ms": int((now - self.start) * 1000), **data})
        self.start = now


@dataclass
class _Step:
    index: int
    fraction: float
    rows: np.ndarray
    valid: list = field(default_factory=list)
    dropped: list = field(default_factory=list)
    strength: dict = field(default_factory=dict)
    diagnostics: Mapping = field(default_factory=dict)



# --- The discovery data (7.2) -----------------------------------------------------------------

def default_sequence_field(adapter: Any) -> str | None:
    """The unit field a stored adapter keys its counts by (its sequences); None for a built-in
    adapter, whose request must name the field."""
    spec = getattr(adapter, "spec", None)
    inputs = getattr(spec, "inputs", None)
    return None if inputs is None else inputs.counts.unit_field


def data_of(loaded: LoadedDataset, sequence_field: str) -> tuple[DiscoveryData, int]:
    """(DiscoveryData of every loaded unit, number of independent replicates): units in id
    order, the text field `sequence_field` of each, counts of the INDEPENDENT replicates' main
    channel, zero-padded to the longest unit. DATA_STAGES_INVALID for a unit without the
    field."""
    records = loaded.records
    bad = [r.id for r in records if not isinstance(r.meta.get(sequence_field), str)]
    if bad:
        raise DiscoveryError("DATA_STAGES_INVALID", [
            f"unit {u}: no text field {sequence_field!r}" for u in bad[:20]])
    independent = [r.id for r in loaded.manifest.replicates if r.kind == "INDEPENDENT"]
    width = max((int(r.length) for r in records), default=0)
    counts = np.zeros((len(independent), len(records), width), dtype=np.int64)
    for i, rep in enumerate(independent):
        per = loaded.arrays[(rep, "main")]
        for j, r in enumerate(records):
            row = np.asarray(per[r.id])
            counts[i, j, :len(row)] = row
    data = DiscoveryData(unit_keys=np.array([r.id for r in records], dtype=str),
                         sequences=tuple(r.meta[sequence_field] for r in records),
                         alphabet=ALPHABET, counts=counts,
                         bin_labels=tuple(str(k) for k in range(width)),
                         replicate_ids=tuple(independent))
    return data, len(independent)


def check_request(module: DiscoveryModule, request: DiscoveryRequest,
                  adapter: Any) -> tuple[dict[str, Any], str]:
    """The `check` stage: (the params merged over the module's defaults, the sequence field).
    DiscoveryError: DISCOVERY_MODULE_CONTRACT_VIOLATION for a module whose info breaks 4.1,
    PARAMS_INVALID, SCHEME_NOT_ALLOWED (blind with a module that sees profiles),
    SCHEME_NOT_CERTIFIED."""
    info = module.info
    problems = info_problems(info)
    if problems:
        raise DiscoveryError("DISCOVERY_MODULE_CONTRACT_VIOLATION", problems)
    params = {**info.defaults, **request.params}
    problems = request_problems(request) + params_problems(info.params_schema, params)
    field_name = request.sequence_field or default_sequence_field(adapter)
    if field_name is None:
        problems.append(f"sequence_field: required with the adapter {adapter.name} (name the "
                        "unit field that holds the sequences)")
    if problems:
        raise DiscoveryError("PARAMS_INVALID", problems)
    scheme = request.scheme
    if scheme.type == "blind" and info.uses_profiles:
        raise DiscoveryError("SCHEME_NOT_ALLOWED", [(f"{info.name} sees profiles; blind needs a "
                                                    "module that never does")])
    if scheme.type not in {"adaptive", "blind", "insample"} | set(info.certified_schemes):
        raise DiscoveryError("SCHEME_NOT_CERTIFIED", [(f"{scheme.type} is not certified for "
                                                      f"{info.name} {info.version}")])
    return params, field_name


# --- run_discovery (7.3) -----------------------------------------------------------------------

def run_discovery(loaded: LoadedDataset, module: DiscoveryModule, request: DiscoveryRequest,
                  on_event: Event | None = None, *, root: str | None = None,
                  min_subsample_units: int = MIN_SUBSAMPLE_UNITS) -> RunInfo:
    """Run discovery on a loaded dataset and write the run folder under the discovery store
    (`root`, else `home()`); an existing complete run with the same id is returned unchanged.
    The run id is a hash of the manifest's fingerprint, the adapter's unit contract, the
    module, its params, the scheme and the limits. Stages emit ("stage.finished", {stage,
    status, duration_ms, ...}): check, build_data, run_id, step_<i> (with fraction, n_units,
    n_candidates, n_strong), write. A step whose strength subsamples would hold fewer than
    `min_subsample_units` units is skipped; the last step may not be. DiscoveryError
    (`check_request`'s, and PARAMS_INVALID for too few units) or BudgetExceeded on failure."""
    clock = _Clock(on_event or (lambda kind, data: None))
    info, scheme = module.info, request.scheme
    params, sequence_field = check_request(module, request, loaded.adapter)
    clock.done("check")

    full, n_replicates = data_of(loaded, sequence_field)
    n = len(full.unit_keys)
    steps = steps_of(scheme)
    if round(scheme.strength.subsample * prefix_size(steps[-1], n)) < min_subsample_units:
        raise DiscoveryError("PARAMS_INVALID", [
            (f"the last step's strength subsamples hold fewer than {min_subsample_units} units "
            f"({n} units in the dataset)")])
    contract = base.unit_contract(loaded.adapter)
    order = order_units(unit_ids64(full.unit_keys.tolist()), scheme.seed)
    clock.done("build_data", n_units=n)

    recorded = scheme_record(scheme)
    m = loaded.manifest
    data = {"dataset_id": m.dataset_id, "manifest_fingerprint": m.fingerprint, "n_units": n,
            "n_replicates": n_replicates}
    identity = [m.fingerprint, contract, info.name, info.version, params, recorded,
                request.max_candidates, sequence_field, min_subsample_units]
    run_id = "r_" + hashlib.sha256(canonical_json(identity)).hexdigest()[:12]
    folder = os.path.join(runs_dir(root), run_id)
    clock.done("run_id", run_id=run_id)
    if os.path.isfile(os.path.join(folder, RUN_FILE)):
        return run_info(read_json(os.path.join(folder, RUN_FILE)), reused=True)

    limits = Limits(request.max_seconds_per_call, request.max_candidates)
    history: list[_Step] = []
    stop = "CAP"
    for i, fraction in enumerate(steps):
        rows = order[:prefix_size(fraction, n)]
        if i < len(steps) - 1 and round(scheme.strength.subsample * len(rows)) < (
                min_subsample_units):
            continue
        prefix = full.take(rows)
        if not info.uses_profiles:
            prefix = dataclasses.replace(prefix, counts=None)
        step = _Step(index=i, fraction=fraction, rows=rows)
        cs = call(module, prefix, params, np.random.default_rng([scheme.seed, 2, i]), limits)
        valid, step.dropped, values = screen(cs, prefix, info.artifact_kinds)
        step.valid, redundant = drop_redundant_candidates(
            valid, values, scheme.redundancy_rho, np.random.default_rng([scheme.seed, 4, i]))
        step.dropped += redundant
        step.diagnostics = dict(cs.diagnostics)
        if step.valid:
            step.strength = measure_strength(module, prefix, CandidateSet(tuple(step.valid)),
                                             scheme.strength, scheme.seed, i, params, limits)
        history.append(step)
        threshold = scheme.strength.threshold
        clock.done(f"step_{i}", fraction=fraction, n_units=len(rows),
                   n_candidates=len(step.valid),
                   n_strong=sum(v >= threshold for v in step.strength.values()))
        found = stop_after(history[-2].strength if len(history) > 1 else None, step.strength,
                           threshold, scheme.saturation_tol)
        if found is not None:
            stop = found
            break

    _write_run(folder, run_id, history, scheme, info, params, recorded, request, data,
               {"name": loaded.adapter.name, "unit_contract": contract}, sequence_field,
               min_subsample_units, stop, full)
    clock.done("write")
    return run_info(read_json(os.path.join(folder, RUN_FILE)), reused=False)


def _write_run(folder: str, run_id: str, history: Sequence[_Step], scheme: SchemeRequest,
               info: Any, params: Mapping[str, Any], recorded: Mapping[str, Any],
               request: DiscoveryRequest, data: Mapping[str, Any], adapter: Mapping[str, str],
               sequence_field: str, min_subsample_units: int, stop: str,
               full: DiscoveryData) -> None:
    """candidates.json, run.json and units.u64 into a temporary folder, renamed to `folder`."""
    last, threshold = history[-1], scheme.strength.threshold
    by_step = {c.canonical_key: [st.strength.get(c.canonical_key) for st in history]
               for st in history for c in st.valid}
    first = {}
    for st in history:
        for c in st.valid:
            first.setdefault(c.canonical_key, st.index)
    final = final_order(last.valid, last.strength, threshold)
    rows = [{"key": c.canonical_key, "label": c.label, "artifact": dict(c.artifact),
             "score": float(c.score), "support": int(c.support),
             "strength": last.strength[c.canonical_key],
             "status": status_of(last.strength[c.canonical_key], threshold),
             "strength_by_step": by_step[c.canonical_key],
             "first_step": first[c.canonical_key]} for c in final]
    dropped = [{"key": d.candidate.canonical_key, "label": d.candidate.label,
                "drop_reason": d.reason, "of": d.of, "score": float(d.candidate.score),
                "support": int(d.candidate.support)} for d in last.dropped]
    units = UnitSet(unit_ids64(full.unit_keys[last.rows].tolist()))
    units_bytes = units.to_bytes()
    consumption = {"fraction": last.fraction, "n_units": len(last.rows), "steps": len(history),
                   "stop": stop}
    steps = [{"index": st.index, "fraction": st.fraction, "n_units": len(st.rows),
              "n_candidates": len(st.valid), "n_dropped": len(st.dropped),
              "n_strong": sum(v >= threshold for v in st.strength.values()),
              "strength": st.strength} for st in history]
    run = {"run_id": run_id, "created_at": _now(),
           "module": {"name": info.name, "version": info.version,
                      "uses_profiles": info.uses_profiles},
           "params": dict(params), "scheme": dict(recorded),
           "max_candidates": request.max_candidates, "min_subsample_units": min_subsample_units,
           "sequence_field": sequence_field, "data": dict(data), "adapter": dict(adapter),
           "consumption": consumption, "steps": steps,
           "units_sha256": hashlib.sha256(units_bytes).hexdigest(),
           "outcome_blind": scheme.type == "blind",
           "candidates": [{"key": r["key"], "status": r["status"], "strength": r["strength"]}
                          for r in rows]}
    candidates = {"run_id": run_id, "candidates": rows, "dropped": dropped,
                  "diagnostics": dict(last.diagnostics)}
    parent = os.path.dirname(folder)
    os.makedirs(parent, exist_ok=True)
    tmp = os.path.join(parent, f".tmp-{secrets.token_hex(8)}")
    os.makedirs(tmp)
    try:
        for name, payload in ((CANDIDATES_FILE, canonical_json(candidates)),
                              (UNITS_FILE, units_bytes), (RUN_FILE, canonical_json(run))):
            with open(os.path.join(tmp, name), "wb") as fh:
                fh.write(payload)
        try:
            os.rename(tmp, folder)
        except OSError:
            if not os.path.isfile(os.path.join(folder, RUN_FILE)):
                raise                   # else another worker wrote the same run first
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _now() -> str:
    import datetime as dt
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Learned sets of a run (7.5, separation spec 6.4) -----------------------------------------

def slug(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_") or "x"


def feature_names(keys: Sequence[str], prefix: str) -> dict[str, str]:
    """The feature name of each candidate key (discovery modules spec IA-5): prefix + slug(key),
    cut to 63 characters; a name taken by an earlier key gets the suffix _2, _3, ..."""
    out: dict[str, str] = {}
    for key in keys:
        stem = (prefix + slug(key))[:63].rstrip("_")
        name, n = stem, 1
        while name in out.values():
            n += 1
            name = f"{stem[:63 - len(str(n)) - 1].rstrip('_')}_{n}"
        out[key] = name
    return out


def select(rows: Sequence[Mapping[str, Any]], dropped: Sequence[Mapping[str, Any]],
           selection: Selection) -> tuple[list[str], bool]:
    """(the selected keys in order, whether WEAK candidates were allowed); DiscoveryError
    CANDIDATE_UNKNOWN for an unknown or dropped key, a WEAK key by TopN or AllStrong without
    include_weak, or an empty selection."""
    status = {r["key"]: r["status"] for r in rows}
    if isinstance(selection, Keys):
        keys = list(dict.fromkeys(selection.keys))
        unknown = [k for k in keys if k not in status]
        if unknown:
            gone = {d["key"]: d["drop_reason"] for d in dropped}
            raise DiscoveryError("CANDIDATE_UNKNOWN", [
                f"{k}: dropped ({gone[k]})" if k in gone else f"{k}: not a candidate of the run"
                for k in unknown])
        weak = any(status[k] == "WEAK" for k in keys)
    elif isinstance(selection, TopN):
        if not (isinstance(selection.n, int) and selection.n >= 1):
            raise DiscoveryError("PARAMS_INVALID", ["selection.n: a positive integer"])
        keys, weak = [r["key"] for r in rows[:selection.n]], selection.include_weak
        if not weak and any(status[k] == "WEAK" for k in keys):
            raise DiscoveryError("CANDIDATE_UNKNOWN", [
                (f"the top {selection.n} include WEAK candidates; set include_weak or choose "
                "fewer")])
    elif isinstance(selection, AllStrong):
        weak = selection.include_weak
        keys = [r["key"] for r in rows if weak or r["status"] == "STRONG"]
    else:
        raise DiscoveryError("PARAMS_INVALID", [f"unknown selection {selection!r}"])
    if not keys:
        raise DiscoveryError("CANDIDATE_UNKNOWN", ["the selection holds no candidate"])
    return keys, bool(weak)


def run_folder(run_id: str, root: str | None = None) -> str:
    """The folder of a complete run; DiscoveryError RUN_NOT_FOUND otherwise."""
    folder = os.path.join(runs_dir(root), str(run_id))
    if not (isinstance(run_id, str) and s.RUN_ID.match(run_id)
            and os.path.isfile(os.path.join(folder, RUN_FILE))):
        raise DiscoveryError("RUN_NOT_FOUND", [f"no discovery run {run_id!r}"])
    return folder


def read_run(run_id: str, root: str | None = None) -> tuple[dict, dict, bytes]:
    """(run.json, candidates.json, units.u64 bytes) of a complete run."""
    folder = run_folder(run_id, root)
    with open(os.path.join(folder, UNITS_FILE), "rb") as fh:
        units = fh.read()
    return (read_json(os.path.join(folder, RUN_FILE)),
            read_json(os.path.join(folder, CANDIDATES_FILE)), units)


def create_learned_set(run_id: str, selection: Selection, name_prefix: str = "disc_", *,
                       root: str | None = None, learned_root: str | None = None
                       ) -> learned.LearnedSet:
    """The learned set of the selected candidates of a run: scorer `sequence` on the run's
    sequence field, exclusion MASK, the run's units consumed (key "unit"), each candidate a
    feature named by `feature_names`. The same selection of the same run gives the same set
    (content addressed). DiscoveryError RUN_NOT_FOUND, CANDIDATE_UNKNOWN or PARAMS_INVALID;
    learned.LearnedSetInvalid for a run that cannot become one (insample)."""
    if not (isinstance(name_prefix, str) and NAME_PREFIX.match(name_prefix)):
        raise DiscoveryError("PARAMS_INVALID", [
            f"name_prefix: must match {NAME_PREFIX.pattern[:-2]}"])
    run, found, units_bytes = read_run(run_id, root)
    keys, weak = select(found["candidates"], found["dropped"], selection)
    names = feature_names(keys, name_prefix)
    rows = {r["key"]: r for r in found["candidates"]}
    consumed = UnitSet.from_bytes(units_bytes)
    features = [{"name": names[k], "canonical_key": k, "label": rows[k]["label"],
                 "status": rows[k]["status"], "strength": rows[k]["strength"],
                 "artifact": rows[k]["artifact"]} for k in keys]
    data = run["data"]
    return learned.create(learned.document(
        adapter=run["adapter"]["name"], unit_contract=run["adapter"]["unit_contract"],
        source={"dataset_id": data["dataset_id"],
                "manifest_fingerprint": data["manifest_fingerprint"]},
        discovery={"run_id": run_id, "module": {"name": run["module"]["name"],
                                                "version": run["module"]["version"]},
                   "params": run["params"], "scheme": run["scheme"],
                   "outcome_blind": run["outcome_blind"],
                   "selection": {"keys": keys, "include_weak": weak}},
        scorer={"kind": "sequence", "field": run["sequence_field"], "alphabet": ALPHABET},
        exclusion="MASK", key="unit", n=len(consumed),
        consumed_sha256=hashlib.sha256(units_bytes).hexdigest(), features=features),
        consumed, learned_root)


# --- Reading runs (service 9.1) ----------------------------------------------------------------

def list_runs(root: str | None = None, dataset_id: str | None = None,
              fingerprint: str | None = None) -> list[dict[str, Any]]:
    """Every complete run, newest first ({run_id, dataset_id, manifest_fingerprint, adapter,
    module, stop, consumption, n_candidates, n_strong, created_at}), of the manifest
    `dataset_id` and the manifest `fingerprint` if given."""
    folder = runs_dir(root)
    found = []
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name, RUN_FILE)
        if s.RUN_ID.match(name) and os.path.isfile(path):
            run = read_json(path)
            data = run["data"]
            if dataset_id not in (None, data.get("dataset_id")):
                continue
            if fingerprint not in (None, data.get("manifest_fingerprint")):
                continue
            found.append((os.path.getmtime(path), run))
    out = []
    for _, run in sorted(found, key=lambda x: (-x[0], x[1]["run_id"])):
        row = dataclasses.asdict(run_info(run, reused=False))
        del row["reused"]
        row.update(dataset_id=run["data"].get("dataset_id"),
                   manifest_fingerprint=run["data"].get("manifest_fingerprint"),
                   adapter=run["adapter"]["name"],
                   module={"name": run["module"]["name"], "version": run["module"]["version"]},
                   created_at=run.get("created_at"))
        out.append(row)
    return out


def run_detail(run_id: str, name_prefix: str = "disc_", root: str | None = None
               ) -> dict[str, Any]:
    """What a run's review shows, computed on consumed units only (I-7): its inputs, steps and
    consumption, and a row per candidate (the kept ones in final order, then the dropped
    ones) with the feature name a learned set would give it. RUN_NOT_FOUND for an unknown run."""
    run, found, _ = read_run(run_id, root)
    names = feature_names([c["key"] for c in found["candidates"]], name_prefix)
    rows = [{"key": c["key"], "label": c["label"], "status": c["status"], "drop_reason": None,
             "strength": c["strength"], "strength_by_step": c["strength_by_step"],
             "first_step": c["first_step"], "score": c["score"], "support": c["support"],
             "feature_name_preview": names[c["key"]]} for c in found["candidates"]]
    rows += [{"key": d["key"], "label": d["label"], "status": "DROPPED",
              "drop_reason": d["drop_reason"], "strength": None, "strength_by_step": [],
              "first_step": None, "score": d["score"], "support": d["support"],
              "feature_name_preview": None} for d in found["dropped"]]
    steps = [{k: st[k] for k in ("index", "fraction", "n_units", "n_candidates", "n_strong")}
             for st in run["steps"]]
    return {"run_id": run_id, "dataset_id": run["data"].get("dataset_id"),
            "adapter": run["adapter"]["name"],
            "module": {"name": run["module"]["name"], "version": run["module"]["version"]},
            "params": run["params"], "scheme": run["scheme"],
            "sequence_field": run["sequence_field"], "data": run["data"],
            "consumption": run["consumption"], "steps": steps, "candidates": rows,
            "diagnostics": found["diagnostics"], "outcome_blind": run["outcome_blind"]}
