"""Test-only: a spec_version 1 draft with applied discovery, as `adapters.build.discover`
wrote it before discovery moved to datasets (separation spec 6.4, 8.4).

Published v1 adapters with applied discovery stay loadable and checked (V-10 .. V-16, the
learned features of `SpecAdapter`), and `adapters.convert_v2` turns them into a learned set;
this module makes such adapters for those tests: it runs discovery on a dataset
(`discovery_runs`), adds the v1 run.json fields (`data_contract_hash`, `data.sha256`) and writes
the learned files, the owned entries and the discovery block into the draft as `apply_run` did
(`edit_yaml` is its code, unchanged).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
from collections.abc import Mapping, Sequence
from typing import Any

import yaml

from data import discovery_runs as D
from data.adapters.build.drafts import Draft, DraftRepository
from data.adapters.utils import spec as s
from data.adapters.utils.definition import SPEC_FILE, read_definition
from data.adapters.utils.discovered import (
    canonical_json,
    data_contract_hash,
    feature_file,
    render_block,
    render_catalog,
    render_feature,
    run_dir,
)
from data.adapters.utils.discovery import DiscoveryError
from data.adapters.utils.learned import LearnedFeature


def owned_item(item: Any, catalog: bool = False) -> bool:
    """Whether a raw features (or catalog) item is owned by discovery: it has `origin`, or (a
    feature) a learned source."""
    if not isinstance(item, dict):
        return False
    source = item.get("source")
    return "origin" in item or (not catalog and isinstance(source, dict) and "learned" in source)


def _content_end(node: yaml.Node) -> yaml.Mark:
    """Where a node's own text ends (a block collection's end mark lies past what follows)."""
    if isinstance(node, yaml.ScalarNode) or node.flow_style or not node.value:
        return node.end_mark
    last = node.value[-1]
    return _content_end(last[1] if isinstance(last, tuple) else last)


def _dump(data: Any, indent: str, first: str) -> list[str]:
    """The YAML lines of `data`, the first prefixed by `first`, the others by `indent`."""
    text = yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True,
                          width=4096)
    lines = text.splitlines()
    return [first + lines[0]] + [indent + line for line in lines[1:]]


def _item_line(lines: Sequence[str], node: yaml.Node) -> int:
    """The line of the "- " indicator of a block sequence item."""
    line, column = node.start_mark.line, node.start_mark.column
    while not lines[line][:column].lstrip().startswith("-"):
        line, column = line - 1, None
    return line


def edit_yaml(text: str, features: Sequence[Mapping[str, Any]],
              catalog: Sequence[Mapping[str, Any]], block: Mapping[str, Any] | None) -> str:
    """adapter.yaml with every owned features and catalog item and the discovery block removed,
    and `features`, `catalog` and `block` (if not None) added: items after each sequence's
    last item, the block at the end. Every other line is kept byte for byte (I-5).
    DiscoveryError YAML_NOT_EDITABLE for a non-empty flow sequence that would change."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    data = s.load_yaml(text)
    keys = {k.value: (k, v) for k, v in root.value}
    edits: list[tuple[int, int, list[str]]] = []          # [start, end) lines -> lines
    for name, new in (("features", features), ("catalog", catalog)):
        key, seq = keys[name]
        items = data[name]
        owned = [owned_item(x, name == "catalog") for x in items]
        if not any(owned) and not new:
            continue
        if seq.flow_style:
            if items:
                raise DiscoveryError("YAML_NOT_EDITABLE", [
                    (f"{name}: write the list in block style (one '- ' item per line) so "
                    "discovered entries can be added and removed")])
            line = seq.start_mark.line
            row = lines[line]
            head = row[:seq.start_mark.column].rstrip() + row[seq.end_mark.column:]
            edits.append((line, line + 1, [head] + [
                x + "\n" for item in new for x in _dump(dict(item), "    ", "  - ")]))
            continue
        starts = [_item_line(lines, node) for node in seq.value]
        ends = [_content_end(node).line + 1 for node in seq.value]
        indent = " " * lines[starts[0]].index("-")
        if all(owned) and not new:
            edits.append((key.start_mark.line, ends[-1], [
                " " * key.start_mark.column + f"{name}: []\n"]))
            continue
        edits += [(a, b, []) for a, b, gone in zip(starts, ends, owned, strict=True) if gone]
        if new:
            edits.append((ends[-1], ends[-1], [x + "\n" for item in new for x in _dump(
                dict(item), indent + "  ", indent + "- ")]))
    if "discovery" in keys:
        key, value = keys["discovery"]
        edits.append((key.start_mark.line, _content_end(value).line + 1, []))
    for start, end, new_lines in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        lines[start:end] = new_lines
    if block is not None:
        lines += [x + "\n" for x in _dump({"discovery": dict(block)}, "", "")]
    return "".join(lines)


