"""Discovery runs on a draft (discovery spec section 7): the request, the seeded unit order, the
run with its strength measurement and stop rule, and applying or clearing a run.

A draft's discovery lives beside its directory, never inside the definition:

    <drafts>/<id>.discovery/data/            the discovery data: manifest.toml and its files
    <drafts>/<id>.discovery/runs/<run_id>/   candidates.json, run.json, units.u64

`run_discovery` reads the definition and the discovery data and writes a run folder (once,
atomically); it never touches the definition, so it runs in a worker while the draft is edited.
`apply_run` and `clear_discovery` change the definition, under the drafts' lock.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Literal

import numpy as np
import yaml

from ... import assemble, manifest
from ...contracts import DataError
from .. import base
from ..load.adapter import SpecAdapter
from ..utils import spec as s
from ..utils.definition import FIXTURE_MANIFEST, SPEC_FILE, path_problems, read_definition
from ..utils.discovered import (canonical_json, data_contract_hash, feature_file, render_block,
                                render_catalog, render_feature, run_dir)
from ..utils.discovery import (MAX_DESCRIPTION, Budget, BudgetExceeded, Candidate, CandidateSet,
                               DiscoveryData, DiscoveryError, DiscoveryModule, MergedCandidate,
                               default_merge, drop_redundant, info_problems, params_problems)
from ..utils.errors import SpecError
from ..utils.learned import (ALPHABET, CANONICAL_KEY, MAX_LABEL, LearnedFeature, score_artifact,
                             validate_artifact)
from ..utils.unitset import UnitSet, unit_ids64
from .drafts import (DATA_DIR, Draft, DraftRepository, data_dir, data_summary,
                     discovery_dir, forget_data_summary)

RUNS_DIR = "runs"
CANDIDATES_FILE = "candidates.json"
RUN_FILE = "run.json"
UNITS_FILE = "units.u64"
MAX_DIAGNOSTICS = 32
MIN_SUBSAMPLE_UNITS = 1000
NAME_PREFIX = re.compile(r"[a-z][a-z0-9_]{0,19}\Z")
DROP_REASONS = ("INVALID_ARTIFACT", "NON_FINITE", "CONSTANT",      # EC-03 .. EC-05
                "REDUNDANT")                                        # EC-08
STOPS = ("SATURATED", "CAP", "EMPTY")
Event = Callable[[str, Mapping[str, Any]], None]      # (event type, data)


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
    apply: Literal["review", "auto"] = "review"
    auto_selection: Selection | None = None       # required with apply "auto"
    name_prefix: str = "disc_"
    sequence_field: str | None = None             # unit field of the sequences; None: the
    #                                               counts' unit_field


def _number(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _in(v: Any, lo: float, hi: float, integer: bool = False) -> bool:
    ok = isinstance(v, int) and not isinstance(v, bool) if integer else _number(v)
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
        (_number(request.max_seconds_per_call) and request.max_seconds_per_call > 0,
         "max_seconds_per_call: a positive number"),
        (request.apply in ("review", "auto"), "apply: review or auto"),
        (request.apply == "review" or request.auto_selection is not None,
         "auto_selection: required with apply auto"),
        (isinstance(request.name_prefix, str) and NAME_PREFIX.match(request.name_prefix)
         is not None, f"name_prefix: must match {NAME_PREFIX.pattern[:-2]}"),
        (request.sequence_field is None or (isinstance(request.sequence_field, str) and
                                            s.IDENTIFIER.match(request.sequence_field)),
         "sequence_field: a unit field name"),
    ]
    problems += [message for ok, message in checks if not ok]
    schedule = sc.schedule
    if not (isinstance(schedule, tuple | list) and 1 <= len(schedule) <= 10
            and all(_number(f) for f in schedule)):
        problems.append("scheme.schedule: 1 .. 10 fractions")
    elif _number(sc.cap) and not (all(0 < f <= sc.cap for f in schedule)
                                  and all(a < b for a, b in zip(schedule, schedule[1:]))):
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


# --- Discovery data and the unit order (7.2) ---------------------------------------------------

def runs_dir(draft_dir: str) -> str:
    return os.path.join(discovery_dir(draft_dir), RUNS_DIR)


def replace_data(drafts: DraftRepository, draft_id: str,
                 files: Sequence[tuple[str, bytes | BinaryIO]], max_bytes: int) -> Draft:
    """Replace the draft's discovery data by the files ((relative path, bytes or a binary
    file), manifest.toml at the root, as for a fixture). SpecError for a bad path or a missing
    manifest.toml, DiscoveryError PAYLOAD_TOO_LARGE above `max_bytes`; nothing changes then."""
    problems = [p for rel, _ in files for p in path_problems(rel)]
    if FIXTURE_MANIFEST not in {rel for rel, _ in files}:
        problems.append(f"no {FIXTURE_MANIFEST} at the root of the discovery data")
    if problems:
        raise SpecError(problems)
    with drafts.staging() as tmp:
        new, total = os.path.join(tmp, DATA_DIR), 0
        for rel, source in files:
            path = os.path.join(new, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            chunks = [source] if isinstance(source, bytes) else iter(
                lambda source=source: source.read(1 << 20), b"")
            with open(path, "wb") as fh:
                for chunk in chunks:
                    total += len(chunk)
                    if total > max_bytes:
                        raise DiscoveryError("PAYLOAD_TOO_LARGE", [
                            f"the discovery data exceed {max_bytes} bytes"])
                    fh.write(chunk)
        with drafts.lock:
            root = drafts.path(draft_id)
            target = data_dir(root)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            forget_data_summary(root)
            if os.path.exists(target):
                os.replace(target, os.path.join(tmp, "old"))
            os.replace(new, target)
            data_summary(root)
            return drafts.get(draft_id)


def delete_data(drafts: DraftRepository, draft_id: str) -> Draft:
    """Remove the draft's discovery data; applied features and runs stay."""
    with drafts.lock:
        root = drafts.path(draft_id)
        forget_data_summary(root)
        shutil.rmtree(data_dir(root), ignore_errors=True)
        return drafts.get(draft_id)


