"""A fork-based parallel map, for work whose shared state is large and read-only.

`vcclib.parallel.map_perturbations` starts its pool with "spawn" on every platform, which is the
right default for the framework's per-perturbation tasks: each worker reads what it needs from the
persisted index, so nothing has to be inherited. Scoring relations is the opposite shape. The
counts tensor, the baseline and the feature table are hundreds of megabytes, every task touches all
of them, and none of them is ever written. Under spawn each worker would rebuild them; under fork
they are inherited and shared copy-on-write.

This is a replacement for one framework function, kept here rather than changed there, and it keeps
the framework's memory cap: `set_memory_cap` runs in every child exactly as `_initialise` does.
Where fork is unavailable - Windows, or a process that already holds threads - it falls back to
running in this process, which is the same code path the tests use.
"""
from __future__ import annotations

import multiprocessing as mp
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from vcclib.parallel import DEFAULT_MEMORY_CAP_MB, set_memory_cap

#: Read-only state the children inherit. Filled by `share` before the pool is made, and reached
#: by the worker function through `state`, never passed as an argument.
_SHARED: dict[str, Any] = {}


def share(**values: Any) -> None:
    """Publish state for the children to inherit. Call before `spread`, never after."""
    _SHARED.update(values)


def state(name: str) -> Any:
    return _SHARED[name]


def available() -> bool:
    return "fork" in mp.get_all_start_methods()


def spread[T](function: Callable[[int], T], count: int, workers: int,
              memory_cap_mb: float = DEFAULT_MEMORY_CAP_MB,
              chunk: int = 8) -> Iterator[tuple[int, T]]:
    """`(index, function(index))` for every index below `count`, in index order.

    Results are ordered, so a run's output does not depend on which worker finished first.

    The chunk is capped at `count // workers`, which matters when the task count is small and each
    task is enormous. Fourteen relations re-drawn at a hundred thousand permutations apiece went to
    two workers out of eight at the default chunk of 8, and took four times longer than it had to.
    """
    chunk = max(1, min(chunk, count // max(workers, 1)))
    if workers <= 1 or count <= 1 or not available():
        set_memory_cap(memory_cap_mb)
        for index in range(count):
            yield index, function(index)
        return
    context = mp.get_context("fork")
    with context.Pool(processes=workers, initializer=set_memory_cap,
                      initargs=(memory_cap_mb,)) as pool:
        for index, value in enumerate(pool.imap(function, range(count), chunksize=chunk)):
            yield index, value


def ordered[T](results: Sequence[tuple[int, T]]) -> list[T]:
    return [value for _, value in sorted(results, key=lambda pair: pair[0])]
