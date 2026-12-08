"""Layer 2: the run queue, the executors and cancellation; isolated workers for stored adapters
and feature specs; the builder's validation jobs and the discovery jobs on datasets
(docs/ADAPTER_BUILDER_SPEC_CHANGES.md, docs/DATA_SPEC_CHANGES.md DS-24).

One FIFO queue; at most `max_concurrent` runs are RUNNING. Status changes happen under the
registry lock together with their `run.status` event: QUEUED -> RUNNING -> SUCCEEDED, FAILED or
CANCELLED, or QUEUED -> CANCELLED. The event log is closed after the terminal status.

An executor starts a job and reports back through two callbacks, `on_event(name, data)` and
`on_done(results, problem)`. `ProcessExecutor` (default) runs it in a child process and can
cancel it by terminating the process; `InlineExecutor` runs it in a thread (tests) and cannot
cancel a running job.

`run_isolated` runs one task of `runner.TASKS` (a build, validation, preview, discovery or
hook call of a stored adapter) in a fresh process under WorkerLimits and returns its result;
the child's own exception is re-raised here unchanged. Limits apply to the task, not to the
interpreter's start-up: the parent takes the child's CPU time and resident memory when it
reports ready and polls them every POLL_SECONDS (psutil, on every platform); on POSIX the child
also sets RLIMIT_CPU and RLIMIT_AS. A breach kills the child: LimitExceeded. A child that exits
without a result: WorkerFailed with the tail of its stderr.
"""
from __future__ import annotations

import collections
import dataclasses
import multiprocessing
import os
import pickle
import queue
import signal
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import psutil

from core.types import AnalysisSpec, ReplicatedCounts
from data import discovery_runs, export

from . import convert, runner
from . import models as m
from .config import ServiceConfig
from .errors import Conflict, JobActive, LimitExceeded, WorkerFailed
from .registry import JobEntry, Registry, RunEntry, now

OnEvent = Callable[[str, Mapping[str, Any]], None]
OnDone = Callable[[list | None, m.Problem | None], None]
POLL_SECONDS = 0.2


class InlineExecutor:
    """Runs a job in a daemon thread of this process."""
    can_cancel_running = False

    def start(self, target: runner.Target, ds: ReplicatedCounts,
              specs: Sequence[AnalysisSpec], on_event: OnEvent, on_done: OnDone) -> None:
        def work() -> None:
            on_done(*runner.attempt(target, ds, specs, on_event))
        threading.Thread(target=work, name="service-job", daemon=True).start()


class ProcessHandle:
    """A running child process and the thread that pumps its queue into the callbacks."""

    def __init__(self, process: Any, pump: threading.Thread):
        self.process, self.pump = process, pump

    @property
    def pid(self) -> int:
        return self.process.pid

    def cancel(self) -> None:
        """Terminate the child and wait until it is gone."""
        self.process.terminate()
        self.process.join()


class ProcessExecutor:
    """Runs a job in a child process (spawn). Events come back over a multiprocessing queue,
    the ResultSets pickled. A child that dies without reporting fails its run."""
    can_cancel_running = True

    def __init__(self) -> None:
        self._context = multiprocessing.get_context("spawn")

    def start(self, target: runner.Target, ds: ReplicatedCounts,
              specs: Sequence[AnalysisSpec], on_event: OnEvent, on_done: OnDone) -> ProcessHandle:
        q = self._context.Queue()
        process = self._context.Process(target=runner.child, args=(target, ds, specs, q),
                                        name="service-job", daemon=True)
        process.start()
        pump = threading.Thread(target=self._pump, args=(process, q, on_event, on_done),
                                name="service-job-pump", daemon=True)
        pump.start()
        return ProcessHandle(process, pump)

    @staticmethod
    def _pump(process: Any, q: Any, on_event: OnEvent, on_done: OnDone) -> None:
        while True:
            try:
                item = q.get(timeout=POLL_SECONDS)
            except queue.Empty:
                if process.is_alive():
                    continue
                try:                        # anything flushed just before the exit
                    item = q.get(timeout=POLL_SECONDS)
                except queue.Empty:
                    process.join()
                    on_done(None, convert.problem(RuntimeError(
                        f"the worker process exited with code {process.exitcode}")))
                    return
            if item[0] == "event":
                on_event(item[1], item[2])
            else:
                process.join()
                on_done(item[1], item[2])
                return