def order_units(unit_ids: np.ndarray, seed: int) -> np.ndarray:
    """The consumption order (I-9): the unit indices sorted by BLAKE2b (8 bytes) of the seed and
    the unit id, each eight bytes big-endian. Reads the ids only, never profiles."""
    prefix = int(seed).to_bytes(8, "big")
    keys = [hashlib.blake2b(prefix + int(u).to_bytes(8, "big"), digest_size=8).digest()
            for u in np.asarray(unit_ids, dtype=np.uint64)]
    return np.array(sorted(range(len(keys)), key=keys.__getitem__), dtype=np.int64)


def prefix_size(fraction: float, n: int) -> int:
    return math.ceil(fraction * n)


def _data_adapter(draft_dir: str) -> SpecAdapter:
    """The draft's adapter for its data stages: V-01 .. V-05 only, so stale or edited applied
    discovery never blocks a new run."""
    definition = read_definition(draft_dir)
    try:
        spec = s.check(definition.spec_text, logic_files=set(definition.logic),
                       reserved=base.builtins())
    except SpecError as err:
        raise DiscoveryError("DATA_STAGES_INVALID", err.problems) from None
    return SpecAdapter(definition, spec)


def build_data(adapter: SpecAdapter, folder: str, sequence_field: str
               ) -> tuple[DiscoveryData, int]:
    """(DiscoveryData of every unit, number of independent replicates) of the discovery data in
    `folder`, read by the adapter's own data stages; units in id order, counts of the
    INDEPENDENT replicates' main channel, zero-padded to the longest unit."""
    try:
        with base.override(adapter):
            m = manifest.load(os.path.join(folder, FIXTURE_MANIFEST))
            m = dataclasses.replace(m, adapter=adapter.name, adapter_version=str(adapter.version))
            st = assemble.data_stages(m)
    except (DataError, OSError) as err:
        problems = getattr(err, "problems", None) or [f"{type(err).__name__}: {err}"]
        raise DiscoveryError("DATA_STAGES_INVALID", problems) from None
    records = st.records
    bad = [r.id for r in records if not isinstance(r.meta.get(sequence_field), str)]
    if bad:
        raise DiscoveryError("DATA_STAGES_INVALID", [
            f"unit {u}: no text field {sequence_field!r}" for u in bad[:20]])
    independent = [r.id for r in m.replicates if r.kind == "INDEPENDENT"]
    width = max((int(r.length) for r in records), default=0)
    counts = np.zeros((len(independent), len(records), width), dtype=np.int64)
    for i, rep in enumerate(independent):
        per = st.arrays[(rep, "main")]
        for j, r in enumerate(records):
            row = np.asarray(per[r.id])
            counts[i, j, :len(row)] = row
    data = DiscoveryData(unit_keys=np.array([r.id for r in records], dtype=str),
                         sequences=tuple(r.meta[sequence_field] for r in records),
                         alphabet=ALPHABET, counts=counts,
                         bin_labels=tuple(str(k) for k in range(width)),
                         replicate_ids=tuple(independent))
    return data, len(independent)


