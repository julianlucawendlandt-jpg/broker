"""Trajectories of the snapshot -> aligned strands: `data.steps.encode` with the step name under
"node" and the case input as the attributes. Used by the legacy `discover` path only."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..steps import Encoding, StrandCode, label, value_key
from ..steps import encode as encode_steps

__all__ = ["Encoding", "StrandCode", "encode", "label", "value_key"]
NODE = "node"


def encode(trajectories: Sequence[Mapping[str, Any]]) -> Encoding:
    """The strands of these trajectories ({"steps": [{"node", "fields"}], "case_input"})."""
    enc = encode_steps([t["steps"] for t in trajectories],
                       [t.get("case_input", {}) for t in trajectories], name_key=NODE)
    info = dict(enc.info)
    info["dropped_case_input_copies"] = info.pop("dropped_attribute_copies")
    return Encoding(strands=enc.strands, lengths=enc.lengths, info=info)