class JobManager:
    def __init__(self, registry: Registry, executor: InlineExecutor | ProcessExecutor,
                 max_concurrent: int = 1, target: runner.Target = runner.run_specs):
        self.registry, self.executor = registry, executor
        self.max_concurrent, self.target = max_concurrent, target
        self._queue: collections.deque[str] = collections.deque()
        self._running: set[str] = set()

    # --- Status changes (always under the registry lock) --------------------------------------

    def _set_status(self, entry: RunEntry, status: str) -> None:
        entry.dto.status = status
        if status == "RUNNING":
            entry.dto.started_at = now()
        if status in m.TERMINAL:
            entry.dto.finished_at = now()
            entry.dto.progress.current = None
            entry.handle = None
        entry.events.append("run.status", m.EventRunStatus(status=status).model_dump())
        if status in m.TERMINAL:
            entry.events.close()

    # --- Queue ---------------------------------------------------------------------------------

    def submit(self, run_id: str) -> m.Run:
        """Queue a registered run; returns it as QUEUED (it may start at once)."""
        with self.registry.lock:
            entry = self.registry.get_run(run_id)
            self._set_status(entry, "QUEUED")
            self._queue.append(run_id)
            queued = entry.dto.model_copy(deep=True)
        self._dispatch()
        return queued

    def _dispatch(self) -> None:
        """Start queued runs while fewer than max_concurrent are RUNNING."""
        starting = []
        with self.registry.lock:
            while self._queue and len(self._running) < self.max_concurrent:
                run_id = self._queue.popleft()
                entry = self.registry.get_run(run_id)
                self._running.add(run_id)
                self._set_status(entry, "RUNNING")
                starting.append(entry)
        for entry in starting:
            self._launch(entry)

    def _launch(self, entry: RunEntry) -> None:
        """Start a RUNNING run's job; a job that cannot be started fails its run."""
        run_id = entry.dto.id
        try:
            handle = self.executor.start(
                self.target, (entry.build or entry.dataset.build).dataset, entry.specs,
                on_event=lambda name, data: self._event(run_id, name, data),
                on_done=lambda results, problem: self._done(run_id, results, problem))
        except Exception as exc:            # noqa: BLE001 - e.g. the worker cannot be spawned
            self._done(run_id, None, convert.problem(exc))
            return
        with self.registry.lock:
            cancelled = entry.dto.status == "CANCELLED"       # cancelled while starting
            if not cancelled and entry.dto.status == "RUNNING":
                entry.handle = handle
        if cancelled and handle is not None:
            handle.cancel()

    # --- Callbacks from the executor -----------------------------------------------------------

    def _event(self, run_id: str, name: str, data: Mapping[str, Any]) -> None:
        with self.registry.lock:
            entry = self.registry.get_run(run_id)
            if entry.dto.status != "RUNNING":
                return
            progress = entry.dto.progress
            if name == "task.finished":
                progress.tasks_done += 1
                progress.current = m.CurrentTask(spec_id=data["spec_id"], task=data["task"],
                                                 hypothesis=data["hypothesis"])
            elif name == "spec.finished":
                progress.specs_done += 1
            entry.events.append(name, data)

    def _done(self, run_id: str, results: list | None, problem: m.Problem | None) -> None:
        with self.registry.lock:
            entry = self.registry.get_run(run_id)
        tables = record = None
        if problem is None:
            try:
                dataset = entry.dataset
                build = entry.build or dataset.build
                hit = dataset.build_hit if entry.build is None else entry.build_hit
                tables = export.run_tables(results, dataset.manifest.dataset_id, build.qc)
                record = export.run_record(dataset.manifest, build, entry.specs,
                                           [rs for _, rs in results], build_hit=hit)
                snapshot = dataset.dto.snapshot
                record["snapshot"] = {"id": snapshot.id, "origin": snapshot.origin}
            except Exception as exc:        # noqa: BLE001 - becomes the run's error
                problem = convert.problem(exc)
        with self.registry.lock:
            self._running.discard(run_id)
            if entry.dto.status == "RUNNING":                 # not cancelled meanwhile
                if problem is not None:
                    entry.events.append("run.error", problem.model_dump())
                    entry.dto.error = problem
                    self._set_status(entry, "FAILED")
                else:
                    entry.results, entry.tables, entry.record = results, tables, record
                    self._set_status(entry, "SUCCEEDED")
        self._dispatch()

    # --- Cancellation and shutdown -------------------------------------------------------------

    def cancel(self, run_id: str) -> m.Run:
        """A QUEUED run leaves the queue; a RUNNING run's job is stopped (Conflict if the
        executor cannot). Conflict for a finished run. Returns the CANCELLED run."""
        with self.registry.lock:
            entry = self.registry.get_run(run_id)
            status = entry.dto.status
            if status in m.TERMINAL:
                raise Conflict(f"run {run_id!r} is already {status}")
            handle = None
            if status == "QUEUED":
                self._queue.remove(run_id)
            else:
                if not self.executor.can_cancel_running:
                    raise Conflict(f"run {run_id!r} is RUNNING and this executor cannot "
                                   "cancel a running job")
                handle = entry.handle
                self._running.discard(run_id)
            self._set_status(entry, "CANCELLED")
            cancelled = entry.dto.model_copy(deep=True)
        if handle is not None:
            handle.cancel()
        self._dispatch()
        return cancelled

    def shutdown(self) -> None:
        """Empty the queue and stop every running job that can be stopped."""
        with self.registry.lock:
            self._queue.clear()
            handles = [self.registry.get_run(r).handle for r in self._running]
        for handle in handles:
            if handle is not None:
                handle.cancel()


