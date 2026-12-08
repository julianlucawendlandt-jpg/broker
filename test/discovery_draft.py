"""A small stored adapter and its datasets, for the discovery tests.

The adapter reads wide polysome tables (any number of fractions, two independent replicates) of
random leaders; `dataset` writes such a table set with a manifest, optionally with a planted
motif that shifts reads toward the last fraction; `synthetic` writes the calibration data of
discovery spec 11.2 and 11.3, made by `discovery_synth.make_dataset`. `make_demo` writes the
adapter (a draft folder with its fixture) and a dataset; discovery runs on the loaded dataset
(separation spec 6.4).
"""
from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from discovery_synth import Effect, make_dataset

from data import assemble, discovery_runs, learned, manifest
from data.adapters import base
from data.adapters.build.drafts import DraftRepository
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils.definition import read_definition
from data.contracts import LoadedDataset

NAME, VERSION = "disc_demo", "1.0.0"
SPEC = """\
spec_version: 1
name: {name}
version: 1.0.0
description: Random leaders by polysome fraction.
unit: one leader
positions: the polysome fractions

params:
  min_reads:
    type: int
    default: 1
    min: 0
    doc: Fewer reads in an independent replicate drop the leader.

inputs:
  counts:
    format: csv
    layout: wide
    unit_field: seq
    unit_column: utr
    position_columns: digits
    normalize_unit: upper_t

units:
  id: {{hash: {{of: seq, purpose: id}}}}
  group: {{hash_buckets: {{of: seq, purpose: group, n: 4}}}}
  length: n_positions
  anchor: 0
  drop_rules:
    - {{missing_replicate: {{reason: MISSING_REPLICATE}}}}
    - {{min_reads: {{n: {{param: min_reads}}, reason: LOW_READS}}}}

drop_reasons: [MISSING_REPLICATE, LOW_READS]

features:
  # the fraction index, the baseline of every test
  - name: fraction
    role: covariate
    source: {{position_index: {{}}}}
    encode: {{categorical: {{}}}}
    doc: The fraction.
  - name: last3
    role: hypothesis
    source: {{window: {{of: seq, last: 3, alphabet: dna}}}}
    encode: {{multi_categorical: {{}}}}
    cross_with_position: true
    doc: The last three bases.

catalog:
  - name: LAST3
    components: [last3]
    plant: {{trend: {{}}}}
    description: the last three bases
"""
MOTIF = "CTGAC"


def random_leaders(rng: np.random.Generator, n: int, lengths: tuple[int, int]) -> list[str]:
    """n random ACGT leaders of lengths[0] .. lengths[1] nt, duplicates removed."""
    seqs = ["".join(rng.choice(list("ACGT"), size=int(k)))
            for k in rng.integers(lengths[0], lengths[1] + 1, n)]
    return list(dict.fromkeys(seqs))


def tables(seqs: Sequence[str], counts: np.ndarray, *, name: str,
           dataset_id: str) -> list[tuple[str, bytes]]:
    """(relative path, bytes) of a manifest and one wide table per replicate of `counts`
    (replicates, leaders, fractions), the replicates INDEPENDENT R1, R2, ..."""
    reps = range(1, len(counts) + 1)
    files = [("manifest.toml", (f'[dataset]\nid = "{dataset_id}"\nadapter = "{name}"\n\n'
                                + "".join(f'[[replicates]]\nid = "R{r}"\nkind = "INDEPENDENT"\n'
                                          f'files = [{{ path = "r{r}.csv" }}]\n\n'
                                          for r in reps)).encode())]
    header = ",utr," + ",".join(f"{b:02d}" for b in range(counts.shape[2]))
    for r, rows in zip(reps, counts, strict=True):
        lines = [header] + [f"{k},{s}," + ",".join(str(int(x)) for x in row)
                            for k, (s, row) in enumerate(zip(seqs, rows, strict=True))]
        files.append((f"r{r}.csv", ("\n".join(lines) + "\n").encode()))
    return files


def sample_counts(alpha: np.ndarray, rng: np.random.Generator,
                  depth: Callable[[np.random.Generator, int], np.ndarray]) -> np.ndarray:
    """(2, leaders, fractions): per replicate the leaders' depths `depth(rng, n)`, then leader
    k's reads multinomial over the fractions with propensities alpha[k]."""
    out = []
    for _ in (1, 2):
        depths = depth(rng, len(alpha))
        out.append([rng.multinomial(d, p) for d, p in zip(depths, alpha, strict=True)])
    return np.array(out, dtype=np.int64)


def dataset(n: int, seed: int, *, name: str = NAME, delta: float = 0.0,
            lengths: tuple[int, int] = (20, 40)) -> list[tuple[str, bytes]]:
    """`tables` of n random leaders in four fractions (Poisson depths); a leader holding MOTIF
    has its fraction propensities shifted by `delta` toward the last."""
    rng = np.random.default_rng(seed)
    seqs = random_leaders(rng, n, lengths)
    alpha = rng.dirichlet(np.full(4, 20.0), size=len(seqs))
    tilt = np.exp(delta * np.arange(4) / 3)
    alpha = np.where([[MOTIF in s] for s in seqs], alpha * tilt, alpha)
    alpha /= alpha.sum(axis=1, keepdims=True)
    counts = sample_counts(alpha, rng, lambda g, k: g.poisson(30, k) + 4)
    return tables(seqs, counts, name=name, dataset_id=f"discovery_{seed}")


