"""The progress callback a phase prints with, typed once.

Each phase's `main` closes over `--quiet` and passes the result down, so the decision to print
is made in one place and the steps below it neither check a flag nor import anything to print
with. There is nothing to this but the type: naming it is what keeps six signatures honest.
"""
from __future__ import annotations

from collections.abc import Callable

#: One line of human-readable progress. A quiet run passes a callback that discards it.
Say = Callable[[str], None]