# --- Isolated workers (adapter builder spec section 6) -----------------------------------------

STDERR_TAIL = 4096


@dataclass(frozen=True)
class WorkerLimits:
    cpu_seconds: float = 600.0
    memory_mb: float = 4096.0
    wall_seconds: float = 900.0
    max_result_mb: float = 2048.0

    @classmethod
    def of(cls, config: ServiceConfig) -> WorkerLimits:
        return cls(cpu_seconds=config.worker_cpu_seconds, memory_mb=config.worker_memory_mb,
                   wall_seconds=config.worker_wall_seconds,
                   max_result_mb=config.worker_max_result_mb)


def _tail(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, os.path.getsize(path) - STDERR_TAIL))
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _drain(q: Any, on_event: OnEvent | None, ready: list[bool]) -> None:
    while True:
        try:
            item = q.get_nowait()
        except (queue.Empty, OSError, EOFError, ValueError):
            return
        if item[0] == "ready":
            ready[0] = True
        elif on_event is not None:
            on_event(item[1], item[2])


def run_isolated(task: str, payload: Mapping[str, Any], limits: WorkerLimits = WorkerLimits(),
                 on_event: OnEvent | None = None) -> Any:
    """The result of `runner.TASKS[task](payload, emit)` run in a fresh spawned process (a
    "module:function" task for tests). Events the task emits reach `on_event` while it runs.
    LimitExceeded (kind CPU, MEMORY or WALL; a result above max_result_mb counts as MEMORY),
    WorkerFailed for an exit without a result, or the task's own exception."""
    context = multiprocessing.get_context("spawn")
    with tempfile.TemporaryDirectory(prefix="worker-") as tmp:
        result_path = os.path.join(tmp, "result.pickle")
        stderr_path = os.path.join(tmp, "stderr.txt")
        q = context.Queue()
        process = context.Process(target=runner.worker, name="service-worker", daemon=True,
                                  args=(task, dict(payload), limits, result_path, stderr_path, q))
        process.start()
        start, ready, baseline, breach = time.monotonic(), [False], None, None
        try:
            child = psutil.Process(process.pid)
            while process.is_alive():
                process.join(POLL_SECONDS)
                _drain(q, on_event, ready)
                if not process.is_alive():
                    break
                wall = time.monotonic() - start
                if wall > limits.wall_seconds:
                    breach = ("WALL", limits.wall_seconds, wall)
                    break
                if not ready[0]:
                    continue
                try:
                    cpu = sum(child.cpu_times()[:2])
                    rss = child.memory_info().rss / 2 ** 20
                except psutil.Error:          # exited between the checks
                    continue
                if baseline is None:
                    baseline = (cpu, rss)
                elif cpu - baseline[0] > limits.cpu_seconds:
                    breach = ("CPU", limits.cpu_seconds, cpu - baseline[0])
                    break
                elif rss - baseline[1] > limits.memory_mb:
                    breach = ("MEMORY", limits.memory_mb, rss - baseline[1])
                    break
        except psutil.NoSuchProcess:
            pass                                # exited before the watchdog started
        finally:
            if process.is_alive():
                process.kill()
            process.join()
            _drain(q, on_event, ready)
            q.close()
        if breach is not None:
            raise LimitExceeded(*breach, what=f"the {task} worker")
        if not os.path.exists(result_path):
            code = process.exitcode
            if os.name == "posix" and code == -getattr(signal, "SIGXCPU", 0):
                raise LimitExceeded("CPU", limits.cpu_seconds, limits.cpu_seconds,
                                    what=f"the {task} worker")
            raise WorkerFailed(code, _tail(stderr_path))
        with open(result_path, "rb") as fh:
            out = pickle.load(fh)
    if out[0] == "ok":
        return out[1]
    if out[0] == "limit":
        kind, used = out[1], out[2]
        if kind == "RESULT":
            raise LimitExceeded("MEMORY", limits.max_result_mb, used,
                                what=f"the {task} worker's result")
        raise LimitExceeded(kind, limits.memory_mb, limits.memory_mb if used is None else used,
                            what=f"the {task} worker")
    raise out[1]


