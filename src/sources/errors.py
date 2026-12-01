"""The errors of a pull. `code` is the Problem code the service stores in the pull's error;
each pickles with its message."""
from __future__ import annotations


class SourceError(Exception):
    code = "UPSTREAM_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def __reduce__(self) -> tuple:
        return type(self), (self.message,)


class UpstreamError(SourceError):
    """The API refused a request, could not be reached or answered unexpectedly."""
    code = "UPSTREAM_ERROR"


class EgressRefused(SourceError):
    """A request to a scheme or an address the egress rules forbid."""
    code = "EGRESS_REFUSED"


class PullTimeout(SourceError):
    """The pull ran longer than its wall-time limit."""
    code = "PULL_TIMEOUT"


class PullLimit(SourceError):
    """The pull reached a page limit; nothing truncated is kept."""
    code = "PULL_LIMIT"


class PullTooLarge(SourceError):
    """A response, or all responses of the pull together, exceeded their byte limit."""
    code = "PULL_TOO_LARGE"


class PullFormat(SourceError):
    """A response does not have the shape the config describes."""
    code = "PULL_FORMAT"
