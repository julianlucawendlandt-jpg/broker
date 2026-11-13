"""Layer 0: the errors the service itself raises. Each carries its HTTP status, `Problem.code`
and title; `convert.problem` maps them, and the data and core exceptions, to a `Problem`."""
from __future__ import annotations

from collections.abc import Sequence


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


class LocalPathsDisabled(ApiError):
    status, code, title = 403, "LOCAL_PATHS_DISABLED", "Local paths disabled"