# --- Output checks (4.5) -----------------------------------------------------------------------

def _json_value(v: Any) -> bool:
    try:
        canonical_json(v)
    except (TypeError, ValueError):
        return False
    return True


def contract_problems(cs: Any, max_candidates: int) -> list[str]:
    """EC-01, EC-02 and EC-06 of a module's output; any problem fails the run."""
    if not isinstance(cs, CandidateSet):
        return [f"EC-01: extract returned a {type(cs).__name__}, not a CandidateSet"]
    found = cs.candidates
    if len(found) > max_candidates:
        return [f"EC-01: {len(found)} candidates, more than max_candidates {max_candidates}"]
    if not all(isinstance(c, Candidate) for c in found):
        return ["EC-01: every candidate must be a Candidate"]
    problems = []
    keys = [c.canonical_key for c in found]
    bad = [k for k in keys if not (isinstance(k, str) and CANONICAL_KEY.match(k))]
    if bad:
        problems.append(f"EC-02: {bad[0]!r} is not a canonical key")
    elif len(set(keys)) != len(keys):
        problems.append("EC-02: canonical keys repeat within the set")
    for c in found:
        if not (isinstance(c.label, str) and len(c.label) <= MAX_LABEL):
            problems.append(f"EC-06: {c.canonical_key}: label must be text of at most "
                            f"{MAX_LABEL} characters")
        if not (_number(c.score) and isinstance(c.support, int) and c.support >= 0
                and not isinstance(c.support, bool)):
            problems.append(f"EC-06: {c.canonical_key}: score must be finite and support a "
                            "count")
        if not (isinstance(c.artifact, Mapping) and _json_value(dict(c.artifact))):
            problems.append(f"EC-06: {c.canonical_key}: the artifact is not JSON data")
    diag = cs.diagnostics
    if not (isinstance(diag, Mapping) and len(diag) <= MAX_DIAGNOSTICS
            and all(isinstance(k, str) and len(k) <= MAX_LABEL
                    and (_number(v) or isinstance(v, str) and len(v) <= MAX_DESCRIPTION)
                    for k, v in diag.items())):
        problems.append(f"EC-06: diagnostics must be at most {MAX_DIAGNOSTICS} entries of "
                        "finite numbers or short text")
    return problems


@dataclass(frozen=True)
class Dropped:
    candidate: Candidate
    reason: str                     # one of DROP_REASONS
    of: str | None = None           # REDUNDANT: the kept candidate it duplicates


