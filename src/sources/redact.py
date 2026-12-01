"""Flattening of nested values for snapshots: leaves by path, without identifiers or long text.

- an id-like string (a UUID, a `call_...` tool-call id, a long hex or base64 token) is left out:
  it is unique per run, so a model could memorise it;
- text over `data.steps.MAX_TEXT` characters is reduced to its text class at once, so prompts
  and documents never reach a snapshot;
- keys in `dropped` or `skip` are left out with their subtrees.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

from data.steps import MAX_TEXT, text_class

ID_VALUE = re.compile(
    r"\A(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"   # UUID
    r"|call_[A-Za-z0-9]{8,}"                                                  # tool-call id
    r"|[0-9a-fA-F]{16,}"                                                      # hex token
    r"|(?=[^ ]*\d)(?=[^ ]*[A-Za-z])[A-Za-z0-9+/=_-]{32,})\Z")                 # base64 token


def scalar(value: Any) -> Any:
    """The stored form of a leaf: None for an id-like string, a text class for long text."""
    if isinstance(value, str):
        if ID_VALUE.match(value):
            return None
        if len(value) > MAX_TEXT:
            return text_class(value)
    return value


def flatten(obj: Any, skip: Collection[str], dropped: Collection[str],
            path: str = "") -> dict[str, Any]:
    """{path: value} of the leaves, lists as `[]` (several leaves on one path are joined with
    "|", in order). Keys in `dropped` or `skip` are left out with their subtrees; id-like values
    are left out."""
    out: dict[str, Any] = {}

    def walk(x: Any, p: str) -> None:
        if isinstance(x, Mapping):
            for k, v in x.items():
                if k in dropped or k in skip:
                    continue
                walk(v, f"{p}.{k}")
        elif isinstance(x, list):
            for v in x:
                walk(v, f"{p}[]")
        else:
            v = scalar(x)
            if v is None and x is not None:
                return
            if p in out:
                out[p] = f"{out[p]}|{v}"
            else:
                out[p] = v

    walk(obj, path)
    return out
