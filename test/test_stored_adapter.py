"""Stored adapters: the declarative adapter (DA-01 .. DA-08, DA-10), the store, registry and
loading (ST-01 .. ST-09) and acceptance test AC-01. DA-09 is the unchanged MPRA suite
(test_data_mpra.py). Adapter builder spec section 10; deviations in
docs/ADAPTER_BUILDER_SPEC_CHANGES.md."""
from __future__ import annotations

import dataclasses
import glob
import importlib.util
import io
import os
import shutil
import stat
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest

from data import assemble, conformance, manifest, materialize, store
from data import featurekit as fk
from data.adapters import base, mpra
from data.adapters.build import publish
from data.adapters.build.drafts import DraftRepository
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import tables
from data.adapters.utils.definition import HASH_FILE, read_definition
from data.adapters.utils.errors import (AdapterExists, DefinitionModified, SpecError,
                                        StarlarkError)
from data.contracts import Drop, ReaderError, UnknownAdapter
from data.features.presets import mpra as mpra_fs
from service import convert

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORED = os.path.join(ROOT, "test", "stored")
NAME = "mpra_polysome_stored"
MPRA_DEF = os.path.join(STORED, NAME, "1.0.0")
MCHERRY = os.path.join(ROOT, "tmp", "gse114002_mcherry")


# --- Helpers -----------------------------------------------------------------------------------

def replaced(text: str, edits) -> str:
    for old, new in edits:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


def definition_copy(folder, *, yaml=(), star=()) -> str:
    """The stored MPRA definition copied to `folder`, with (old, new) edits of adapter.yaml and
    logic/features.star."""
    root = str(folder)
    shutil.copytree(MPRA_DEF, root)
    for rel, edits in (("adapter.yaml", yaml), (os.path.join("logic", "features.star"), star)):
        path = os.path.join(root, rel)
        with open(path, encoding="utf-8") as fh:
            text = replaced(fh.read(), edits)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    return root


def adapter_of(root: str) -> SpecAdapter:
    return SpecAdapter.from_definition(read_definition(root), reserved=base.builtins())


def build_with(adapter: SpecAdapter, manifest_path: str) -> assemble.BuildResult:
    with base.override(adapter):
        return assemble.build(manifest.load(manifest_path))


def same(x, y, path="") -> None:
    """Structural equality of builds: arrays exactly, dataclasses field by field, mappings in
    key order."""
    if isinstance(x, np.ndarray) or isinstance(y, np.ndarray):
        assert np.array_equal(np.asarray(x), np.asarray(y)), path
    elif dataclasses.is_dataclass(x):
        assert type(x) is type(y), path
        for f in dataclasses.fields(x):
            same(getattr(x, f.name), getattr(y, f.name), f"{path}.{f.name}")
    elif hasattr(x, "items"):
        assert list(x) == list(y), path
        for k in x:
            same(x[k], y[k], f"{path}[{k}]")
    elif isinstance(x, list | tuple):
        assert len(x) == len(y), path
        for k, (u, v) in enumerate(zip(x, y, strict=True)):
            same(u, v, f"{path}[{k}]")
    else:
        assert x == y, (path, x, y)


ADAPTER_KEYS = {"source", "manifest_fingerprint", "adapter_kind", "adapter_definition_hash"}


def assert_same_build(stored: assemble.BuildResult, ref: assemble.BuildResult) -> None:
    """AC-01: the same dataset, QC, catalog and plant arrays (delta 0.5); provenance differs
    only in the adapter keys."""
    ds, rs = stored.dataset, ref.dataset
    for f in ("replicates", "units", "channels", "counts", "covariates", "strata", "hypotheses",
              "mechanistic"):
        same(getattr(ds, f), getattr(rs, f), f)
    same(stored.qc, ref.qc, "qc")
    p, q = dict(ds.provenance), dict(rs.provenance)
    # a v1 stored adapter's params hold its feature params and its feature spec is the
    # embedded one: the params differ in where they are recorded, not in what they are
    assert {k for k in p.keys() | q.keys() if p.get(k) != q.get(k)} <= ADAPTER_KEYS | {
        "params", "features"}
    assert ({**p["params"], **p["features"]["params"]}
            == {**q["params"], **q["features"]["params"]})
    assert p["features"]["learned_sets"] == q["features"]["learned_sets"]
    assert [h.name for h in stored.catalog] == [h.name for h in ref.catalog]
    for h, g in zip(stored.catalog, ref.catalog, strict=True):
        assert (h.components, h.stratum, h.extra_baseline, h.description) == (
            g.components, g.stratum, g.extra_baseline, g.description), h.name
        same(h.plant(ds, 0.5), g.plant(rs, 0.5), h.name)


