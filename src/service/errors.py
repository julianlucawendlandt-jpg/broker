"""Layer 0: the errors the service itself raises. Each carries its HTTP status, `Problem.code`
and title; `convert.problem` maps them, and the data, core, storage and sources exceptions, to
a `Problem`."""
from __future__ import annotations

from collections.abc import Sequence

from . import models as m


class ApiError(Exception):
    status = 500
    code = "INTERNAL"
    title = "Internal error"

    def __init__(self, detail: str, problems: Sequence[str] = (), status: int | None = None):
        super().__init__(detail)
        self.detail = detail
        self.problems = tuple(str(p) for p in problems)
        if status is not None:
            self.status = status


class RequestInvalid(ApiError):
    status, code, title = 422, "REQUEST_INVALID", "Invalid request"


class UploadInvalid(ApiError):
    status, code, title = 422, "UPLOAD_INVALID", "Invalid upload"


class UploadTooLarge(ApiError):
    status, code, title = 413, "UPLOAD_TOO_LARGE", "Upload too large"


class NotFound(ApiError):
    status, code, title = 404, "NOT_FOUND", "Not found"


class RunNotFinished(ApiError):
    status, code, title = 409, "RUN_NOT_FINISHED", "Run not finished"


class Conflict(ApiError):
    status, code, title = 409, "CONFLICT", "Conflict"


class JobActive(Conflict):
    """A discovery action on a draft whose validation or discovery job runs (discovery spec
    9.3); the builder's older actions keep CONFLICT."""
    code, title = "JOB_ACTIVE", "Job active"


class SecretsUnavailable(ApiError):
    """No SECRETS_KEY, or one that cannot decrypt a source's secret (service.secrets)."""
    status, code, title = 503, "SECRETS_UNAVAILABLE", "Secrets unavailable"


class LimitExceeded(ApiError):
    """A worker went over a WorkerLimits limit (`service.jobs`). `kind` is CPU, MEMORY or WALL;
    `limit` and `used` are in seconds or MB."""
    status, code, title = 422, "LIMIT_EXCEEDED", "Worker limit exceeded"

    def __init__(self, kind: str, limit: float, used: float, what: str = ""):
        unit = "s" if kind in ("CPU", "WALL") else " MB"
        super().__init__(f"{what or 'the worker'} went over its {kind} limit of {limit:g}{unit} "
                         f"(used {used:.4g}{unit})")
        self.kind, self.limit, self.used = kind, limit, used


class WorkerFailed(ApiError):
    """A worker exited without a result (crashed or killed); `stderr_tail` is the end of what it
    wrote to stderr (at most 4 KB)."""
    status, code, title = 500, "WORKER_FAILED", "Worker failed"

    def __init__(self, exit_code: int | None, stderr_tail: str = ""):
        lines = [line for line in stderr_tail.splitlines() if line.strip()][-20:]
        super().__init__(f"the worker exited with code {exit_code} without a result", lines)
        self.exit_code, self.stderr_tail = exit_code, stderr_tail


class ProblemError(Exception):
    """An error already converted to its Problem (with server paths hidden, service.snapshots);
    `convert.problem` returns that Problem unchanged."""

    def __init__(self, problem: m.Problem):
        super().__init__(problem.detail)
        self.problem = problem
