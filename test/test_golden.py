"""Separation spec 10.2: every phase is accepted against the golden corpus recorded before
phase 1 (test/golden, written by golden_corpus.py).

From phase 2 on, the dataset content hash, the dataset's provenance and run.json's
data_version, dataset_hash, the result provenance that embeds the dataset hash and the
`features` block may differ. From phase 3 on, the workflow fixture's manifest names a learned
set instead of the patterns annotation, so its manifest fingerprint differs too (masked like the
dataset hash). Everything else must be identical: tables, QC, catalog with plant outputs, units
and spec ids.
"""
from __future__ import annotations

import json
import os

import golden_corpus as gc
import pytest

PHASE = 4                                   # the last phase implemented
RUN_FREE = ("data_version", "dataset_hash", "features")


def _golden(name: str) -> dict:
    with open(os.path.join(gc.GOLDEN, gc.file_of(name)), encoding="utf-8") as fh:
        return json.load(fh)


def comparable(record: dict, phase: int = PHASE) -> dict:
    """The record without what phase `phase` may change."""
    out = json.loads(json.dumps(record))
    if phase < 2:
        return out
    ds_hash = out.pop("content_hash")
    out.pop("provenance")
    run = out["tables"]["run"]
    for key in RUN_FREE:
        run.pop(key, None)
    text = json.dumps(run, sort_keys=True).replace(ds_hash, "<dataset_hash>")
    if phase >= 3:
        text = text.replace(run["manifest_fingerprint"], "<manifest_fingerprint>")
    out["tables"]["run"] = json.loads(text)
    return out


def _diff(a, b, path="") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = [f"{path}.{k}: only in golden" for k in sorted(set(a) - set(b))]
        out += [f"{path}.{k}: only now" for k in sorted(set(b) - set(a))]
        for k in sorted(set(a) & set(b)):
            out += _diff(a[k], b[k], f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for k, (x, y) in enumerate(zip(a, b, strict=True))
                for d in _diff(x, y, f"{path}[{k}]")]
    return [] if a == b else [f"{path}: {str(a)[:120]} != {str(b)[:120]}"]


@pytest.mark.slow
@pytest.mark.parametrize("name", [*gc.BUILTIN, *gc.STORED])
def test_golden_case(name, tmp_path):
    if name in gc.STORED:
        with gc.stored_home():
            now = gc.case(name, str(tmp_path))
    else:
        now = gc.case(name, str(tmp_path))
    assert _diff(comparable(_golden(name)), comparable(now)) == []


@pytest.mark.slow
def test_golden_step_discovery(tmp_path):
    """The step patterns found on the workflow fixture are unchanged (as a learned set from
    phase 3 on: the same patterns, strands and discovery cases)."""
    golden = _golden("stepdiscovery")
    now = gc.patterns(str(tmp_path))
    assert _diff(gc.patterns_view(golden), gc.patterns_view(now)) == []
