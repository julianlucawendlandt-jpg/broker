"""Data module, Layers 0 and 1: contracts, manifest, counts, featurekit, qc (DC, MA, CO, FK, QC).

See docs/DATA_SPEC_CHANGES.md for the changes to the data spec.
"""
from __future__ import annotations

import dataclasses
import os
import shutil

import numpy as np
import pytest

import data_inputs as di
from data import assemble, counts, featurekit, manifest, qc
from data.adapters import ribo
from data.contracts import (ContractViolation, Drop, LongCounts, ManifestError, ReadAccount,
                            ReaderError, UnitRecord)

# --- Layer 0: contracts ------------------------------------------------------------------------


def test_dc01_read_account_adds_and_conserves():
    total = ReadAccount(10, 6, 1, 2, 1) + ReadAccount(5, 5, 0, 0, 0)
    assert total == ReadAccount(15, 11, 1, 2, 1)
    assert total.is_conserved
    assert not ReadAccount(10, 6, 1, 2, 0).is_conserved


def test_dc02_contracts_are_immutable(tmp_path):
    m = manifest.load(di.tiny_ribo(str(tmp_path)))
    with pytest.raises(dataclasses.FrozenInstanceError):
        m.dataset_id = "x"
    with pytest.raises(dataclasses.FrozenInstanceError):
        ReadAccount().total = 3
    with pytest.raises(TypeError):
        m.params["pos_max"] = 7
    with pytest.raises(TypeError):
        m.digests["r1.tsv"] = "0"
    record = UnitRecord("u", "g", 3, 0, {"seq": "ATG"})
    with pytest.raises(TypeError):
        record.meta["seq"] = "AAA"


def test_dc03_exceptions_carry_their_problems():
    err = ManifestError(["a", "b"])
    assert err.problems == ("a", "b")
    assert "a" in str(err) and "b" in str(err)
    text = str(ReaderError("r1.tsv", 4, "duplicate row"))
    assert "r1.tsv" in text and "4" in text and "duplicate row" in text


def test_dc04_invalid_drop_reason():
    # Any upper-case code is a reason: stored adapters declare their own (AB-07).
    assert Drop("t1", "LOST").reason == "LOST"
    with pytest.raises(ValueError):
        Drop("t1", "lost")


# --- Layer 1: manifest -------------------------------------------------------------------------


def test_ma01_tiny_ribo_loads(tmp_path):
    m = manifest.load(di.tiny_ribo(str(tmp_path)))
    assert (m.dataset_id, m.adapter) == ("tiny_ribo", "ribo")
    assert [(r.id, r.kind, len(r.files)) for r in m.replicates] == [
        ("R1", "INDEPENDENT", 1), ("R2", "INDEPENDENT", 2)]
    assert all(f.channel == "main" for r in m.replicates for f in r.files)
    assert len(m.digests) == 6
    assert all(os.path.isabs(f.path) for r in m.replicates for f in r.files)


BAD_MANIFEST = """\
[dataset]
id = "bad"
adapter = "rna"

[annotation]
table = "annotation.tsv"

[[replicates]]
id = "R1"
kind = "INDEPENDENT"
files = [{ path = "r1.tsv", checksum = "00000000000000000000000000000000" }]

[[replicates]]
id = "R1"
kind = "INDEPENDENT"
files = [{ path = "r2_lane1.tsv" }]

[[replicates]]
id = "P1"
kind = "PSEUDO"
files = [{ path = "r2_lane2.tsv" }]

[[replicates]]
id = "P2"
kind = "PSEUDO"
parent = "P1"
files = [{ path = "missing.tsv" }]
"""


def test_ma02_every_problem_is_listed(tmp_path):
    path = di.tiny_ribo(str(tmp_path), manifest=BAD_MANIFEST)
    with pytest.raises(ManifestError) as err:
        manifest.load(path)
    problems = err.value.problems
    assert len(problems) == 6, problems
    text = "\n".join(problems)
    for needle in ("duplicate replicate id 'R1'", "'P1': PSEUDO without a parent",
                   "'P2': parent 'P1' is not an INDEPENDENT", "missing file 'missing.tsv'",
                   "checksum mismatch for 'r1.tsv'", "unknown adapter 'rna'"):
        assert needle in text, needle


