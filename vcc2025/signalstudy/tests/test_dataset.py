"""The adapter: what `data_of` reads off a loaded dataset has to be what was put in."""
from __future__ import annotations

import numpy as np
import pytest
from data.discovery_runs import data_of

from signalstudy import dataset
from signalstudy.tensor import CountsTensor


def test_data_of_reads_back_the_tensor_and_the_sequences(tensor, layout):
    loaded = dataset.build(tensor, layout)
    found, n_replicates = data_of(loaded, dataset.SEQUENCE_FIELD)
    assert n_replicates == 2
    assert tuple(found.unit_keys) == tensor.unit_keys
    assert found.sequences == layout.sequences
    assert np.array_equal(found.counts, tensor.counts)
    assert found.alphabet == layout.alphabet


def test_both_halves_are_independent(tensor, layout):
    loaded = dataset.build(tensor, layout)
    assert [r.kind for r in loaded.manifest.replicates] == ["INDEPENDENT", "INDEPENDENT"]


def test_the_fingerprint_follows_the_tensor(tensor, layout):
    first = dataset.build(tensor, layout).manifest.fingerprint
    bumped = np.array(tensor.counts)
    bumped[0, 0, 0] += 1
    other = CountsTensor(counts=bumped, unit_keys=tensor.unit_keys,
                         bin_names=tensor.bin_names,
                         cells_per_half=tensor.cells_per_half, discarded=tensor.discarded)
    assert dataset.build(other, layout).manifest.fingerprint != first


def test_units_out_of_order_are_refused(tensor, layout):
    shuffled = CountsTensor(counts=tensor.counts[:, ::-1, :],
                            unit_keys=tuple(reversed(tensor.unit_keys)),
                            bin_names=tensor.bin_names)
    with pytest.raises(ValueError, match="sorted by unit id"):
        dataset.build(shuffled, type(layout)(
            unit_keys=tuple(reversed(layout.unit_keys)),
            sequences=tuple(reversed(layout.sequences)), fields=layout.fields,
            barcode=layout.barcode))


def test_a_layout_of_other_units_is_refused(tensor, layout):
    other = type(layout)(unit_keys=tuple(f"X{j}" for j in range(len(layout.unit_keys))),
                         sequences=layout.sequences, fields=layout.fields,
                         barcode=layout.barcode)
    with pytest.raises(ValueError, match="not the same sequence"):
        dataset.build(tensor, other)
