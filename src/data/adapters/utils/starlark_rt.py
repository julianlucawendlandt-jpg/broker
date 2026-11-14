"""The Starlark runtime of stored adapters (`starlark-pyo3`, a Rust interpreter): loading logic,
calling hooks, and the values that cross the boundary.

The only module that imports `starlark`. Logic runs hermetically: the globals are standard
Starlark, the host builtins (builtins.py) and `PARAMS`; `load()` is refused; the reflective
builtins `getattr`, `hasattr` and `dir` are unavailable (AB-03). Values cross only as None, bool,
int (64-bit), float, str, list, tuple (arrives as a list) and dict with str keys.

Hooks are called directly on the frozen module (`FrozenModule.call`), one call per element; no
user text is ever evaluated as a driver (AB-02).

The binding has no API for a module's names or a function's parameters, so `load_logic` reads
both from the source with Python's `ast` module, which parses but never runs it. Valid Starlark
is valid Python syntax.
"""
from __future__ import annotations

import ast as pyast
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import starlark as sl

from .builtins import BUILTINS, CONSTANTS
from .errors import StarlarkError

FORBIDDEN = ("getattr", "hasattr", "dir")
FUNCTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
LOCATION = re.compile(r"-->\s*(?P<file>.+?):(?P<line>\d+):(?P<col>\d+)")
UNRESOLVED = re.compile(r"Variable `[^`]+` not found")
INT_RANGE = (-2 ** 63, 2 ** 64)            # signed or unsigned 64-bit (AB-08)


@dataclass(frozen=True)
class Signature:
    """How a top-level function can be called with positional arguments."""
    n_required: int
    n_positional: int
    varargs: bool
    keyword_only_required: bool

    def accepts(self, n: int) -> bool:
        return (not self.keyword_only_required and self.n_required <= n
                and (self.varargs or n <= self.n_positional))


# --- Values ------------------------------------------------------------------------------------

def _type_error(message: str, function: str | None = None) -> StarlarkError:
    return StarlarkError("TYPE", message, function=function)


def to_starlark(value: Any, function: str | None = None) -> Any:
    """`value` as plain data Starlark accepts (tuples as lists, NumPy scalars as Python ones);
    StarlarkError(kind=TYPE) for anything else, an int outside 64 bits or a non-finite float."""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, int | np.integer):
        if not INT_RANGE[0] <= int(value) < INT_RANGE[1]:
            raise _type_error(f"int {int(value)} is outside 64 bits", function)
        return int(value)
    if isinstance(value, float | np.floating):
        if not math.isfinite(value):
            raise _type_error(f"float {float(value)!r} is not finite", function)
        return float(value)
    if isinstance(value, list | tuple):
        return [to_starlark(v, function) for v in value]
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise _type_error("dict keys must be strings", function)
        return {k: to_starlark(v, function) for k, v in value.items()}
    raise _type_error(f"a {type(value).__name__} cannot cross into Starlark", function)


def from_starlark(value: Any, function: str | None = None) -> Any:
    """A value returned by Starlark, checked: StarlarkError(kind=TYPE) for anything but the
    allowed types (a dict with a non-str key, an int outside 64 bits)."""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        if not INT_RANGE[0] <= value < INT_RANGE[1]:
            raise _type_error(f"returned int {value} is outside 64 bits", function)
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, list | tuple):
        return [from_starlark(v, function) for v in value]
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise _type_error("returned a dict with a key that is not a string", function)
        return {k: from_starlark(v, function) for k, v in value.items()}
    raise _type_error(f"returned a {type(value).__name__}", function)


# --- Errors ------------------------------------------------------------------------------------

def _error(kind: str, err: Exception, message: str | None = None,
           function: str | None = None) -> StarlarkError:
    """A StarlarkError of `kind` from the binding's error text: the first "error:" line as the
    message (unless given) and the location of its "-->" line."""
    text = str(err)
    where = LOCATION.search(text)
    if message is None:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        found = [ln.removeprefix("error:").strip() for ln in lines if ln.startswith("error:")]
        message = (found or lines or [type(err).__name__])[0]
        message = message.removeprefix(f"{StarlarkError.__name__}: ")
    if where is None:
        return StarlarkError(kind, message, function=function)
    return StarlarkError(kind, message, file=where["file"], line=int(where["line"]),
                         col=int(where["col"]), function=function)


def _evaluation_kind(err: StarlarkError) -> str:
    """SYNTAX for a name that does not resolve (found when the module is compiled), else
    RUNTIME (raised while the top level runs)."""
    return "SYNTAX" if UNRESOLVED.match(err.message) else "RUNTIME"


# --- Loading -----------------------------------------------------------------------------------