def screen(cs: CandidateSet, data: DiscoveryData, kinds: frozenset
           ) -> tuple[list[Candidate], list[Dropped], np.ndarray]:
    """(valid candidates, the candidates dropped by EC-03 .. EC-05, the valid candidates' values
    (n_valid, n_units), NaN where a unit's window is shorter than the pattern) of a checked
    set; constancy is judged on the units of `data` with a value."""
    valid, dropped, rows = [], [], []
    for c in cs.candidates:
        artifact = dict(c.artifact)
        if artifact.get("kind") not in kinds or validate_artifact(artifact, data.alphabet):
            dropped.append(Dropped(c, "INVALID_ARTIFACT"))
            continue
        values = score_artifact(artifact, data.sequences, data.alphabet)
        held = values[~np.isnan(values)]
        if not len(held) or not np.isfinite(held).all():
            dropped.append(Dropped(c, "NON_FINITE"))
        elif (held == held[0]).all():
            dropped.append(Dropped(c, "CONSTANT"))
        else:
            valid.append(c)
            rows.append(values)
    return valid, dropped, np.array(rows).reshape(len(rows), len(data.unit_keys))


def drop_redundant_candidates(valid: Sequence[Candidate], values: np.ndarray, rho: float,
                              rng: np.random.Generator) -> tuple[list[Candidate], list[Dropped]]:
    """EC-08 on the screened candidates: (the kept ones in their order, the REDUNDANT ones)."""
    found = {r.key: r for r in drop_redundant(values, np.array([c.score for c in valid]),
                                              [c.canonical_key for c in valid], rho, rng)}
    return ([c for c in valid if found[c.canonical_key].kept],
            [Dropped(c, "REDUNDANT", found[c.canonical_key].of) for c in valid
             if not found[c.canonical_key].kept])


def merged_problems(merged: Any, sets: Sequence[CandidateSet]) -> list[str]:
    """EC-07: every member came from the set it is listed under, each set at most once."""
    if not (isinstance(merged, list) and all(isinstance(x, MergedCandidate) for x in merged)):
        return ["EC-07: merge must return a list of MergedCandidate"]
    for mc in merged:
        members = dict(mc.members)
        if tuple(sorted(members)) != tuple(mc.found_in) or len(set(mc.found_in)) != len(
                mc.found_in):
            return [f"EC-07: {mc.canonical_key}: found_in must list each member's set once, "
                    "in order"]
        if any(not (isinstance(j, int) and 0 <= j < len(sets)
                    and any(c is m for c in sets[j].candidates)) for j, m in members.items()):
            return [f"EC-07: {mc.canonical_key}: a member is not a candidate of its set"]
    return []


# --- Calls, strength and the stop rule (7.3, 7.4) ----------------------------------------------

@dataclass(frozen=True)
class Limits:
    max_seconds: float
    max_candidates: int


def call(module: DiscoveryModule, data: DiscoveryData, params: Mapping[str, Any],
         rng: np.random.Generator, limits: Limits) -> CandidateSet:
    """One `extract` call, its output checked by EC-01, EC-02 and EC-06."""
    budget = Budget(max_seconds=limits.max_seconds, max_candidates=limits.max_candidates)
    try:
        cs = module.extract(data, dict(params), budget, rng)
    except BudgetExceeded:
        raise
    except Exception as err:            # noqa: BLE001 - the module's failure, reported
        raise DiscoveryError("DISCOVERY_MODULE_FAILED", [f"{type(err).__name__}: {err}"]
                             ) from None
    problems = contract_problems(cs, limits.max_candidates)
    if problems:
        raise DiscoveryError("DISCOVERY_MODULE_CONTRACT_VIOLATION", problems)
    return cs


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


