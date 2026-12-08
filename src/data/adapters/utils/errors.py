"""The exceptions of stored adapters. Each pickles with its fields, so it crosses from a worker
process to the service unchanged."""
from __future__ import annotations

from collections.abc import Sequence

from ...contracts import ContractViolation, DataError, _Problems

STARLARK_KINDS = ("SYNTAX", "LOAD_FORBIDDEN", "RUNTIME", "TYPE", "CONTRACT")


class SpecError(_Problems):
    """`adapter.yaml` (or the definition directory) is invalid; `.problems` lists every problem,
    each prefixed by its YAML path where it has one."""


class StarlarkError(DataError):
    """Starlark logic failed. `kind` is one of STARLARK_KINDS; file, line and col locate the
    source where known; function and unit_id name the hook call where known."""

    def __init__(self, kind: str, message: str, *, file: str | None = None,
                 line: int | None = None, col: int | None = None, function: str | None = None,
                 unit_id: str | None = None):
        if kind not in STARLARK_KINDS:
            raise ValueError(f"Starlark error kind {kind!r} not in {STARLARK_KINDS}")
        self.kind, self.message = kind, message
        self.file, self.line, self.col = file, line, col
        self.function, self.unit_id = function, unit_id
        super().__init__(f"{self.where}: {message}" if self.where else message)

    @property
    def where(self) -> str:
        """"file:line:col", then "function f", then "unit u", as far as known."""
        parts = []
        if self.file is not None:
            parts.append(":".join(str(x) for x in (self.file, self.line, self.col)
                                  if x is not None))
        if self.function is not None:
            parts.append(f"function {self.function}")
        if self.unit_id is not None:
            parts.append(f"unit {self.unit_id}")
        return ", ".join(parts)

    def for_unit(self, unit_id: str) -> StarlarkError:
        """The same error naming the unit whose call failed."""
        return StarlarkError(self.kind, self.message, file=self.file, line=self.line,
                             col=self.col, function=self.function, unit_id=unit_id)

    def __reduce__(self) -> tuple:
        return _starlark_error, (self.kind, self.message, self.file, self.line, self.col,
                                 self.function, self.unit_id)


def _starlark_error(kind: str, message: str, file: str | None, line: int | None,
                    col: int | None, function: str | None, unit_id: str | None) -> StarlarkError:
    return StarlarkError(kind, message, file=file, line=line, col=col, function=function,
                         unit_id=unit_id)


class AdapterExists(DataError):
    """An adapter (name, version) already exists: a published stored one, or a built-in."""

    def __init__(self, name: str, version: str):
        self.name, self.version = name, version
        super().__init__(f"adapter {name} {version} already exists")

    def __reduce__(self) -> tuple:
        return type(self), (self.name, self.version)


class FeatureSpecExists(DataError):
    """A stored feature spec (name, version) is already published."""

    def __init__(self, name: str, version: str):
        self.name, self.version = name, version
        super().__init__(f"feature spec {name} {version} already exists")

    def __reduce__(self) -> tuple:
        return type(self), (self.name, self.version)


class DefinitionModified(ContractViolation):
    """A published definition no longer matches its DEFINITION_HASH."""

    def __init__(self, problems: Sequence[str] = ("definition modified after publish",)):
        super().__init__(problems)


class DraftNotFound(DataError):
    """No such draft, or no such file in a draft."""


class DraftNotValidated(DataError):
    """A draft is published only after a passed validation of its exact current content."""