@pytest.fixture(scope="module")
def fx(tmp_path_factory):
    """The stored MPRA and mpra_polysome on the MPRA conformance fixture."""
    work = tmp_path_factory.mktemp("da")
    adapter = adapter_of(MPRA_DEF)
    with base.override(adapter):
        m = manifest.load(adapter.conformance_fixture(str(work / "stored")))
        built = assemble.build(m)
    ref_m = manifest.load(mpra.conformance_fixture(str(work / "ref")))
    # the stored (v1) adapter's params: mpra's loader params and its feature param nt_window
    params = assemble.loader_params(adapter, m)
    return SimpleNamespace(adapter=adapter, m=m, built=built, ref_m=ref_m, params=params,
                           ref=assemble.build(ref_m), raw=adapter.read(m, params),
                           ref_raw=mpra.read(ref_m, params))


@pytest.fixture
def home(tmp_path):
    """A fresh ADAPTER_HOME served in the calling process."""
    folder = str(tmp_path / "home")
    base.use_store(folder)
    yield folder
    base.use_store(None)


def publish_copy(tmp_path, home: str, version: str = "1.0.0", star=()):
    root = definition_copy(tmp_path / f"src-{version}", star=star,
                           yaml=[("version: 1.0.0", f"version: {version}")])
    return publish.publish(root, home, NAME, version, reserved=base.builtins())


def stored_manifest(folder, pin: str | None = None) -> manifest.Manifest:
    path = base.get(NAME).conformance_fixture(str(folder))
    if pin is not None:
        with open(path, encoding="utf-8") as fh:
            text = replaced(fh.read(), [(f'adapter = "{NAME}"\n',
                                         f'adapter = "{NAME}"\nadapter_version = "{pin}"\n')])
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    return manifest.load(path)


# --- Declarative adapter (DA) ------------------------------------------------------------------

def test_da01_wide_reader(fx):
    assert {u: f["seq"] for u, f in fx.raw.units.items()} == dict(fx.ref_raw.sequences)
    assert (fx.raw.totals, fx.raw.independent, fx.raw.n_positions) == (
        fx.ref_raw.totals, fx.ref_raw.independent, fx.ref_raw.n_positions)


def test_da02_long_reader(fx, tmp_path):
    folder = tmp_path / "long"
    shutil.copytree(fx.adapter.definition.fixture, folder)
    for t in mpra.count_tables_of(fx.ref_m, fx.params):     # every cell, zeros included
        rows = [f"{seq},{p},{n}" for seq, row in zip(t.leaders, t.counts.tolist(), strict=True)
                for p, n in enumerate(row)]
        (folder / t.relpath).write_text("utr,position,count\n" + "\n".join(rows) + "\n",
                                        encoding="utf-8")
    long = adapter_of(definition_copy(tmp_path / "def", yaml=[
        ("layout: wide", "layout: long"),
        ("    position_columns: digits\n    position_map: {param: fraction_map}\n",
         "    position_column: position\n    count_column: count\n")]))
    with base.override(long):
        built = assemble.build(manifest.load(str(folder / "manifest.toml")))
    for f in ("units", "counts"):
        same(getattr(built.dataset, f), getattr(fx.ref.dataset, f), f)
    for body, problem in (("AAA,0,1\nAAA,0,2\n", "repeated from line 2"),
                          ("AAA,0,1\nAAA,1,-1\n", "-1")):
        path = tmp_path / "bad.csv"
        path.write_text("utr,position,count\n" + body, encoding="utf-8")
        with pytest.raises(ReaderError) as err:
            tables.read_long(str(path), unit_column="utr", position_column="position",
                             count_column="count")
        assert err.value.line == 3 and problem in err.value.problem


def test_da03_position_map_merges_as_mpra(fx):
    assert [list(r) for r in fx.params["fraction_map"]] == [[0, 1, 2, 2], [0, 1, 2]]
    same(fx.adapter.count_tables(fx.m), mpra.count_tables(fx.ref_m))