def homes() -> dict[str, str]:
    """The stores this process serves, as a worker payload's homes (`runner.use_stores`)."""
    from data import learned
    from data.adapters import base
    from data.features import load as features
    return {"home": base.repository().home, "learned_home": learned.home(),
            "featurespec_home": features.home(), "discovery_home": discovery_runs.home()}


def isolated_hooks(limits: WorkerLimits) -> Callable[..., list]:
    """A load.adapter.HookCaller that calls Starlark hooks in a worker (the service never
    loads Starlark itself)."""
    def call(definition: Any, params: Mapping[str, Any], fn: str, args: Sequence[Any],
             ids: Sequence[str] | None, arity: int) -> list:
        return run_isolated("hooks", {"root": definition.root,
                                      "definition_hash": definition.definition_hash,
                                      "params": dict(params), "fn": fn, "args": list(args),
                                      "ids": None if ids is None else list(ids),
                                      "arity": arity}, limits)
    return call


# --- Builder and discovery jobs ----------------------------------------------------------------

class SubjectJobs:
    """Jobs of a subject (a draft or a dataset): at most one active job per subject, each run
    by a thread of this process that waits for its worker. Events: job.status,
    stage.finished, check.finished (validate), job.error."""

    def __init__(self, registry: Registry, limits: WorkerLimits,
                 run: Callable[..., Any] = run_isolated):
        self.registry, self.limits, self._run = registry, limits, run

    def _status(self, entry: JobEntry, status: str) -> None:
        entry.status = status
        entry.events.append("job.status", m.EventJobStatus(status=status).model_dump())
        if status in m.TERMINAL:
            entry.events.close()

    def _start(self, subject: str, kind: str, busy_error: type[Conflict],
               work: Callable[..., None], *args: Any) -> str:
        """Register a RUNNING job of the subject and run `work(entry, *args)` in a thread; the
        job id. `busy_error` while another job of the subject runs."""
        with self.registry.lock:
            busy = self.registry.active_job(subject)
            if busy is not None:
                raise busy_error(f"{subject!r} has a running job {busy.id!r}")
            entry = JobEntry(id=self.registry.new_id("job_"), kind=kind, subject=subject)
            self.registry.add_job(entry)
            self._status(entry, "RUNNING")
        threading.Thread(target=work, args=(entry, *args), name=f"service-{kind}-job",
                         daemon=True).start()
        return entry.id

    def _event(self, entry: JobEntry) -> OnEvent:
        def event(name: str, data: Mapping[str, Any]) -> None:
            with self.registry.lock:
                entry.events.append(name, data)
        return event

    def _finish(self, entry: JobEntry, problem: m.Problem | None, result: Any = None) -> None:
        with self.registry.lock:
            if problem is not None:
                entry.problem = problem
                entry.events.append("job.error", problem.model_dump())
            else:
                entry.result = result
            self._status(entry, "FAILED" if problem is not None else "SUCCEEDED")