def test_ma03_fingerprint(tmp_path):
    path = di.tiny_ribo(str(tmp_path / "a"))
    fp = manifest.load(path).fingerprint
    shutil.copytree(tmp_path / "a", tmp_path / "elsewhere" / "b")
    assert manifest.load(str(tmp_path / "elsewhere" / "b" / "manifest.toml")).fingerprint == fp
    commented = "# a comment\n\n" + di.TINY_MANIFEST.replace("n_perm = 3", "n_perm   =   3  # x")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(commented)
    assert manifest.load(path).fingerprint == fp
    r1 = tmp_path / "a" / "r1.tsv"
    r1.write_bytes(r1.read_bytes().replace(b"t3\t1\t7", b"t3\t1\t8"))
    assert manifest.load(path).fingerprint != fp


# --- Layer 1: counts ---------------------------------------------------------------------------


def _tiny_units(tmp_path):
    m = manifest.load(di.tiny_ribo(str(tmp_path)))
    params = assemble.resolve_params(ribo.PARAM_DEFAULTS, m.params)
    records, drops = ribo.units(ribo.read(m, params), params)
    longs = {}
    for rep, _, lc in ribo.count_tables(m):
        longs.setdefault(rep, []).append(lc)
    return records, {d.unit_id for d in drops}, longs


def test_co01_r1(tmp_path):
    records, dropped, longs = _tiny_units(tmp_path)
    arrays, acc = counts.densify(longs["R1"], records, dropped)
    np.testing.assert_array_equal(arrays["t1"], di.EXPECTED["t1"]["R1"])
    np.testing.assert_array_equal(arrays["t2"], di.EXPECTED["t2"]["R1"])
    np.testing.assert_array_equal(arrays["t6"], np.zeros(7))
    assert acc == ReadAccount(22, 10, 5, 0, 7)


def test_co02_r2_two_files(tmp_path):
    records, dropped, longs = _tiny_units(tmp_path)
    arrays, acc = counts.densify(longs["R2"], records, dropped)
    assert arrays["t1"][9] == 3
    np.testing.assert_array_equal(arrays["t1"], di.EXPECTED["t1"]["R2"])
    assert acc == ReadAccount(17, 8, 0, 9, 0)


def _random_case(gen):
    records = [UnitRecord(f"u{k}", "g", int(gen.integers(1, 12)), 0) for k in range(6)]
    dropped = {"d0", "d1"}
    names = [r.id for r in records] + sorted(dropped) + ["x0", "x1"]
    longs = []
    for f in range(int(gen.integers(1, 4))):
        n = int(gen.integers(0, 40))
        longs.append(LongCounts(source=f"f{f}", unit_ids=gen.choice(names, size=n),
                                positions=gen.integers(0, 15, size=n),
                                counts=gen.integers(0, 9, size=n)))
    return records, dropped, longs


def test_co03_accounts_are_conserved():
    for seed in range(3):
        gen = np.random.default_rng(seed)
        for _ in range(100):
            records, dropped, longs = _random_case(gen)
            arrays, acc = counts.densify(longs, records, dropped)
            assert acc.is_conserved
            assert acc.assigned == sum(int(a.sum()) for a in arrays.values())
            assert acc.total == sum(int(lc.counts.sum()) for lc in longs)


def test_co04_row_order_does_not_matter():
    gen = np.random.default_rng(7)
    for _ in range(20):
        records, dropped, longs = _random_case(gen)
        shuffled = []
        for lc in longs:
            p = gen.permutation(len(lc.counts))
            shuffled.append(LongCounts(lc.source, lc.unit_ids[p], lc.positions[p],
                                       lc.counts[p]))
        a, acc_a = counts.densify(longs, records, dropped)
        b, acc_b = counts.densify(shuffled[::-1], records, dropped)
        assert acc_a == acc_b
        assert a.keys() == b.keys() and all(np.array_equal(a[k], b[k]) for k in a)