def check_request(draft_dir: str, module: DiscoveryModule, request: DiscoveryRequest
                  ) -> tuple[dict[str, Any], SpecAdapter, str]:
    """The `check` stage: (the params merged over the module's defaults, the draft's adapter for
    its data stages, the sequence field). DiscoveryError: DISCOVERY_MODULE_CONTRACT_VIOLATION
    for a module whose info breaks 4.1, PARAMS_INVALID, SCHEME_NOT_ALLOWED (blind with a module
    that sees profiles), SCHEME_NOT_CERTIFIED, DISCOVERY_DATA_MISSING, DATA_STAGES_INVALID."""
    info = module.info
    problems = info_problems(info)
    if problems:
        raise DiscoveryError("DISCOVERY_MODULE_CONTRACT_VIOLATION", problems)
    params = {**info.defaults, **request.params}
    problems = request_problems(request) + params_problems(info.params_schema, params)
    if problems:
        raise DiscoveryError("PARAMS_INVALID", problems)
    scheme = request.scheme
    if scheme.type == "blind" and info.uses_profiles:
        raise DiscoveryError("SCHEME_NOT_ALLOWED", [f"{info.name} sees profiles; blind needs a "
                                                    "module that never does"])
    if scheme.type not in {"adaptive", "blind", "insample"} | set(info.certified_schemes):
        raise DiscoveryError("SCHEME_NOT_CERTIFIED", [f"{scheme.type} is not certified for "
                                                      f"{info.name} {info.version}"])
    if data_summary(draft_dir) is None:
        raise DiscoveryError("DISCOVERY_DATA_MISSING", ["the draft has no discovery data"])
    adapter = _data_adapter(draft_dir)
    return params, adapter, request.sequence_field or adapter.spec.inputs.counts.unit_field


def run_discovery(draft_dir: str, module: DiscoveryModule, request: DiscoveryRequest,
                  on_event: Event | None = None, *,
                  min_subsample_units: int = MIN_SUBSAMPLE_UNITS) -> RunInfo:
    """Run discovery on the draft's discovery data and write the run folder (status PROPOSED);
    an existing complete run with the same id is returned unchanged. Stages emit
    ("stage.finished", {stage, status, duration_ms, ...}): check, build_data, run_id, step_<i>
    (with fraction, n_units, n_candidates, n_strong), write. A step whose strength subsamples
    would hold fewer than `min_subsample_units` units is skipped; the last step may not be.
    DiscoveryError (`check_request`'s, and PARAMS_INVALID for too few discovery units) or
    BudgetExceeded on failure."""
    clock = _Clock(on_event or (lambda kind, data: None))
    info, scheme = module.info, request.scheme
    params, adapter, sequence_field = check_request(draft_dir, module, request)
    data_info = data_summary(draft_dir)
    clock.done("check")

    full, n_replicates = build_data(adapter, data_dir(draft_dir), sequence_field)
    n = len(full.unit_keys)
    steps = steps_of(scheme)
    if round(scheme.strength.subsample * prefix_size(steps[-1], n)) < min_subsample_units:
        raise DiscoveryError("PARAMS_INVALID", [
            f"the last step's strength subsamples hold fewer than {min_subsample_units} units "
            f"({n} discovery units)"])
    contract = data_contract_hash(adapter.spec, adapter.definition.logic)
    order = order_units(unit_ids64(full.unit_keys.tolist()), scheme.seed)
    clock.done("build_data", n_units=n)

    recorded = scheme_record(scheme)
    data = {"sha256": data_info["sha256"], "n_units": n, "n_replicates": n_replicates}
    identity = [data["sha256"], contract, info.name, info.version, params, recorded,
                request.max_candidates, sequence_field, min_subsample_units]
    run_id = "r_" + hashlib.sha256(canonical_json(identity)).hexdigest()[:12]
    folder = os.path.join(runs_dir(draft_dir), run_id)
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

    _write_run(folder, run_id, history, scheme, info, params, recorded, request, data, contract,
               sequence_field, min_subsample_units, stop, full)
    clock.done("write")
    return run_info(read_json(os.path.join(folder, RUN_FILE)), reused=False)


