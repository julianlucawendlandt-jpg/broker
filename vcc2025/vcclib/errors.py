"""Layer 0: the exceptions this analysis raises.

They are few and each carries what a user needs in order to act: which contract was broken,
what was found instead, and what to do about it. Nothing here imports from the framework.
"""
from __future__ import annotations

from collections.abc import Sequence


class VccError(Exception):
    """Base class of every exception raised by the VCC 2025 recoverability analysis."""


class DataContractError(VccError, ValueError):
    """The dataset does not have the structure a phase needs.

    `.problems` lists every problem found, so one run reports all of them rather than failing
    on the first. Phase 0 is the only place allowed to discover facts about the data; every
    later phase states its requirements as a contract and raises this when one is unmet.
    """

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))


class ScorerUnavailable(VccError, RuntimeError):
    """The official scorer is not installed, or not at the pinned version.

    Every metric value in this analysis comes from `cell-eval` at a pinned version. A ceiling
    computed with a reimplemented metric is not comparable to a leaderboard score, so there is
    no fallback path: this is raised instead.
    """

    def __init__(self, detail: str, remedy: str) -> None:
        self.detail, self.remedy = detail, remedy
        super().__init__(f"{detail}\n  -> {remedy}")


class ScorerFailed(VccError, RuntimeError):
    """The official scorer ran and raised, or returned something this adapter cannot read.

    `.call` describes the call that failed, so a failure of one arena replicate can be
    attributed without re-running the phase.
    """

    def __init__(self, call: str, detail: str) -> None:
        self.call, self.detail = call, detail
        super().__init__(f"{call}: {detail}")


class DensificationError(VccError, MemoryError):
    """A count matrix was about to be materialised dense.

    A dense copy of the training matrix is about 16 GB and will exhaust the machine. Sparsity
    is asserted at every function boundary that takes a matrix, so an accidental densification
    fails here rather than in the kernel.
    """


class MemoryCapExceeded(VccError, MemoryError):
    """A worker went past its resident-memory cap and stopped itself.

    Raised by `parallel.check_memory` at a function boundary so a single runaway task fails
    fast instead of taking the machine down with it.
    """

    def __init__(self, used_mb: float, cap_mb: float, where: str) -> None:
        self.used_mb, self.cap_mb, self.where = used_mb, cap_mb, where
        super().__init__(f"{where}: {used_mb:.0f} MiB resident, cap {cap_mb:.0f} MiB")


class ExtrapolationInvalid(VccError, ValueError):
    """A saturating-curve fit is too poor for its extrapolation to be used.

    Carried rather than raised in the normal path: Phase 1 flags the perturbation and reports
    the half-size value with the limitation stated. Raised only when a caller asks for an
    extrapolated value that was flagged.
    """