class BuilderJobs(SubjectJobs):
    """Validation jobs (kind "validate") of the drafts of one repository: adapter drafts (task
    "validate") or feature spec drafts (task "validate_features"). The report is stored with
    the draft (`save_validation`)."""

    def __init__(self, registry: Registry, drafts: Any, home: str, limits: WorkerLimits,
                 run: Callable[..., Any] = run_isolated, *, task: str = "validate",
                 payload: Mapping[str, Any] | None = None):
        super().__init__(registry, limits, run)
        self.drafts, self.home, self.task = drafts, home, task
        self.payload = dict(payload or {})

    def validate(self, draft_id: str) -> str:
        """Start validating a draft; the job id. DraftNotFound for an unknown draft, Conflict
        while another job of the draft runs."""
        draft = self.drafts.get(draft_id)
        return self._start(draft_id, "validate", Conflict, self._work, draft)

    def _work(self, entry: JobEntry, draft: Any) -> None:
        payload = {**self.payload, "draft_dir": self.drafts.path(draft.id), "name": draft.name,
                   "version": draft.version, "home": self.home}
        problem = None
        try:
            report = convert.validation_report(
                self._run(self.task, payload, self.limits, on_event=self._event(entry)))
        except Exception as exc:            # noqa: BLE001 - the worker failed: a failed report
            problem = convert.problem(exc)
            report = m.ValidationReport(content_hash=draft.content_hash, ok=False,
                                        problems=[problem], warnings=[], stages=[],
                                        conformance=[], dataset=None, qc=None)
        try:
            self.drafts.save_validation(draft.id, job_id=entry.id,
                                        content_hash=report.content_hash, ok=report.ok,
                                        report=report.model_dump())
        except Exception as exc:            # noqa: BLE001 - e.g. the draft was deleted
            problem = problem or convert.problem(exc)
        self._finish(entry, problem)


class DatasetJobs(SubjectJobs):
    """Jobs on a registered dataset (separation spec 6.4, 9.1): a discovery run (kind
    "discover", result {run_id, reused}) and step discovery (kind "step_discovery", result
    {learned_set}). Each holds the dataset's snapshot materialized (`materialized(dataset)`,
    a context manager of its loaded Manifest) while its worker runs; `homes` are the stores
    the worker uses."""

    def __init__(self, registry: Registry, limits: WorkerLimits, homes: Mapping[str, Any],
                 materialized: Callable[[Any], Any], run: Callable[..., Any] = run_isolated):
        super().__init__(registry, limits, run)
        self.homes, self.materialized = dict(homes), materialized

    def discover(self, dataset: Any, module: str, request: discovery_runs.DiscoveryRequest,
                 testing: bool) -> str:
        """Start a discovery run on a registered dataset with the discovery module `module`
        (the test doubles too if `testing`); the job id. The request is checked by the caller.
        JobActive while another job of the dataset runs."""
        return self._start(dataset.dto.id, "discover", JobActive, self._discover, dataset,
                           module, request, testing)

    def _discover(self, entry: JobEntry, dataset: Any, module: str,
                  request: discovery_runs.DiscoveryRequest, testing: bool) -> None:
        """Run discovery in a worker whose wall limit is steps x (b + 1) x
        max_seconds_per_call + 600 s (its CPU limit at least as much). Over the wall limit:
        DISCOVERY_BUDGET_EXCEEDED."""
        calls = len(discovery_runs.steps_of(request.scheme)) * (request.scheme.strength.b + 1)
        wall = calls * request.max_seconds_per_call + 600.0
        limits = dataclasses.replace(self.limits, wall_seconds=wall,
                                     cpu_seconds=max(self.limits.cpu_seconds, wall))
        problem, result = None, None
        try:
            with self.materialized(dataset) as loaded:
                info = self._run("discover", {**self.homes, "manifest": loaded,
                                              "module": module, "testing": testing,
                                              "request": request},
                                 limits, on_event=self._event(entry))
            result = {"run_id": info.run_id, "reused": info.reused}
        except LimitExceeded as exc:
            problem = convert.problem(exc)
            if exc.kind == "WALL":
                problem = problem.model_copy(update={
                    "code": "DISCOVERY_BUDGET_EXCEEDED", "title": "Discovery budget exceeded"})
        except Exception as exc:            # noqa: BLE001 - every failure becomes a job.error
            problem = convert.problem(exc)
        self._finish(entry, problem, result)

    def step_discovery(self, dataset: Any, spec: Any) -> str:
        """Start step discovery (`data.stepdiscovery`) on a workflow_runs dataset; the job id
        (result {learned_set}). JobActive while another job of the dataset runs."""
        return self._start(dataset.dto.id, "step_discovery", JobActive, self._steps, dataset,
                           spec)

    def _steps(self, entry: JobEntry, dataset: Any, spec: Any) -> None:
        problem, result = None, None
        try:
            with self.materialized(dataset) as loaded:
                found = self._run("step_discovery", {**self.homes, "manifest": loaded,
                                                     "spec": spec}, self.limits,
                                  on_event=self._event(entry))
            result = {"learned_set": found}
        except Exception as exc:            # noqa: BLE001 - every failure becomes a job.error
            problem = convert.problem(exc)
        self._finish(entry, problem, result)
