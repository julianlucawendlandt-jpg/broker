import numpy as np
import pytest

from gatestudy import cache as cache_mod
from gatestudy.cache import Cache, Key


def key(**kw):
    base = {"stage": "SMOKE", "task": "T1", "family": "M2", "replicate": 0, "split": "s",
            "data": "d", "config": "c" * 64, "seed": 3, "role": "DECISION"}
    return Key(**{**base, **kw})


def test_put_get_roundtrip(tmp_path):
    c = Cache(tmp_path)
    c.put(key(), {"status": "OK", "u": float("nan")}, losses=np.arange(3.0))
    e = c.get(key())
    assert e["losses"].tolist() == [0.0, 1.0, 2.0] and e["meta"]["status"] == "OK"
    assert e["meta"]["u"] == "NaN"
    assert not list(tmp_path.rglob(".tmp_*"))


def test_key_mismatch_is_a_miss(tmp_path):
    c = Cache(tmp_path)
    c.put(key(), {"status": "OK"}, losses=np.zeros(2))
    assert c.get(key(data="other")) is None          # different key, different file
    # A file at the right path whose stored key differs is a miss too.
    other = Cache(tmp_path)
    p = other.path(key())
    c2 = Cache(tmp_path / "x")
    c2.put(key(seed=4), {"status": "OK"}, losses=np.zeros(2))
    p.write_bytes(c2.path(key(seed=4)).read_bytes())
    assert c.get(key()) is None


def test_interrupted_write_leaves_no_entry_and_resumes(tmp_path, monkeypatch):
    c = Cache(tmp_path)

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(cache_mod.np, "savez", boom)
    with pytest.raises(KeyboardInterrupt):
        c.put(key(), {"status": "OK"}, losses=np.zeros(2))
    monkeypatch.undo()
    assert c.get(key()) is None and not list(tmp_path.rglob(".tmp_*"))
    c.put(key(), {"status": "OK"}, losses=np.ones(2))
    assert c.get(key())["losses"].tolist() == [1.0, 1.0]


def test_damaged_file_is_a_miss(tmp_path):
    c = Cache(tmp_path)
    c.put(key(), {"status": "OK"}, losses=np.zeros(2))
    c.path(key()).write_bytes(b"not an npz")
    assert c.get(key()) is None
