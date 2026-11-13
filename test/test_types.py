"""Layer 0: core.types (T-01 to T-04)."""
from __future__ import annotations

import pytest

import inputs
from core import types as t


def test_t01_tiny_constructs_with_derived_properties():
    ds = inputs.tiny()
    assert ds.n_independent == 2
    assert ds.has_strata
    assert ds.has_hypotheses


@pytest.mark.parametrize("violation", ["negative", "non_integer", "wrong_length", "no_parent"])
def test_t02_invalid_dataset_single_violation(violation):
    fields = inputs.tiny_fields()
    if violation == "negative":
        fields["counts"][("R1", "main")][0][0] = -1
    elif violation == "non_integer":
        fields["counts"][("R1", "main")][0][0] = 2.5
    elif violation == "wrong_length":
        fields["counts"][("R2", "main")][1] = [0, 4, 1]
    else:
        fields["replicates"][2] = t.Replicate(id="R1a", kind="PSEUDO", parent=None)
    with pytest.raises(t.InvalidDataset) as err:
        t.ReplicatedCounts(**fields)
    assert len(err.value.violations) == 1


def test_t02_invalid_dataset_names_every_violation():
    fields = inputs.tiny_fields()
    fields["counts"][("R1", "main")][0][0] = -1
    fields["counts"][("R1", "main")][1][0] = 2.5
    fields["counts"][("R2", "main")][1] = [0, 4, 1]
    fields["replicates"][2] = t.Replicate(id="R1a", kind="PSEUDO", parent=None)
    with pytest.raises(t.InvalidDataset) as err:
        t.ReplicatedCounts(**fields)
    assert len(err.value.violations) == 4


def test_t03_objects_are_immutable():
    ds = inputs.tiny()
    with pytest.raises(AttributeError):
        ds.units = ()
    with pytest.raises(AttributeError):
        ds.units[0].length = 5
    with pytest.raises((ValueError, TypeError)):   # count arrays are read-only
        ds.counts[("R1", "main")][0][0] = 99
    with pytest.raises(TypeError):                  # ...and so are the mappings holding them
        ds.counts[("R1", "main")] = ds.counts[("R2", "main")]
    with pytest.raises(TypeError):
        ds.hypotheses["h2"] = ds.hypotheses["h1"]
    with pytest.raises((AttributeError, TypeError)):  # per-unit sequences are tuples
        ds.counts[("R1", "main")][0] = ds.counts[("R1", "main")][1]


def test_t04_round_trip_and_canonical_hash():
    ds = inputs.tiny()
    loaded = t.ReplicatedCounts.from_bytes(ds.to_bytes())
    assert loaded == ds
    assert loaded.content_hash == ds.content_hash
    # The hash must not depend on the insertion order of any mapping field.
    h2 = t.Feature(kind="BINARY", values=[[1, 0, 0, 0], [1, 0, 0, 0]])
    a = inputs.tiny_fields()
    a["hypotheses"] = {"h1": a["hypotheses"]["h1"], "h2": h2}
    b = inputs.tiny_fields()
    b["hypotheses"] = {"h2": h2, "h1": b["hypotheses"]["h1"]}
    b["counts"] = dict(reversed(list(b["counts"].items())))
    assert t.ReplicatedCounts(**a).content_hash == t.ReplicatedCounts(**b).content_hash
    # ...but it must depend on content.
    c = inputs.tiny_fields()
    c["counts"][("R2", "main")][1][0] = 1
    assert t.ReplicatedCounts(**c).content_hash != ds.content_hash
