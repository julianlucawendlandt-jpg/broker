"""RFC 6901 JSON pointers: "" is the whole document, "/a/0/b~1c" the key "b/c" of item 0 of
"a" ("~1" is "/", "~0" is "~")."""
from __future__ import annotations

import re
from typing import Any

ARRAY_INDEX = re.compile(r"(0|[1-9][0-9]*)\Z")
BAD_ESCAPE = re.compile(r"~(?![01])")
MISSING: Any = object()


class PointerError(ValueError):
    """Not a JSON pointer."""


def parse(pointer: Any) -> tuple[str, ...]:
    """The reference tokens of a pointer."""
    if not isinstance(pointer, str):
        raise PointerError(f"{pointer!r} is not a JSON pointer (a string)")
    if pointer == "":
        return ()
    if not pointer.startswith("/"):
        raise PointerError(f"{pointer!r} is not a JSON pointer: it is empty or starts with '/'")
    tokens = []
    for raw in pointer[1:].split("/"):
        if BAD_ESCAPE.search(raw):
            raise PointerError(f"{pointer!r} is not a JSON pointer: '~' is followed by 0 or 1")
        tokens.append(raw.replace("~1", "/").replace("~0", "~"))
    return tuple(tokens)


def resolve(document: Any, pointer: str, default: Any = MISSING) -> Any:
    """The value the pointer refers to; `default` if there is none (KeyError without one)."""
    value = document
    for token in parse(pointer):
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif (isinstance(value, list) and ARRAY_INDEX.match(token)
              and int(token) < len(value)):
            value = value[int(token)]
        else:
            if default is MISSING:
                raise KeyError(f"{pointer!r} refers to nothing")
            return default
    return value


def problems(pointer: Any, where: str) -> list[str]:
    """Why `pointer` (named `where`) is not a JSON pointer; empty if it is one."""
    try:
        parse(pointer)
    except PointerError as err:
        return [f"{where}: {err}"]
    return []
