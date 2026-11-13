"""Layer 2: the run queue, the executors and cancellation.

One FIFO queue; at most `max_concurrent` runs are RUNNING. Status changes happen under the
registry lock together with their `run.status` event: QUEUED -> RUNNING -> SUCCEEDED, FAILED or
CANCELLED, or QUEUED -> CANCELLED. The event log is closed after the terminal status.

An executor starts a job and reports back through two callbacks, `on_event(name, data)` and
`on_done(results, problem)`. `ProcessExecutor` (default) runs it in a child process and can
cancel it by terminating the process; `InlineExecutor` runs it in a thread (tests) and cannot
cancel a running job.
"""
from __future__ import annotations

import collections
import multiprocessing
import queue
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.types import AnalysisSpec, ReplicatedCounts
from data import export

from . import convert, runner
from . import models as m
from .errors import Conflict
from .registry import Registry, RunEntry, now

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
                self.target, entry.dataset.build.dataset, entry.specs,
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
                tables = export.run_tables(results, dataset.manifest.dataset_id,
                                           dataset.build.qc)
                record = export.run_record(dataset.manifest, dataset.build, entry.specs,
                                           [rs for _, rs in results],
                                           build_hit=dataset.build_hit)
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