def _parse(filename: str, text: str) -> Any:
    """The Starlark AST; SYNTAX on a parse error, LOAD_FORBIDDEN for any load()."""
    try:
        tree = sl.parse(filename, text, sl.Dialect.standard())
    except sl.StarlarkError as err:
        raise _error("SYNTAX", err) from None
    if tree.loads():
        no_load = sl.Dialect.standard()
        no_load.enable_load = False
        try:
            sl.parse(filename, text, no_load)
        except sl.StarlarkError as err:
            raise _error("LOAD_FORBIDDEN", err, "load() is not allowed") from None
        raise StarlarkError("LOAD_FORBIDDEN", "load() is not allowed", file=filename)
    return tree


def _signatures(filename: str, text: str) -> dict[str, Signature]:
    """The exported top-level functions and how they take positional arguments; SYNTAX for a
    use of a FORBIDDEN name (reported as Starlark reports an undefined one)."""
    try:
        tree = pyast.parse(text, filename)
    except SyntaxError as err:
        raise StarlarkError("SYNTAX", f"unsupported syntax: {err.msg}", file=filename,
                            line=err.lineno, col=err.offset) from None
    for node in pyast.walk(tree):
        if isinstance(node, pyast.Name) and node.id in FORBIDDEN:
            raise StarlarkError("SYNTAX", f"Variable `{node.id}` not found", file=filename,
                                line=node.lineno, col=node.col_offset + 1)
    out = {}
    for node in tree.body:
        if isinstance(node, pyast.FunctionDef) and not node.name.startswith("_"):
            a = node.args
            positional = len(a.posonlyargs) + len(a.args)
            out[node.name] = Signature(
                n_required=positional - len(a.defaults), n_positional=positional,
                varargs=a.vararg is not None,
                keyword_only_required=any(d is None for d in a.kw_defaults))
    return out


class LogicModule:
    """The frozen module of an adapter's logic files."""

    def __init__(self, module: Any, signatures: Mapping[str, Signature]):
        self._module = module
        self.signatures = dict(signatures)

    @property
    def functions(self) -> frozenset[str]:
        """The names of the exported top-level functions (not starting with "_")."""
        return frozenset(self.signatures)

    def call_batch(self, fn: str, args: Sequence[Any], ids: Sequence[str] | None = None,
                   arity: int = 1) -> list[Any]:
        """fn(x) for every x of `args`, in order; with arity > 1 every x is the sequence of
        the `arity` arguments of one call. `fn` must be one of `functions` (refused with
        CONTRACT before anything runs). A failing call raises its StarlarkError naming the
        function and, with `ids`, the unit: RUNTIME, or TYPE for a value that cannot cross."""
        if not (isinstance(fn, str) and FUNCTION.match(fn) and fn in self.signatures):
            raise StarlarkError("CONTRACT", f"{fn!r} is not an exported top-level function of "
                                "the logic", function=str(fn))
        out = []
        for k, arg in enumerate(args):
            unit = None if ids is None else ids[k]
            try:
                values = [to_starlark(a, fn) for a in (arg if arity > 1 else (arg,))]
                try:
                    result = self._module.call(fn, *values)
                except sl.StarlarkError as err:
                    kind = "TYPE" if "serde::serialize" in str(err) else "RUNTIME"
                    raise _error(kind, err, function=fn) from None
                out.append(from_starlark(result, fn))
            except StarlarkError as err:
                raise (err if unit is None else err.for_unit(unit)) from None
        return out


def load_logic(sources: Sequence[tuple[str, str]], params: Mapping[str, Any]) -> LogicModule:
    """Every (filename, text) parsed, then evaluated in order into one module whose globals are
    standard Starlark, the host builtins and PARAMS (the resolved params, frozen with the
    module). StarlarkError: SYNTAX (parse, an unresolved or FORBIDDEN name), LOAD_FORBIDDEN,
    RUNTIME (top-level evaluation)."""
    signatures: dict[str, Signature] = {}
    trees = []
    for filename, text in sources:
        trees.append(_parse(filename, text))
        signatures.update(_signatures(filename, text))
    module = sl.Module()
    for name, fn in BUILTINS.items():
        module.add_callable(name, fn)
    for name, value in CONSTANTS.items():
        module[name] = to_starlark(value)
    module["PARAMS"] = to_starlark(dict(params))
    globals_ = sl.Globals.standard()
    for tree in trees:
        try:
            sl.eval(module, tree, globals_)
        except sl.StarlarkError as err:
            found = _error("RUNTIME", err)
            raise _error(_evaluation_kind(found), err) from None
    return LogicModule(module.freeze(), signatures)