def _write_run(folder: str, run_id: str, history: Sequence[_Step], scheme: SchemeRequest,
               info: Any, params: Mapping[str, Any], recorded: Mapping[str, Any],
               request: DiscoveryRequest, data: Mapping[str, Any], contract: str,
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
    run = {"run_id": run_id,
           "module": {"name": info.name, "version": info.version,
                      "uses_profiles": info.uses_profiles},
           "params": dict(params), "scheme": dict(recorded),
           "max_candidates": request.max_candidates, "min_subsample_units": min_subsample_units,
           "sequence_field": sequence_field, "data": dict(data), "data_contract_hash": contract,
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


# --- Editing adapter.yaml (7.5) ----------------------------------------------------------------

def owned_item(item: Any, catalog: bool = False) -> bool:
    """Whether a raw features (or catalog) item is owned by discovery: it has `origin`, or (a
    feature) a learned source."""
    if not isinstance(item, dict):
        return False
    source = item.get("source")
    return "origin" in item or (not catalog and isinstance(source, dict) and "learned" in source)


def _content_end(node: yaml.Node) -> yaml.Mark:
    """Where a node's own text ends (a block collection's end mark lies past what follows)."""
    if isinstance(node, yaml.ScalarNode) or node.flow_style or not node.value:
        return node.end_mark
    last = node.value[-1]
    return _content_end(last[1] if isinstance(last, tuple) else last)


def _dump(data: Any, indent: str, first: str) -> list[str]:
    """The YAML lines of `data`, the first prefixed by `first`, the others by `indent`."""
    text = yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True,
                          width=4096)
    lines = text.splitlines()
    return [first + lines[0]] + [indent + line for line in lines[1:]]


def _item_line(lines: Sequence[str], node: yaml.Node) -> int:
    """The line of the "- " indicator of a block sequence item."""
    line, column = node.start_mark.line, node.start_mark.column
    while not lines[line][:column].lstrip().startswith("-"):
        line, column = line - 1, None
    return line


def edit_yaml(text: str, features: Sequence[Mapping[str, Any]],
              catalog: Sequence[Mapping[str, Any]], block: Mapping[str, Any] | None) -> str:
    """adapter.yaml with every owned features and catalog item and the discovery block removed,
    and `features`, `catalog` and `block` (if not None) added: items after each sequence's
    last item, the block at the end. Every other line is kept byte for byte (I-5).
    DiscoveryError YAML_NOT_EDITABLE for a non-empty flow sequence that would change."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    data = s.load_yaml(text)
    keys = {k.value: (k, v) for k, v in root.value}
    edits: list[tuple[int, int, list[str]]] = []          # [start, end) lines -> lines
    for name, new in (("features", features), ("catalog", catalog)):
        key, seq = keys[name]
        items = data[name]
        owned = [owned_item(x, name == "catalog") for x in items]
        if not any(owned) and not new:
            continue
        if seq.flow_style:
            if items:
                raise DiscoveryError("YAML_NOT_EDITABLE", [
                    f"{name}: write the list in block style (one '- ' item per line) so "
                    "discovered entries can be added and removed"])
            line = seq.start_mark.line
            row = lines[line]
            head = row[:seq.start_mark.column].rstrip() + row[seq.end_mark.column:]
            edits.append((line, line + 1, [head] + [
                x + "\n" for item in new for x in _dump(dict(item), "    ", "  - ")]))
            continue
        starts = [_item_line(lines, node) for node in seq.value]
        ends = [_content_end(node).line + 1 for node in seq.value]
        indent = " " * lines[starts[0]].index("-")
        if all(owned) and not new:
            edits.append((key.start_mark.line, ends[-1], [
                " " * key.start_mark.column + f"{name}: []\n"]))
            continue
        edits += [(a, b, []) for a, b, gone in zip(starts, ends, owned, strict=True) if gone]
        if new:
            edits.append((ends[-1], ends[-1], [x + "\n" for item in new for x in _dump(
                dict(item), indent + "  ", indent + "- ")]))
    if "discovery" in keys:
        key, value = keys["discovery"]
        edits.append((key.start_mark.line, _content_end(value).line + 1, []))
    for start, end, new_lines in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        lines[start:end] = new_lines
    if block is not None:
        lines += [x + "\n" for x in _dump({"discovery": dict(block)}, "", "")]
    return "".join(lines)


# --- apply_run and clear_discovery (7.5) -------------------------------------------------------

def slug(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_") or "x"


def feature_names(keys: Sequence[str], prefix: str) -> dict[str, str]:
    """The feature name of each candidate key (discovery modules spec IA-5): prefix + slug(key),
    cut to 63 characters; a name taken by an earlier key gets the suffix _2, _3, ..."""
    out: dict[str, str] = {}
    for key in keys:
        base = (prefix + slug(key))[:63].rstrip("_")
        name, n = base, 1
        while name in out.values():
            n += 1
            name = f"{base[:63 - len(str(n)) - 1].rstrip('_')}_{n}"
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
                f"the top {selection.n} include WEAK candidates; set include_weak or choose "
                "fewer"])
    elif isinstance(selection, AllStrong):
        weak = selection.include_weak
        keys = [r["key"] for r in rows if weak or r["status"] == "STRONG"]
    else:
        raise DiscoveryError("PARAMS_INVALID", [f"unknown selection {selection!r}"])
    if not keys:
        raise DiscoveryError("CANDIDATE_UNKNOWN", ["the selection holds no candidate"])
    return keys, bool(weak)


def _now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_folder(draft_dir: str, run_id: str) -> str:
    """The folder of a complete run of the draft; DiscoveryError RUN_NOT_FOUND otherwise."""
    folder = os.path.join(runs_dir(draft_dir), str(run_id))
    if not (isinstance(run_id, str) and s.RUN_ID.match(run_id)
            and os.path.isfile(os.path.join(folder, RUN_FILE))):
        raise DiscoveryError("RUN_NOT_FOUND", [f"no run {run_id!r}"])
    return folder


def apply_run(drafts: DraftRepository, draft_id: str, run_id: str, selection: Selection,
              name_prefix: str = "disc_") -> Draft:
    """Write the selected candidates of a run into the draft (one atomic step, under the
    drafts' lock): learned/<feature>.json each, the run's units.u64 and run.json, the owned
    features and catalog entries and the discovery block, replacing those of an earlier run;
    then delete the other runs. DiscoveryError RUN_NOT_FOUND, RUN_STALE, CANDIDATE_UNKNOWN,
    FEATURE_NAME_CLASH or YAML_NOT_EDITABLE (SpecError for an invalid adapter.yaml) with
    nothing changed."""
    if not (isinstance(name_prefix, str) and NAME_PREFIX.match(name_prefix)):
        raise DiscoveryError("PARAMS_INVALID", [
            f"name_prefix: must match {NAME_PREFIX.pattern[:-2]}"])
    with drafts.lock:
        root = drafts.path(draft_id)
        folder = run_folder(root, run_id)
        run = read_json(os.path.join(folder, RUN_FILE))
        found = read_json(os.path.join(folder, CANDIDATES_FILE))
        definition = read_definition(root)
        spec = s.check(definition.spec_text, logic_files=set(definition.logic),
                       reserved=drafts.reserved)
        if run["data_contract_hash"] != data_contract_hash(spec, definition.logic):
            raise DiscoveryError("RUN_STALE", [
                f"run {run_id} read the data stages as they were before the last change of "
                "the inputs, units, channels, drop reasons or params; run discovery again"])
        keys, weak = select(found["candidates"], found["dropped"], selection)
        names = feature_names(keys, name_prefix)
        data = s.load_yaml(definition.spec_text)
        taken = {x.get("name") for x in data["features"] if not owned_item(x)}
        taken_catalog = {x.get("name") for x in data["catalog"] if not owned_item(x, True)}
        clash = [n for n in names.values() if n in taken or n.upper() in taken_catalog]
        if clash:
            raise DiscoveryError("FEATURE_NAME_CLASH", [
                f"{n}: a hand-written feature or catalog entry has this name; choose another "
                "name_prefix" for n in clash])
        rows = {r["key"]: r for r in found["candidates"]}
        learned = [LearnedFeature(feature=names[k], run_id=run_id, canonical_key=k,
                                  label=rows[k]["label"], status=rows[k]["status"],
                                  strength=rows[k]["strength"],
                                  outcome_blind=run["outcome_blind"],
                                  artifact=rows[k]["artifact"]) for k in keys]
        block = render_block(run, {"keys": keys, "include_weak": weak, "at": _now()})
        text = edit_yaml(definition.spec_text,
                         [s.to_data(render_feature(lf, run["sequence_field"]))
                          for lf in learned],
                         [s.to_data(render_catalog(lf)) for lf in learned], block)
        files = {feature_file(lf.feature): json.dumps(lf.to_data(), indent=2, sort_keys=True
                                                      ).encode("utf-8") + b"\n"
                 for lf in learned}
        for name in (UNITS_FILE, RUN_FILE):
            with open(os.path.join(folder, name), "rb") as fh:
                files[f"{run_dir(run_id)}/{name}"] = fh.read()
        draft = drafts.replace_discovered(draft_id, text, files)
        for other in os.listdir(runs_dir(root)):
            if other != run_id and not other.startswith("."):    # ".tmp-*": a run being written
                shutil.rmtree(os.path.join(runs_dir(root), other), ignore_errors=True)
        return draft


def clear_discovery(drafts: DraftRepository, draft_id: str) -> Draft:
    """Remove every owned features and catalog entry, the discovery block and learned/; the
    discovery data and the runs stay."""
    with drafts.lock:
        root = drafts.path(draft_id)
        with open(os.path.join(root, SPEC_FILE), encoding="utf-8") as fh:
            text = fh.read()
        return drafts.replace_discovered(draft_id, edit_yaml(text, [], [], None), {})


# --- Reading runs (service section 9.1) --------------------------------------------------------

def _contract_now(draft_dir: str) -> str | None:
    """The draft's data-contract hash now; None while adapter.yaml fails V-01 .. V-05."""
    try:
        return data_contract_hash(_data_adapter(draft_dir).spec, read_definition(draft_dir).logic)
    except (DiscoveryError, SpecError):
        return None


def discovery_state(drafts: DraftRepository, draft_id: str) -> dict[str, Any]:
    """{data, applied, runs}: the discovery data's summary, the applied run ({run,
    applied_keys, stale}) and every complete run, newest first ({run_id, module, stop,
    consumption, n_candidates, n_strong, applied, stale})."""
    with drafts.lock:
        draft = drafts.get(draft_id)
        root = drafts.path(draft_id)
        contract = _contract_now(root)
        folder = runs_dir(root)
        found = []
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            path = os.path.join(folder, name, RUN_FILE)
            if s.RUN_ID.match(name) and os.path.isfile(path):
                found.append((os.path.getmtime(path), read_json(path)))
    applied = None if draft.discovery is None else draft.discovery["run"]
    runs = [{**dataclasses.asdict(run_info(run, reused=False)),
             "module": {"name": run["module"]["name"], "version": run["module"]["version"]},
             "applied": run["run_id"] == applied,
             "stale": run["data_contract_hash"] != contract}
            for _, run in sorted(found, key=lambda x: (-x[0], x[1]["run_id"]))]
    for run in runs:
        del run["reused"]
    return {"data": draft.discovery_data, "applied": draft.discovery, "runs": runs}


def run_detail(drafts: DraftRepository, draft_id: str, run_id: str,
               name_prefix: str = "disc_") -> dict[str, Any]:
    """What a run's review shows, computed on consumed units only (I-7): its inputs, steps and
    consumption, and a row per candidate (the kept ones in final order, then the dropped
    ones) with the feature name applying it would give. RUN_NOT_FOUND for an unknown run."""
    with drafts.lock:
        root = drafts.path(draft_id)
        folder = run_folder(root, run_id)
        run = read_json(os.path.join(folder, RUN_FILE))
        found = read_json(os.path.join(folder, CANDIDATES_FILE))
        contract = _contract_now(root)
        applied = drafts.get(draft_id).discovery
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
    return {"run_id": run_id, "module": {"name": run["module"]["name"],
                                         "version": run["module"]["version"]},
            "params": run["params"], "scheme": run["scheme"],
            "sequence_field": run["sequence_field"], "data": run["data"],
            "consumption": run["consumption"], "steps": steps, "candidates": rows,
            "diagnostics": found["diagnostics"], "outcome_blind": run["outcome_blind"],
            "applied": applied is not None and applied["run"] == run_id,
            "stale": run["data_contract_hash"] != contract}
