"""Layer 2: what a worker executes. Plain functions of picklable arguments, so they run in a
child process as well as in a thread.

`run_specs` is the job; a job is any `target(ds, specs, emit) -> [(spec_id, ResultSet)]`, so
tests can substitute one (`app.create_app(..., job_target=...)`).

`worker` is the entry point of `jobs.run_isolated`'s child process; TASKS are what it runs for
stored adapters (adapter builder spec section 6), each `task(payload, emit) -> result` of plain
data, imported only in the child, so the service process never loads Starlark. The planner and
`convert` are imported where a run needs them, so a worker starts without them.
"""
from __future__ import annotations

import importlib
import math
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from multiprocessing.reduction import ForkingPickler
from typing import Any

from core.types import AnalysisSpec, InvalidDataset, ReplicatedCounts, ResultSet
from data import specs as data_specs

from . import models as m

Emit = Callable[[str, Mapping[str, Any]], None]
Target = Callable[[ReplicatedCounts, Sequence[AnalysisSpec], Emit], list[tuple[str, ResultSet]]]


def run_specs(ds: ReplicatedCounts, specs: Sequence[AnalysisSpec],
              emit: Emit) -> list[tuple[str, ResultSet]]:
    """[(spec_id, ResultSet)] of `planner.run` on every spec, in order. Emits `task.finished`
    after each planner node and `spec.finished` after each spec."""
    from core import planner

    from . import convert
    out = []
    for spec in specs:
        sid = data_specs.spec_id(spec)
        rs = planner.run(ds, spec, on_event=lambda o, sid=sid: emit("task.finished",
                                                                    convert.task_event(sid, o)))
        out.append((sid, rs))
        emit("spec.finished", m.EventSpecFinished(spec_id=sid).model_dump())
    return out


def attempt(target: Target, ds: ReplicatedCounts, specs: Sequence[AnalysisSpec],
            emit: Emit) -> tuple[list[tuple[str, ResultSet]] | None, m.Problem | None]:
    """(results, None), or (None, the Problem of the exception the job raised)."""
    from . import convert
    try:
        return target(ds, specs, emit), None
    except Exception as exc:                # noqa: BLE001 - every failure becomes a Problem
        return None, convert.problem(exc)


def child(target: Target, ds: ReplicatedCounts, specs: Sequence[AnalysisSpec],
          queue: Any) -> None:
    """Entry point of a worker process: puts ("event", name, data) per event, then
    ("done", results, problem)."""
    results, problem = attempt(target, ds, specs,
                               lambda name, data: queue.put(("event", name, dict(data))))
    queue.put(("done", results, problem))


# --- Isolated tasks (stored adapters) ----------------------------------------------------------

def build_task(payload: Mapping[str, Any], emit: Emit) -> tuple:
    """(dataset, QC report) of `assemble.build` on payload["manifest"] (a loaded Manifest),
    with the stored adapters of payload["home"]."""
    from data import assemble
    from data.adapters import base
    base.use_store(payload["home"])
    result = assemble.build(payload["manifest"])
    return result.dataset, result.qc


def validate_task(payload: Mapping[str, Any], emit: Emit) -> Any:
    """`build.validate.validate` of payload["draft_dir"] as (name, version), events to emit."""
    from data.adapters import base
    from data.adapters.build import validate
    base.use_store(payload["home"])
    return validate.validate(payload["draft_dir"], name=payload["name"],
                             version=payload["version"], reserved=base.builtins(),
                             on_event=emit)


def preview_task(payload: Mapping[str, Any], emit: Emit) -> Any:
    """`build.preview.preview_feature` of payload["feature"] on a draft's fixture."""
    from data.adapters import base
    from data.adapters.build import preview
    base.use_store(payload["home"])
    return preview.preview_feature(payload["draft_dir"], payload["feature"],
                                   payload["n_units"], reserved=base.builtins())