def test_da04_hash_ids_and_groups(fx):
    assert sorted(f["seq"] for f in fx.raw.units.values()) == sorted(mpra.FIXTURE_LEADERS)
    assert all(uid == mpra.leader_id(f["seq"]) for uid, f in fx.raw.units.items())
    records, _ = fx.adapter.units(fx.raw, fx.params)
    assert records and all(r.group == mpra.group_of(r.meta["seq"], fx.params["n_groups"])
                           for r in records)


def test_da05_drop_rules(fx, tmp_path):
    records, drops = fx.adapter.units(fx.raw, fx.params)
    ref_records, ref_drops = mpra.units(fx.ref_raw, fx.params)
    assert [r.id for r in records] == [r.id for r in ref_records]
    assert drops == [d for rule in ("MISSING_REPLICATE", "LOW_READS") for d in ref_drops
                     if d.reason == rule]                 # rule by rule, each in unit order
    assert {d.reason for d in drops} == {"MISSING_REPLICATE", "LOW_READS"}

    def hooked(folder, reason):
        return adapter_of(definition_copy(tmp_path / folder, yaml=[
            ("    - {subsample:", "    - {starlark: {function: no_atg}}\n    - {subsample:"),
            ("drop_reasons: [MISSING_REPLICATE, LOW_READS, SUBSAMPLED]",
             "drop_reasons: [MISSING_REPLICATE, LOW_READS, SUBSAMPLED, NO_ATG]")],
            star=[("def uaug(unit):", f'def no_atg(unit, reads):\n    return None if "ATG" in '
                                      f'unit["seq"] else "{reason}"\n\ndef uaug(unit):')]))

    adapter = hooked("declared", "NO_ATG")
    _, found = adapter.units(adapter.read(fx.m, fx.params), fx.params)
    assert found == drops + [Drop(r.id, "NO_ATG") for r in ref_records
                                 if "ATG" not in r.meta["seq"]]
    assert any(d.reason == "NO_ATG" for d in found)
    adapter = hooked("undeclared", "OTHER")
    with pytest.raises(StarlarkError) as err:
        adapter.units(adapter.read(fx.m, fx.params), fx.params)
    assert (err.value.kind, err.value.function) == ("CONTRACT", "no_atg")


def test_da06_feature_encoding(fx):
    ds, rs = fx.built.dataset, fx.ref.dataset
    assert list(ds.hypotheses) == ["uaug", "uorf", "uaug_oof", "uaug_if", "shuffled", "kozak",
                                   "nt", "gc"]
    same(ds.covariates, rs.covariates, "covariates")
    same(ds.hypotheses, rs.hypotheses, "hypotheses")        # crossed, by_fraction, permute
    P = fx.raw.n_positions
    assert ds.hypotheses["kozak"].levels == 4 * 5 * P
    assert ds.hypotheses["nt"].levels == 4 * fx.params["nt_window"] * P


STRATUM = """\
  - name: gc_class
    role: stratum
    source: {starlark: {function: gc_class, input: unit}}
    encode: {categorical: {levels: 2}}
    doc: High or low GC content.
"""
GC_CLASS = ('def gc_class(unit):\n    return [1 if gc(unit["seq"]) >= 0.5 else 0] * '
            'unit["length"]\n\ndef uaug(unit):')


def test_da07_stratum(fx, tmp_path):
    adapter = adapter_of(definition_copy(tmp_path / "ok", yaml=[("\ncatalog:", STRATUM +
                                                                 "\ncatalog:")],
                                         star=[("def uaug(unit):", GC_CLASS)]))
    ds = build_with(adapter, adapter.conformance_fixture(str(tmp_path / "fx"))).dataset
    assert list(ds.strata) == ["gc_class"] and "gc_class" not in ds.covariates
    for u, codes in zip(ds.units, ds.strata["gc_class"], strict=True):
        expected = 1 if fk.gc_fraction(fx.raw.units[u.id]["seq"]) >= 0.5 else 0
        assert np.array_equal(codes, np.full(u.length, expected))
    crossed = STRATUM.replace("    doc:", "    cross_with_position: true\n    doc:")
    with pytest.raises(SpecError) as err:
        adapter_of(definition_copy(tmp_path / "crossed", yaml=[("\ncatalog:", crossed +
                                                                "\ncatalog:")],
                                   star=[("def uaug(unit):", GC_CLASS)]))
    assert any("a stratum must be categorical, not crossed" in p for p in err.value.problems)


SHUFFLED = ('  - {name: SHUFFLED, components: [shuffled], plant: {trend: {}}, '
            'role: negative_control,\n     description: "negative control: the UAUG labels '
            'permuted among the leaders"}\n')