def legacy_run(run: Mapping[str, Any], spec: s.AdapterSpec, logic: Mapping[str, str]
               ) -> dict[str, Any]:
    """A discovery_runs run.json with the v1 fields: data {sha256, n_units, n_replicates} and
    the draft's data_contract_hash."""
    data = run["data"]
    sha = hashlib.sha256(canonical_json([data["dataset_id"], data["manifest_fingerprint"]]))
    return {**run, "data": {"sha256": sha.hexdigest(), "n_units": data["n_units"],
                            "n_replicates": data["n_replicates"]},
            "data_contract_hash": data_contract_hash(spec, logic)}


def apply(drafts: DraftRepository, draft_id: str, run_id: str, root: str,
          selection: D.Selection, name_prefix: str = "disc_") -> Draft:
    """Write the selected candidates of the discovery run `run_id` (of the discovery store
    `root`) into the v1 draft, replacing an applied run, as `apply_run` did."""
    draft_root = drafts.path(draft_id)
    run, found, units = D.read_run(run_id, root)
    definition = read_definition(draft_root)
    spec = s.check(definition.spec_text, logic_files=set(definition.logic))
    run = legacy_run(run, spec, definition.logic)
    keys, weak = D.select(found["candidates"], found["dropped"], selection)
    names = D.feature_names(keys, name_prefix)
    rows = {r["key"]: r for r in found["candidates"]}
    learned = [LearnedFeature(feature=names[k], run_id=run_id, canonical_key=k,
                              label=rows[k]["label"], status=rows[k]["status"],
                              strength=rows[k]["strength"], outcome_blind=run["outcome_blind"],
                              artifact=rows[k]["artifact"]) for k in keys]
    at = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    block = render_block(run, {"keys": keys, "include_weak": weak, "at": at})
    text = edit_yaml(definition.spec_text,
                     [s.to_data(render_feature(lf, run["sequence_field"])) for lf in learned],
                     [s.to_data(render_catalog(lf)) for lf in learned], block)
    files = {feature_file(lf.feature): json.dumps(lf.to_data(), indent=2, sort_keys=True
                                                  ).encode("utf-8") + b"\n" for lf in learned}
    files[f"{run_dir(run_id)}/{D.UNITS_FILE}"] = units
    files[f"{run_dir(run_id)}/{D.RUN_FILE}"] = canonical_json(run)
    shutil.rmtree(os.path.join(draft_root, "learned"), ignore_errors=True)
    for rel, payload in files.items():
        path = os.path.join(draft_root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(payload)
    with open(os.path.join(draft_root, SPEC_FILE), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return drafts.get(draft_id)


def clear(drafts: DraftRepository, draft_id: str) -> Draft:
    """Remove every owned entry, the discovery block and learned/."""
    draft_root = drafts.path(draft_id)
    with open(os.path.join(draft_root, SPEC_FILE), encoding="utf-8") as fh:
        text = fh.read()
    shutil.rmtree(os.path.join(draft_root, "learned"), ignore_errors=True)
    with open(os.path.join(draft_root, SPEC_FILE), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(edit_yaml(text, [], [], None))
    return drafts.get(draft_id)
