"""Layer 4: the two split halves as a `LoadedDataset` the orchestrator accepts.

This is the adapter work the specification names as its main engineering task, and it is smaller
than it sounds: `data.discovery_runs.data_of` reads exactly five things off a loaded dataset —
the records in id order, each record's text `sequence_field`, the manifest's INDEPENDENT
replicates, the arrays of their `main` channel, and the adapter's name and version. None of that
needs a file reader, so nothing here reads a file: the dataset is assembled in memory from the
counts tensor and the layout.

Declaring the two halves INDEPENDENT is the substantive choice. They are disjoint sets of cells
from one experiment, so they are independent in the sense the objective needs — a grouping that
fits one half's sampling noise earns no gain on the other — and not in the sense of being
separate experiments, which no split of one dataset could be. `KIND_NOTE` records that reading
for the manifest.

The manifest fingerprint is a content hash of the tensor and the layout. The orchestrator builds
its run id from the fingerprint, so a rebuilt tensor or a changed attribute encoding gives a new
run folder instead of silently reusing results computed against different data.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from core.types import content_hash
from data.contracts import LoadedDataset, Manifest, ReplicateDecl, UnitRecord

from .encoding import Layout
from .tensor import REPLICATE_SOURCE, CountsTensor

#: The unit field holding the attribute string. Named in the discovery request, because a
#: built-in adapter declares no counts unit field for `default_sequence_field` to find.
SEQUENCE_FIELD = "attribute_string"

#: Why the halves are declared INDEPENDENT rather than PSEUDO.
KIND_NOTE = ("the two halves hold disjoint cells, so a grouping that fits one half's sampling "
             "noise earns no gain on the other; they are not separate experiments, and no "
             "split of one dataset would be")

ADAPTER_NAME = "vcc_signal"
ADAPTER_VERSION = "0.1.0"


@dataclass(frozen=True)
class SignalAdapter:
    """What the orchestrator needs of an adapter, and nothing else.

    `spec` is None, which makes `default_sequence_field` return None, which makes the request's
    explicit `sequence_field` required. That is deliberate: the field is this study's own
    construction and naming it in the request puts it in the run record.
    """

    name: str = ADAPTER_NAME
    version: str = ADAPTER_VERSION
    param_defaults: Mapping[str, Any] = field(default_factory=dict)
    analysis_defaults: Mapping[str, Any] = field(default_factory=dict)
    spec: Any = None


def fingerprint(tensor: CountsTensor, layout: Layout, mapping: str) -> str:
    return "fp_" + content_hash({"tensor": tensor.digest, "layout": layout.digest,
                                 "mapping": mapping,
                                 "adapter": [ADAPTER_NAME, ADAPTER_VERSION]})[:16]


def build(tensor: CountsTensor, layout: Layout, *, mapping: str = "perturbations",
          dataset_id: str = "vcc2025_signal") -> LoadedDataset:
    """The loaded dataset of one counts tensor and the layout describing its units.

    The unit order of the tensor, the layout and the records is one order, asserted rather than
    assumed: `data_of` pairs a record with its array by id but builds the counts in record
    order, so a layout sorted differently from the tensor would pair every unit's string with
    another unit's profile and still run.
    """
    if tuple(tensor.unit_keys) != tuple(layout.unit_keys):
        raise ValueError("the tensor's units and the layout's units are not the same sequence")
    if list(tensor.unit_keys) != unit_order(tensor.unit_keys):
        raise ValueError("LoadedDataset.records must be sorted by unit id; sort the tensor's "
                         "units before building the dataset")
    records = tuple(UnitRecord(id=key, group=key, length=len(tensor.bin_names), anchor=0,
                               meta={SEQUENCE_FIELD: layout.sequences[j]})
                    for j, key in enumerate(tensor.unit_keys))
    replicates = tuple(ReplicateDecl(id=name, kind="INDEPENDENT", parent=None, files=())
                       for name in tensor.replicate_ids)
    manifest = Manifest(dataset_id=dataset_id, adapter=ADAPTER_NAME,
                        params={"mapping": mapping, "replicate_source": REPLICATE_SOURCE,
                                "replicate_kind_note": KIND_NOTE},
                        annotation={}, replicates=replicates, analysis={}, root="",
                        digests={"counts_tensor": tensor.digest, "layout": layout.digest},
                        fingerprint=fingerprint(tensor, layout, mapping),
                        adapter_version=ADAPTER_VERSION)
    arrays = {(name, "main"): {key: tensor.counts[side, j]
                              for j, key in enumerate(tensor.unit_keys)}
              for side, name in enumerate(tensor.replicate_ids)}
    return LoadedDataset(manifest=manifest, adapter=SignalAdapter(), params={}, raw=None,
                         records=records, drops=(), n_annotated=len(records),
                         channels=("main",), arrays=arrays, accounts={})


def sequences_of(loaded: LoadedDataset) -> tuple[str, ...]:
    """The units' attribute strings in record order, as `data_of` would read them."""
    return tuple(str(r.meta[SEQUENCE_FIELD]) for r in loaded.records)


def counts_of(loaded: LoadedDataset) -> np.ndarray:
    """The INDEPENDENT replicates' counts in record order, as `data_of` would build them."""
    independent = [r.id for r in loaded.manifest.replicates if r.kind == "INDEPENDENT"]
    return np.stack([np.stack([np.asarray(loaded.arrays[(rep, "main")][r.id], dtype=np.int64)
                               for r in loaded.records]) for rep in independent])


def unit_order(keys: Sequence[str]) -> list[str]:
    """Unit ids sorted the way `LoadedDataset.records` must be, so a caller that builds its own
    records sorts them the same way."""
    return sorted(str(k) for k in keys)