def test_da08_catalog_and_plants(fx, tmp_path):
    assert [h.name for h in fx.built.catalog] == [h.name for h in fx.ref.catalog]
    for h, g in zip(fx.built.catalog, fx.ref.catalog, strict=True):
        same(h.plant(fx.built.dataset, 0.5), g.plant(fx.ref.dataset, 0.5), h.name)
    everything = {f.name for f in fx.adapter.spec.features}
    reordered = adapter_of(definition_copy(tmp_path / "order", yaml=[
        (SHUFFLED, ""), ("catalog:\n", "catalog:\n" + SHUFFLED)]))
    names = [name for name, _, _ in mpra_fs.CATALOG]
    assert [h.name for h in reordered.catalog(fx.params, everything)] == [
        "SHUFFLED", *[n for n in names if n != "SHUFFLED"]]
    bad = adapter_of(definition_copy(tmp_path / "plant", yaml=[
        ("{name: UAUG, components: [uaug], plant: {trend: {}},",
         "{name: UAUG, components: [uaug], plant: {starlark: {function: bad_plant}},")],
        star=[("def uaug(unit):", "def bad_plant(info):\n    return [1.0]\n\ndef uaug(unit):")]))
    plant = bad.catalog(fx.params, everything)[0].plant
    with pytest.raises(StarlarkError) as err:
        plant(fx.built.dataset, 0.5)
    assert (err.value.kind, err.value.function) == ("CONTRACT", "bad_plant")


STORED_DEFS = sorted(os.path.dirname(p) for p in glob.glob(os.path.join(STORED, "*", "*",
                                                                        "adapter.yaml")))


@pytest.mark.parametrize("check", sorted(conformance.CHECKS))
@pytest.mark.parametrize("root", STORED_DEFS, ids=lambda p: os.path.relpath(p, STORED))
def test_da10_conformance(root, check, tmp_path):
    adapter = adapter_of(root)
    with base.override(adapter):
        assert conformance.CHECKS[check](adapter.conformance_fixture, str(tmp_path)) == []


# --- Store, registry and loading (ST) ----------------------------------------------------------

def test_st01_publish_is_atomic_with_its_hash(tmp_path, home):
    ref = publish_copy(tmp_path, home)
    with open(os.path.join(home, NAME, "1.0.0", HASH_FILE), encoding="ascii") as fh:
        assert fh.read().strip() == ref.definition_hash == read_definition(
            MPRA_DEF).definition_hash
    assert os.listdir(home) == [NAME]                   # no temporary directory left
    with pytest.raises(AdapterExists):
        publish.publish(str(tmp_path / "src-1.0.0"), home, NAME, "1.0.0",
                        reserved=base.builtins())


def test_st02_edited_definition_is_refused(tmp_path, home):
    publish_copy(tmp_path, home)
    path = os.path.join(home, NAME, "1.0.0", "logic", "features.star")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n# edited\n")
    with pytest.raises(DefinitionModified):
        base.repository().open(NAME, "1.0.0")
    with pytest.raises(DefinitionModified):
        base.get(NAME)


def test_st03_latest_is_semantic(tmp_path, home):
    for version in ("1.10.0", "1.9.0"):
        publish_copy(tmp_path, home, version)
    repo = base.repository()
    assert [r.version for r in repo.versions(NAME)] == ["1.9.0", "1.10.0"]
    assert repo.latest(NAME).version == "1.10.0" == base.get(NAME).version


def test_st04_registry(tmp_path, home):
    publish_copy(tmp_path, home)
    assert base.get("mpra_polysome") is mpra.ADAPTER
    assert base.get(NAME).kind == "stored"
    with pytest.raises(UnknownAdapter) as err:
        base.get("nope")
    assert {"mpra_polysome", "ribo", NAME} <= set(err.value.known)


def test_st05_version_pinning(tmp_path, home):
    for version in ("1.0.0", "1.1.0"):
        publish_copy(tmp_path, home, version)
    for pin, version, codes in ((None, "1.1.0", ["ADAPTER_VERSION_NOT_PINNED"]),
                                ("1.0.0", "1.0.0", [])):
        m = stored_manifest(tmp_path / f"fx-{pin}", pin)
        assert (m.adapter_version, m.adapter_pinned) == (version, pin is not None)
        built = assemble.build(m)
        assert built.adapter == (NAME, version)
        assert [w.code for w in convert.dataset_warnings(m, built)] == codes


