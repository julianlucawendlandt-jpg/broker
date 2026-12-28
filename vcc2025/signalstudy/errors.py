"""Layer 0: what can go wrong in this study, as exceptions that name the contract they broke.

The study reuses `vcclib.errors.VccError` as its base so a caller of either study catches one
family of errors.
"""
from __future__ import annotations

from vcclib.errors import VccError


class SignalError(VccError):
    """Base of this study's errors."""


class EncodingError(SignalError):
    """An attribute could not be encoded into the unit string, or an artifact does not read
    back the labels it was built from."""


class SupportTooSmall(SignalError):
    """A grouping has a group below the minimum support and could not be collapsed into one
    that does not."""


class ParityError(SignalError):
    """A candidate's score, recomputed from its artifact over the units the run consumed, is
    not the score the run recorded. Either the artifact does not reproduce the grouping it was
    scored on, or the counts tensor changed under the run."""