def test_co05_stack_fills_missing_units_with_zeros():
    # Added (DS-01): stack's zero arrays.
    records = [UnitRecord("a", "g", 2, 0), UnitRecord("b", "g", 3, 0)]
    out = counts.stack({"a": np.array([1, 2])}, records)
    assert [list(x) for x in out] == [[1, 2], [0, 0, 0]]


# --- Layer 1: featurekit -----------------------------------------------------------------------


def test_fk01_standardize():
    unit = np.array([[1.0, np.nan], [3.0, 2.0], [5.0, 4.0]])
    (out,), mean, sd = featurekit.standardize([unit])
    z = 1.2247449
    np.testing.assert_allclose(out[:, 0], [-z, 0, z], atol=1e-7)
    np.testing.assert_allclose(out[:, 1], [0, -z, z], atol=1e-7)
    np.testing.assert_allclose(mean, [3.0, 3.0])


def test_fk02_constant_column():
    (out,), _, sd = featurekit.standardize([np.full((4, 1), 2.5)])
    np.testing.assert_array_equal(out, np.zeros((4, 1)))
    assert sd[0] == 1.0


def test_fk03_quantile_codes_on_tiny_gc():
    gc = [np.full(12, 0.4), np.full(9, 0.6)]
    np.testing.assert_allclose(np.quantile(np.concatenate(gc), [0.2, 0.4, 0.6, 0.8]),
                               [0.4, 0.4, 0.6, 0.6])
    t1, t2 = featurekit.quantile_codes(gc, (0.2, 0.4, 0.6, 0.8))
    assert set(t1.tolist()) == {0} and set(t2.tolist()) == {2}


def test_fk04_categorical_out_of_range():
    with pytest.raises(ContractViolation) as err:
        featurekit.categorical([[0, 1], [2, 3, 1]], levels=3, unit_ids=["a", "b"])
    assert "unit 'b', position 1" in str(err.value)


def test_fk05_scale_nonzero():
    out = featurekit.scale_nonzero([np.array([[0.0], [1.0], [3.0]])])
    np.testing.assert_array_equal(out[0], [[0.0], [1.0], [3.0]])
    halved = featurekit.scale_nonzero([np.array([[0.0], [2.0], [6.0]])])  # sd 2
    np.testing.assert_array_equal(halved[0], [[0.0], [1.0], [3.0]])


def test_fk06_binary_continuous_and_codes():
    # Added (DS-01): the remaining helpers.
    with pytest.raises(ContractViolation):
        featurekit.binary([[0, 2]])
    with pytest.raises(ContractViolation):
        featurekit.continuous([np.array([[np.nan]])])
    assert featurekit.multi_categorical([np.array([[0, -1], [3, 3]])], 4).n_columns == 4
    np.testing.assert_array_equal(featurekit.combine_codes([[2, 3]], [[1, 0]], 10)[0], [21, 30])


# --- Layer 1: qc -------------------------------------------------------------------------------


def test_qc01_tiny_ribo_report(tmp_path):
    b = assemble.build(manifest.load(di.tiny_ribo(str(tmp_path))))
    q = b.qc
    assert (q.units_annotated, q.units_kept) == (6, 2)
    assert [(d.unit_id, d.reason) for d in q.drops] == di.EXPECTED_DROPS
    for rep, *numbers in di.EXPECTED_READS:
        assert q.reads[(rep, "main")] == ReadAccount(*numbers[:5])
        assert q.depth[rep] == tuple(numbers[5:])
    tables = qc.tables(q, "tiny_ribo")
    assert tables["qc_units"] == [("tiny_ribo", u, r) for u, r in di.EXPECTED_DROPS]
    assert tables["qc_reads"] == [("tiny_ribo", rep, "main", *numbers)
                                  for rep, *numbers in di.EXPECTED_READS]


def test_qc02_assigned_must_match_the_arrays(tmp_path):
    b = assemble.build(manifest.load(di.tiny_ribo(str(tmp_path))))
    accounts = dict(b.qc.reads)
    accounts[("R1", "main")] = ReadAccount(23, 11, 5, 0, 7)       # conserved, one too many
    with pytest.raises(ContractViolation, match="11 assigned, 10 in the dataset"):
        qc.report(6, list(b.qc.drops), accounts, b.dataset)
