"""Layer 1: one task per perturbation on a process pool, with a per-worker memory cap.

The natural unit of this analysis is the perturbation: each task builds its own slice from the
persisted index and shares no state, which is what makes a process pool safe here. Replicates
within a perturbation are *not* parallelised — they share the perturbation's slice, and
splitting them across processes would rebuild that slice once per replicate.

The memory cap is not a limit the operating system enforces; it is a check a worker makes at
its own function boundaries (`check_memory`). A single accidental densification then raises
`MemoryCapExceeded` in that worker and the task fails, rather than the machine swapping to a
halt. For hard isolation of untrusted work the framework's `service.jobs.run_isolated` spawns a
watched child; this analysis runs its own code, so a cooperative check is the right weight.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, TypeVar

import psutil

from .errors import MemoryCapExceeded

T = TypeVar("T")

#: Resident memory a worker may use before it stops itself, in MiB. Chosen for the 32 GB
#: analysis machine with eight workers: eight times this plus the parent's own index leaves
#: room for the page cache the backed h5ad reads rely on.
DEFAULT_MEMORY_CAP_MB = 3000.0

#: The share of the machine's memory a phase may use when it asks for the whole machine.
#: The rest is for the page cache, which an h5ad read leans on heavily, and for the parent.
DEFAULT_MEMORY_SHARE = 0.75

_CAP: list[float] = [DEFAULT_MEMORY_CAP_MB]


def set_memory_cap(cap_mb: float) -> None:
    """Set this process's cap. Called in the worker initialiser and by tests."""
    _CAP[0] = float(cap_mb)


def machine_cap_mb(share: float = DEFAULT_MEMORY_SHARE) -> float:
    """A memory cap for a phase that has the machine to itself.

    `DEFAULT_MEMORY_CAP_MB` is a *worker* budget: the right size for one of several processes
    in a pool. A phase that runs its scorer calls serially has the whole machine, and capping
    it at a worker's share would stop a call the machine can comfortably run. This is the cap
    such a phase should set, and `--memory-cap-mb 0` is how its command line asks for it.
    """
    return float(psutil.virtual_memory().total / 2 ** 20 * share)


def resident_mb() -> float:
    """This process's resident set size in MiB."""
    return psutil.Process().memory_info().rss / 2 ** 20


def check_memory(where: str) -> None:
    """Raise `MemoryCapExceeded` if this process is over its cap. Call at the boundaries of
    functions that touch a matrix, so an accidental densification fails fast."""
    used = resident_mb()
    if used > _CAP[0]:
        raise MemoryCapExceeded(used, _CAP[0], where)


def default_workers(memory_cap_mb: float = DEFAULT_MEMORY_CAP_MB,
                    reserve_mb: float = 4000.0) -> int:
    """As many workers as the machine's cores and memory allow, at least one.

    `reserve_mb` is left for the parent process and the page cache; the rest is divided by the
    cap, and the result is capped at the core count.
    """
    if os.environ.get("VCC_WORKERS"):
        return max(1, int(os.environ["VCC_WORKERS"]))
    available = psutil.virtual_memory().total / 2 ** 20 - reserve_mb
    by_memory = int(available // max(memory_cap_mb, 1.0))
    return max(1, min(os.cpu_count() or 1, by_memory))


@dataclass(frozen=True)
class TaskResult:
    """What one perturbation's task produced, or why it failed.

    A failure is carried rather than raised, so one bad perturbation does not lose the other
    149; `run.py` writes the failures into the manifest's notes and the run reports them.
    """

    key: str
    value: Any = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def _initialise(cap_mb: float) -> None:
    set_memory_cap(cap_mb)


def map_perturbations[T](function: Callable[[str], T], keys: Sequence[str], workers: int,
                      memory_cap_mb: float = DEFAULT_MEMORY_CAP_MB,
                      ordered: bool = True) -> Iterator[TaskResult]:
    """Run `function(key)` for every key, yielding a `TaskResult` each.

    `function` must be importable by name in a fresh interpreter (the pool starts with the
    "spawn" method on every platform), so it is a module-level function taking the key and
    reading everything else from the persisted index.

    With `workers <= 1` the work runs in this process, which is what the tests and `--serial`
    use: the same code path, without a pool to debug through.
    """
    if workers <= 1:
        results = (_call(function, key) for key in keys)
        yield from (results if not ordered else sorted(results, key=lambda r: r.key))
        return
    with ProcessPoolExecutor(max_workers=workers, initializer=_initialise,
                             initargs=(memory_cap_mb,)) as pool:
        futures = {pool.submit(_call, function, key): key for key in keys}
        collected: list[TaskResult] = []
        for future in as_completed(futures):
            key = futures[future]
            try:
                result = future.result()
            except Exception as error:
                result = TaskResult(key=key, error=f"{type(error).__name__}: {error}")
            if ordered:
                collected.append(result)
            else:
                yield result
        if ordered:
            yield from sorted(collected, key=lambda r: r.key)


def _call[T](function: Callable[[str], T], key: str) -> TaskResult:
    """One task, with its exception turned into a carried failure."""
    try:
        return TaskResult(key=key, value=function(key))
    except Exception as error:
        return TaskResult(key=key, error=f"{type(error).__name__}: {error}")


def collect(results: Iterable[TaskResult]) -> tuple[list[Any], list[str]]:
    """(values of the tasks that succeeded, one message per task that failed)."""
    values, failures = [], []
    for result in results:
        if result.ok:
            values.append(result.value)
        else:
            failures.append(f"{result.key}: {result.error}")
    return values, failures