def synthetic(n: int, seed: int, *, name: str = NAME, delta: float = 0.0
              ) -> list[tuple[str, bytes]]:
    """The calibration data (discovery spec 11.2, 11.3): `tables` of `make_dataset` with n
    random leaders of 50 .. 200 nt in six fractions (per leader Dirichlet(20) propensities
    shared by both replicates, depth per leader and replicate log-normal with median 200 and
    sigma 1); a leader with MOTIF in its first 40 nt has its propensities shifted toward the
    last fraction by `delta` in log-odds."""
    synth = make_dataset(n, (50, 200), "ACGT", seed=seed,
                         effects=[Effect(lambda s: MOTIF in s[:40], delta)])
    return tables(synth.data.sequences, synth.data.counts, name=name,
                  dataset_id=f"synthetic_{seed}")


def write_files(folder: str, files: Sequence[tuple[str, bytes]]) -> str:
    os.makedirs(folder, exist_ok=True)
    for rel, payload in files:
        path = os.path.join(folder, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(payload)
    return folder


def write_adapter(folder: str, *, n_fixture: int = 40, seed: int = 1,
                  fixture_lengths: tuple[int, int] = (20, 40)) -> str:
    """The demo adapter's definition (adapter.yaml, a fixture of n_fixture leaders) in
    `folder`."""
    os.makedirs(os.path.join(folder, "fixture"), exist_ok=True)
    with open(os.path.join(folder, "adapter.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(SPEC.format(name=NAME))
    write_files(os.path.join(folder, "fixture"),
                dataset(n_fixture, seed + 1000, lengths=fixture_lengths))
    return folder


@dataclass
class Demo:
    """The demo adapter, a dataset of it and the stores of a discovery test."""
    adapter: SpecAdapter
    data_dir: str
    root: str                           # the discovery store
    learned_root: str

    @property
    def manifest_path(self) -> str:
        return os.path.join(self.data_dir, "manifest.toml")

    @contextlib.contextmanager
    def serve(self) -> Iterator[SpecAdapter]:
        with base.override(self.adapter):
            yield self.adapter

    def load(self) -> LoadedDataset:
        with self.serve():
            return assemble.load(manifest.load(self.manifest_path))

    def replace_data(self, files: Sequence[tuple[str, bytes]]) -> None:
        for name in os.listdir(self.data_dir):
            os.remove(os.path.join(self.data_dir, name))
        write_files(self.data_dir, files)

    def run(self, module, request, **kw) -> discovery_runs.RunInfo:
        return discovery_runs.run_discovery(self.load(), module, request, root=self.root, **kw)

    def learned_set(self, run_id: str, selection, prefix: str = "disc_") -> learned.LearnedSet:
        return discovery_runs.create_learned_set(run_id, selection, prefix, root=self.root,
                                                 learned_root=self.learned_root)


def make_draft(home: str, **kw) -> tuple[DraftRepository, str]:
    """(the repository, the id) of a draft of the demo adapter (`write_adapter`'s keywords)."""
    drafts = DraftRepository(home)
    with drafts.staging() as tmp:
        folder = write_adapter(os.path.join(tmp, "draft"), **kw)
        return drafts, drafts.adopt(folder, NAME, VERSION).id


def make_demo(home: str, *, n_data: int = 400, seed: int = 1, n_fixture: int = 40,
              delta: float = 0.0, fixture_lengths: tuple[int, int] = (20, 40),
              data: list[tuple[str, bytes]] | None = None) -> Demo:
    """The demo adapter (fixture of n_fixture leaders of fixture_lengths) and a dataset:
    `data`, else `dataset` of n_data leaders; the stores under `home`."""
    folder = write_adapter(os.path.join(home, "adapter"), n_fixture=n_fixture, seed=seed,
                           fixture_lengths=fixture_lengths)
    adapter = SpecAdapter.from_definition(read_definition(folder))
    data_dir = write_files(os.path.join(home, "data"),
                           dataset(n_data, seed, delta=delta) if data is None else data)
    return Demo(adapter=adapter, data_dir=data_dir, root=os.path.join(home, "discovery"),
                learned_root=os.path.join(home, "learned"))


def write_demo(out: str) -> None:
    """The demo adapter's files for the frontend fixtures (frontend/scripts/fixtures.mjs): its
    adapter.yaml, fixture/ (as make_demo) and data/ (a dataset of 1700 leaders: at cap 0.8 and
    subsample 0.8, the last step's strength subsamples hold the 1000 units required)."""
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "adapter.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(SPEC.format(name=NAME))
    for folder, files in (("fixture", dataset(40, 1001)), ("data", dataset(1700, 1))):
        os.makedirs(os.path.join(out, folder), exist_ok=True)
        for rel, payload in files:
            with open(os.path.join(out, folder, rel), "wb") as fh:
                fh.write(payload)


if __name__ == "__main__":
    import sys
    write_demo(sys.argv[1])
