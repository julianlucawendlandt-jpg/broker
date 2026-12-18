"""Layer 0: the exceptions the Berlin use cases raise.

They are deliberately few and carry the information a user needs to act: which source failed,
what came back instead, and what to do about it.
"""
from __future__ import annotations

from collections.abc import Sequence


class BerlinError(Exception):
    """Base class of every exception raised by the Berlin use cases."""


class SourceUnavailable(BerlinError):
    """An open-data source could not be retrieved, or served something other than the declared
    format.

    `url` names the source, `detail` what happened, and `remedy` what the user can do (for a
    catalogued link that serves an HTML page instead of a CSV, that is: download the file by
    hand and put it into the cache under `expected_name`).
    """

    def __init__(self, url: str, detail: str, remedy: str | None = None,
                 expected_name: str | None = None):
        self.url, self.detail, self.remedy, self.expected_name = url, detail, remedy, expected_name
        message = f"{url}: {detail}"
        if remedy:
            message += f"\n  -> {remedy}"
        super().__init__(message)


class DataProblem(BerlinError, ValueError):
    """A retrieved file does not have the structure the use case needs; `.problems` lists every
    problem found, so one run reports all of them."""

    def __init__(self, problems: Sequence[str]):
        self.problems = tuple(str(p) for p in problems)
        super().__init__("; ".join(self.problems))


class PanelProblem(DataProblem):
    """A count panel cannot be turned into a `ReplicatedCounts` (for example a unit is missing
    from a replicate)."""