def discover_task(payload: Mapping[str, Any], emit: Emit) -> Any:
    """`build.discover.run_discovery` of payload["request"] on a draft with the discovery
    module named payload["module"] (the test doubles too if payload["testing"])."""
    from data.adapters import base
    from data.adapters.build import discover
    from data.discovery.registry import get_discovery_module
    base.use_store(payload["home"])
    module = get_discovery_module(payload["module"], testing=payload["testing"])
    return discover.run_discovery(payload["draft_dir"], module, payload["request"],
                                  on_event=emit)


def hooks_task(payload: Mapping[str, Any], emit: Emit) -> list:
    """A Starlark hook of the definition in payload["root"] (which must still have
    payload["definition_hash"]) called on payload["args"]."""
    from data.adapters.load.adapter import local_hooks
    from data.adapters.utils.definition import read_definition
    from data.adapters.utils.errors import DefinitionModified
    definition = read_definition(payload["root"])
    if definition.definition_hash != payload["definition_hash"]:
        raise DefinitionModified([f"{payload['root']}: definition changed while in use"])
    return local_hooks(definition, payload["params"], payload["fn"], payload["args"],
                       payload["ids"], payload["arity"])


TASKS: dict[str, Callable[[Mapping[str, Any], Emit], Any]] = {
    "build": build_task, "validate": validate_task, "preview": preview_task,
    "discover": discover_task, "hooks": hooks_task}


def resolve_task(task: str) -> Callable[[Mapping[str, Any], Emit], Any]:
    """A TASKS name, or "module:function" (tests)."""
    if task in TASKS:
        return TASKS[task]
    module, _, name = task.partition(":")
    return getattr(importlib.import_module(module), name)


def _reduce_invalid_dataset(err: InvalidDataset) -> tuple:
    return InvalidDataset, (err.violations,)


def _set_posix_limits(cpu_seconds: float, memory_mb: float) -> None:
    """RLIMIT_CPU and RLIMIT_AS for what the task uses from now on (interpreter start-up is not
    charged)."""
    import resource
    import psutil
    used = resource.getrusage(resource.RUSAGE_SELF)
    cpu = math.ceil(used.ru_utime + used.ru_stime + cpu_seconds)
    vms = psutil.Process().memory_info().vms + int(memory_mb * 2 ** 20)
    for limit, value in ((resource.RLIMIT_CPU, cpu), (resource.RLIMIT_AS, vms)):
        _, hard = resource.getrlimit(limit)
        resource.setrlimit(limit, (value if hard == resource.RLIM_INFINITY else min(value, hard),
                                   hard))


def worker(task: str, payload: Mapping[str, Any], limits: Any, result_path: str,
           stderr_path: str, queue: Any) -> None:
    """Entry point of an isolated worker. Sends ("ready",) once set up, then ("event", name,
    data) per event; writes ("ok", result), ("error", exception) or ("limit", kind, used) to
    result_path (atomically) before it exits."""
    err = open(stderr_path, "w", encoding="utf-8", buffering=1)      # noqa: SIM115
    os.dup2(err.fileno(), 2)            # native code (Starlark) writes to fd 2 as well
    sys.stderr = err
    ForkingPickler.register(InvalidDataset, _reduce_invalid_dataset)
    if os.name == "posix":
        _set_posix_limits(limits.cpu_seconds, limits.memory_mb)
    queue.put(("ready",))
    try:
        out: tuple = ("ok", resolve_task(task)(
            payload, lambda name, data: queue.put(("event", name, dict(data)))))
    except MemoryError:
        out = ("limit", "MEMORY", None)
    except Exception as exc:            # noqa: BLE001 - re-raised in the parent
        out = ("error", exc)
    try:
        data = bytes(ForkingPickler.dumps(out))
    except Exception as exc:            # noqa: BLE001 - an unpicklable result or exception
        data = bytes(ForkingPickler.dumps(("error", RuntimeError(
            f"the worker's {out[0]} cannot be sent back: {type(exc).__name__}: {exc}"))))
    if len(data) > limits.max_result_mb * 2 ** 20:
        data = bytes(ForkingPickler.dumps(("limit", "RESULT", len(data) / 2 ** 20)))
    with open(result_path + ".tmp", "wb") as fh:
        fh.write(data)
    os.replace(result_path + ".tmp", result_path)
    queue.close()
    queue.join_thread()