def test_st06_provenance_of_a_stored_build(tmp_path, home, fx):
    ref = publish_copy(tmp_path, home)
    base.get(NAME)                          # served by the store
    built = assemble.build(stored_manifest(tmp_path / "fx"))
    p = built.dataset.provenance
    assert (p["adapter_kind"], p["adapter_version"], p["adapter_definition_hash"]) == (
        "stored", "1.0.0", ref.definition_hash)
    assert assemble.check_contract(built.dataset, built.catalog,
                                   materialize.build_defaults(built)) == []
    builtin = dataclasses.replace(fx.ref.dataset, provenance={**fx.ref.dataset.provenance,
                                                              "adapter_kind": "stored"})
    assert assemble.check_contract(builtin, fx.ref.catalog,
                                   materialize.build_defaults(fx.ref))


def test_st07_a_changed_definition_misses_the_cache(tmp_path, home):
    cache = str(tmp_path / "cache")
    publish_copy(tmp_path, home, "1.0.0")
    m = stored_manifest(tmp_path / "fx")
    assert [store.cached_build(m, cache)[1] for _ in range(2)] == [False, True]
    publish_copy(tmp_path, home, "1.0.1", star=[("def uaug(unit):",
                                                 "def uaug(unit):  # one changed line")])
    m2 = manifest.load(os.path.join(m.root, "manifest.toml"))
    assert m2.adapter_version == "1.0.1" and m2.fingerprint != m.fingerprint
    assert store.key(m2, base.for_manifest(m2)) != store.key(m, base.for_manifest(m))
    assert store.cached_build(m2, cache)[1] is False


def zip_of(entries) -> bytes:
    """A zip of (name, text) entries; a ZipInfo entry is written as given."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, text in entries:
            zf.writestr(name, text)
    return out.getvalue()


def symlink(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


@pytest.mark.parametrize("entries", [
    [("adapter.yaml", "x"), ("../x", "x")],
    [("adapter.yaml", "x"), ("/abs/adapter.yaml", "x")],
    [("adapter.yaml", "x"), (symlink("logic/link.star"), "/etc/passwd")],
    [(f"logic/f{k}.star", "") for k in range(1001)],
], ids=["dotdot", "absolute", "symlink", "1001-entries"])
def test_st08_import_rejects_bad_zips(home, entries):
    drafts = DraftRepository(home, base.builtins())
    with pytest.raises(SpecError):
        publish.import_zip(zip_of(entries), drafts)
    assert drafts.list() == [] and os.listdir(drafts.root) == []


def test_st09_export_import_round_trip(tmp_path, home):
    ref = publish_copy(tmp_path, home)
    drafts = DraftRepository(home, base.builtins())
    draft = publish.import_zip(publish.export_zip(home, NAME, "1.0.0"), drafts)
    assert (draft.name, draft.version) == (NAME, "1.0.0")
    assert read_definition(drafts.path(draft.id)).definition_hash == ref.definition_hash
    assert [r.version for r in base.repository().versions(NAME)] == ["1.0.0"]


# --- Acceptance (AC-01, M1) --------------------------------------------------------------------

def test_ac01_fixture(fx):
    assert_same_build(fx.built, fx.ref)


@pytest.mark.slow
@pytest.mark.skipif(not os.path.isdir(MCHERRY), reason="mCherry data not in tmp/")
@pytest.mark.skipif(importlib.util.find_spec("RNA") is None, reason="ViennaRNA not installed")
def test_ac01_mcherry_sample(tmp_path):
    with open(os.path.join(MCHERRY, "manifest.toml"), encoding="utf-8") as fh:
        text = fh.read()
    for name in ("GSM3130441_mcherry_1.csv.gz", "GSM3130442_mcherry_2.csv.gz"):
        text = replaced(text, [(f'"{name}"', '"' + os.path.join(MCHERRY, name).replace(
            "\\", "/") + '"')])
    assert "max_units = 20000" in text
    paths = {}
    for adapter in ("mpra_polysome", NAME):
        paths[adapter] = tmp_path / f"{adapter}.toml"
        paths[adapter].write_text(replaced(text, [('adapter = "mpra_polysome"',
                                                   f'adapter = "{adapter}"')]),
                                  encoding="utf-8")
    ref = assemble.build(manifest.load(str(paths["mpra_polysome"])))
    stored = build_with(adapter_of(MPRA_DEF), str(paths[NAME]))
    assert len(stored.dataset.units) > 10000
    assert_same_build(stored, ref)
