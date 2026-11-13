"""Layer 2: what a worker executes. Plain functions of picklable arguments, so they run in a
child process as well as in a thread.

`run_specs` is the job; a job is any `target(ds, specs, emit) -> [(spec_id, ResultSet)]`, so
tests can substitute one (`app.create_app(..., job_target=...)`).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core import planner
from core.types import AnalysisSpec, ReplicatedCounts, ResultSet
from data import specs as data_specs

from . import convert
from . import models as m

Emit = Callable[[str, Mapping[str, Any]], None]
Target = Callable[[ReplicatedCounts, Sequence[AnalysisSpec], Emit], list[tuple[str, ResultSet]]]


def run_specs(ds: ReplicatedCounts, specs: Sequence[AnalysisSpec],
              emit: Emit) -> list[tuple[str, ResultSet]]:
    """[(spec_id, ResultSet)] of `planner.run` on every spec, in order. Emits `task.finished`
    after each planner node and `spec.finished` after each spec."""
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
