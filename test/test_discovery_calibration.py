"""Calibration acceptance of the discovery schemes (discovery spec section 11) and the gate of the
pattern-finding discovery modules (discovery modules spec section 8): null calibration NC-01 ..
NC-04, power control PC-01, PC-02, PC-04, PC-05, the cost runs and E2E-10. Deviations in
docs/DISCOVERY_SPEC_CHANGES.md and docs/DISCOVERY_MODULES_SPEC_CHANGES.md.

Each run: a fresh draft with discovery data (a `DraftOf`: synthetic data through the demo
adapter, or the mCherry library through the stored MPRA adapter), a discovery run, TopN(10,
include_weak) applied through `apply_run`, then the full analysis of the applied features
through the applied draft's adapter, so the exclusion rule (I-1) is the one the product uses:
the units outside the training-unit set are judged (blind: every unit). `insample`, the
harness's positive control, is judged on the units discovery used.

The null data: synthetic data without an effect, and the mCherry library with its leaders
permuted (one permutation of the leader set per seed relabels both replicates, so each profile
keeps its pairing across replicates and loses its sequence). The mCherry tests need
tmp/gse114002_mcherry (GEO GSE114002, not in the repository) and are skipped without it.

Marked `calibration` and `slow` (hours): `pytest -m calibration`. The NC tests write their
results to src/data/discovery/certification.json (`test_certification_record`, last).
`test_harness_smoke` (slow) runs the same path on small data.
"""
from __future__ import annotations

import collections
import dataclasses
import datetime as dt
import gzip
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pytest
from discovery_draft import MOTIF, NAME, make_draft, synthetic, tables
from discovery_synth import Effect, Plant, holds_pair, make_dataset, spaced_pair
from scipy import stats

from core import planner
from data import assemble, manifest, specs
from data.adapters import base
from data.adapters.build import discover as disc
from data.adapters.build import publish, validate
from data.adapters.build.drafts import DraftRepository, data_dir
from data.adapters.load.adapter import SpecAdapter
from data.adapters.utils import spec as s
from data.adapters.utils.definition import FIXTURE_MANIFEST, read_definition
from data.adapters.utils.discovered import run_dir
from data.adapters.utils.discovery import DiscoveryData, DiscoveryModule
from data.adapters.utils.unitset import UnitSet
from data.discovery import gapped_pair, kmer_assoc, registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MCHERRY = os.path.join(ROOT, "tmp", "gse114002_mcherry")
MPRA, MPRA_VERSION = "mpra_polysome_stored", "1.0.0"
MPRA_DEF = os.path.join(ROOT, "test", "stored", MPRA, MPRA_VERSION)
N_UNITS = 20_000
N_PATTERN_UNITS = 40_000            # PC-04, PC-05
MCHERRY_UNITS = 20_000              # the manifest's max_units; the cost runs keep every leader
TOP = 10                            # TopN(10, include_weak=True)
ALPHA = 0.05
N_PERM = 199
R_NULL = 50                         # seeds per (discovery module, scheme, null data)
R_POWER = 20
PC_DELTAS = (0.2, 0.3, 0.5)
ORACLE, RANDOM = "test_planted_oracle", "test_random_kmer"
PATTERN_MODULES = (kmer_assoc.NAME, gapped_pair.NAME)

needs_mcherry = pytest.mark.skipif(not os.path.isdir(MCHERRY),
                                   reason="the mCherry library is not in tmp/gse114002_mcherry")

Files = list[tuple[str, bytes]]
DraftOf = Callable[[str, int], tuple[DraftRepository, str]]     # (home, seed) -> (drafts, id)
Artifact = Mapping[str, Any]


@dataclass(frozen=True)
class Outcome:
    """One calibration run: its stop reason and consumed share, and per applied candidate key
    its status, the verdict label of its feature and its artifact."""
    stop: str
    fraction: float
    status: Mapping[str, str]
    labels: Mapping[str, str]
    artifacts: Mapping[str, Artifact] = dataclasses.field(default_factory=dict)


@dataclass(frozen=True)
class Rate:
    """False RECOVERABLE labels over n_runs x TOP judged features, with the 95 %
    Clopper-Pearson interval, and the share of runs with at least one (FWER)."""
    n_runs: int
    false: int
    p_hat: float
    ci: tuple[float, float]
    fwer: float


def module(name: str) -> DiscoveryModule:
    return registry.get_discovery_module(name, testing=True)


# --- Discovery data ----------------------------------------------------------------------------

def demo_draft(files: Callable[[int], Files]) -> DraftOf:
    """A draft of the demo adapter with `files(seed)` as its discovery data."""
    return lambda home, seed: make_draft(home, data=files(seed))


def synthetic_draft(n_units: int = N_UNITS, delta: float = 0.0) -> DraftOf:
    """The calibration data (`discovery_draft.synthetic`): MOTIF in the first 40 nt, `delta`."""
    return demo_draft(lambda seed: synthetic(n_units, seed, delta=delta))


def as_files(data: DiscoveryData, seed: int) -> Files:
    return tables(data.sequences, data.counts, name=NAME, dataset_id=f"synthetic_{seed}")


def replaced(text: str, pattern: str, new: str) -> str:
    out, n = re.subn(pattern, new, text, flags=re.MULTILINE)
    assert n == 1, pattern
    return out


def mcherry_files(seed: int | None, max_units: int = MCHERRY_UNITS) -> Files:
    """The mCherry library as discovery data: its manifest without the folding (structure none)
    and with `max_units`; with a seed, the leaders permuted (the null, see the module doc)."""
    with open(os.path.join(MCHERRY, FIXTURE_MANIFEST), encoding="utf-8") as fh:
        text = replaced(fh.read(), r'^structure = "vienna"$', 'structure = "none"')
    text = replaced(text, r"^max_units = \d+", f"max_units = {max_units}")
    tables_ = {}
    for path in sorted(os.listdir(MCHERRY)):
        if path.endswith(".csv.gz"):
            with open(os.path.join(MCHERRY, path), "rb") as fh:
                tables_[path] = fh.read()
    if seed is not None:
        rows = {path: gzip.decompress(raw).decode("ascii").splitlines()
                for path, raw in tables_.items()}
        split = {path: [line.split(",", 2) for line in lines[1:]] for path, lines in rows.items()}
        leaders = sorted({row[1] for found in split.values() for row in found})
        new = dict(zip(leaders, np.random.default_rng(seed).permutation(leaders), strict=True))
        tables_ = {path: gzip.compress("\n".join(
            [rows[path][0]] + [f"{k},{new[u]},{rest}" for k, u, rest in split[path]]
        ).encode("ascii") + b"\n", compresslevel=1) for path in tables_}
    return [(FIXTURE_MANIFEST, text.encode("utf-8")), *tables_.items()]


def mcherry_draft(*, permute: bool, max_units: int = MCHERRY_UNITS) -> DraftOf:
    """A draft of the stored MPRA adapter with the mCherry library (permuted by the seed if
    `permute`) as its discovery data."""
    def draft(home: str, seed: int) -> tuple[DraftRepository, str]:
        drafts = DraftRepository(home)
        with drafts.staging() as tmp:
            folder = os.path.join(tmp, "draft")
            shutil.copytree(MPRA_DEF, folder)
            draft_id = drafts.adopt(folder, MPRA, MPRA_VERSION).id
        disc.replace_data(drafts, draft_id, mcherry_files(seed if permute else None, max_units),
                          1 << 31)
        return drafts, draft_id
    return draft


NULLS: dict[str, DraftOf] = {"synthetic": synthetic_draft(),
                             "mcherry": mcherry_draft(permute=True)}


# --- One run -----------------------------------------------------------------------------------

def evaluation_adapter(root: str, run_id: str, insample: bool) -> SpecAdapter:
    """The applied draft's adapter, checked in full (V-01 .. V-16). insample: its training-unit
    set emptied first, so the analysis judges the units discovery used (the leak NC-03 must
    detect); checked by V-01 .. V-05 only, as V-15 forbids insample in a draft."""
    if not insample:
        return SpecAdapter.from_definition(read_definition(root))
    with open(os.path.join(root, *run_dir(run_id).split("/"), disc.UNITS_FILE), "wb") as fh:
        fh.write(UnitSet(np.zeros(0, dtype=np.uint64)).to_bytes())
    definition = read_definition(root)
    return SpecAdapter(definition, s.check(definition.spec_text,
                                           logic_files=set(definition.logic)))


def build(adapter: SpecAdapter, manifest_path: str) -> assemble.BuildResult:
    with base.override(adapter):
        return assemble.build(manifest.load(manifest_path))


def verdicts(adapter: SpecAdapter, built: assemble.BuildResult, names: Sequence[str],
             analysis: Mapping[str, Any]) -> dict[str, str]:
    """The T10 label of each catalog entry in `names`: the full analysis of `built` (built
    through `adapter`)."""
    with base.override(adapter):
        found = specs.build(built.dataset, built.catalog, adapter.analysis_defaults,
                            {**analysis, "hypotheses": list(names)})
        labels = {}
        for spec in found:
            rs = planner.run(built.dataset, spec)
            labels.update({h: rs.outcomes[("T10", h)].value.label for h in spec.hypotheses})
    return labels


def calibration_run(home: str, discovery_module: DiscoveryModule, scheme: str, seed: int, *,
                    draft: DraftOf = NULLS["synthetic"],
                    schedule: Sequence[float] | None = None,
                    min_subsample_units: int = disc.MIN_SUBSAMPLE_UNITS,
                    analysis: Mapping[str, Any] | None = None) -> Outcome:
    """Discovery with `scheme` (seed `seed`; `schedule` [cap] for a fixed split) on the data of
    `draft(home, seed)`, TopN(10, include_weak) applied, then the analysis (n_perm 199, alpha
    0.05, or `analysis`) of the applied features."""
    drafts, draft_id = draft(home, seed)
    try:
        root = drafts.path(draft_id)
        fixed = {} if schedule is None else {"schedule": tuple(schedule), "cap": schedule[-1]}
        request = disc.DiscoveryRequest(
            module=discovery_module.info.name, params={},
            scheme=disc.SchemeRequest(type=scheme, seed=seed, **fixed))
        info = disc.run_discovery(root, discovery_module, request,
                                  min_subsample_units=min_subsample_units)
        rows = [r for r in disc.run_detail(drafts, draft_id, info.run_id)["candidates"]
                if r["status"] != "DROPPED"][:TOP]
        status = {r["key"]: r["status"] for r in rows}
        found = disc.read_json(os.path.join(disc.run_folder(root, info.run_id),
                                            disc.CANDIDATES_FILE))["candidates"]
        artifacts = {c["key"]: c["artifact"] for c in found if c["key"] in status}
        labels: dict[str, str] = {}
        if rows:
            disc.apply_run(drafts, draft_id, info.run_id, disc.TopN(TOP, include_weak=True))
            catalog = {r["feature_name_preview"].upper(): r["key"] for r in rows}
            adapter = evaluation_adapter(root, info.run_id, scheme == "insample")
            judged = verdicts(adapter, build(adapter, os.path.join(data_dir(root),
                                                                   FIXTURE_MANIFEST)),
                              list(catalog), {"n_perm": N_PERM, "alpha": ALPHA, "seed": seed,
                                              **(analysis or {})})
            labels = {catalog[name]: label for name, label in judged.items()}
        return Outcome(stop=info.stop, fraction=float(info.consumption["fraction"]),
                       status=status, labels=labels, artifacts=artifacts)
    finally:
        drafts.delete(draft_id)


def false_rate(outcomes: Sequence[Outcome]) -> Rate:
    """Every RECOVERABLE label is false under the null; the denominator is runs x TOP."""
    hits = [sum(label == "RECOVERABLE" for label in o.labels.values()) for o in outcomes]
    k, n = sum(hits), len(outcomes) * TOP
    lo = 0.0 if k == 0 else float(stats.beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(stats.beta.ppf(0.975, k + 1, n - k))
    return Rate(n_runs=len(outcomes), false=k, p_hat=k / n, ci=(lo, hi),
                fwer=float(np.mean([h > 0 for h in hits])))


# --- Null calibration (NC) ---------------------------------------------------------------------

class NullRuns:
    """The R_NULL outcomes of each (discovery module, scheme, null data), computed once per
    session."""

    def __init__(self, home: str):
        self.home, self.done = home, {}

    def __call__(self, name: str, scheme: str, data: str = "synthetic") -> list[Outcome]:
        if (name, scheme, data) not in self.done:
            home = os.path.join(self.home, f"{name}_{scheme}_{data}")
            os.makedirs(home, exist_ok=True)
            self.done[name, scheme, data] = [
                calibration_run(home, module(name), scheme, seed, draft=NULLS[data])
                for seed in range(R_NULL)]
        return self.done[name, scheme, data]


@pytest.fixture(scope="module")
def null(tmp_path_factory):
    return NullRuns(str(tmp_path_factory.mktemp("calibration_null")))


def null_cases() -> list[Any]:
    """NC-01's (discovery module, null data): the registry's modules, the pattern modules
    (registered or pending) and the planted oracle on synthetic data; the pattern modules also
    on mCherry (their gate, discovery modules spec 8)."""
    names = dict.fromkeys([*registry.modules(), *PATTERN_MODULES, ORACLE])
    return [*(pytest.param(name, "synthetic", id=f"{name}-synthetic") for name in names),
            *(pytest.param(name, "mcherry", id=f"{name}-mcherry", marks=needs_mcherry)
              for name in PATTERN_MODULES)]


def by_stop(outcomes: Sequence[Outcome]) -> dict[str, Rate]:
    return {stop: false_rate([o for o in outcomes if o.stop == stop])
            for stop in ("SATURATED", "CAP") if any(o.stop == stop for o in outcomes)}


@pytest.mark.parametrize("name, data", null_cases())
@pytest.mark.calibration
@pytest.mark.slow
def test_nc01_adaptive_is_calibrated(null, name, data):
    rate = false_rate(null(name, "adaptive", data))
    print(f"NC-01 {name} adaptive on {data}: {rate}")
    assert rate.ci[0] <= ALPHA, rate


@pytest.mark.parametrize("name, data", null_cases())
@pytest.mark.calibration
@pytest.mark.slow
def test_nc02_adaptive_is_calibrated_by_stop_reason(null, name, data):
    rates = by_stop(null(name, "adaptive", data))
    print(f"NC-02 {name} adaptive on {data}: {rates}")
    assert all(rate.ci[0] <= ALPHA for rate in rates.values()), rates


@pytest.mark.calibration
@pytest.mark.slow
def test_nc03_insample_leak_is_detected(null):
    """The harness's positive control: in-sample selection by the oracle is not calibrated."""
    rate = false_rate(null(ORACLE, "insample"))
    print(f"NC-03 {ORACLE} insample: {rate}")
    assert rate.ci[0] > ALPHA, rate


@pytest.mark.calibration
@pytest.mark.slow
def test_nc04_blind_is_calibrated(null):
    rate = false_rate(null(RANDOM, "blind"))
    print(f"NC-04 {RANDOM} blind: {rate}")
    assert rate.ci[0] <= ALPHA, rate


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def calibrated(outcomes: Sequence[Outcome], scheme: str) -> bool:
    """The CI lower bound at most alpha, for adaptive also within each stop reason."""
    return false_rate(outcomes).ci[0] <= ALPHA and (scheme != "adaptive" or all(
        r.ci[0] <= ALPHA for r in by_stop(outcomes).values()))


def certification_record(record: dict[str, Any],
                         results: Mapping[tuple[str, str, str], list[Outcome]], *,
                         commit: str | None, date: str) -> dict[str, Any]:
    """`record` ({module: {version: {scheme: {passed, data, commit, date}}}}) with the NC
    results of each (module, scheme) in `results` replaced: data {null data: {passed, p_hat,
    ci, n_runs}} per null data it ran on, passed: calibrated on each."""
    out = json.loads(json.dumps(record))
    grouped: dict[tuple[str, str], dict[str, list[Outcome]]] = {}
    for (name, scheme, data), outcomes in results.items():
        grouped.setdefault((name, scheme), {})[data] = outcomes
    for (name, scheme), by_data in sorted(grouped.items()):
        rates = {data: false_rate(outcomes) for data, outcomes in by_data.items()}
        found = {data: {"passed": calibrated(outcomes, scheme), "p_hat": rates[data].p_hat,
                        "ci": list(rates[data].ci), "n_runs": rates[data].n_runs}
                 for data, outcomes in sorted(by_data.items())}
        version = module(name).info.version
        out.setdefault(name, {}).setdefault(version, {})[scheme] = {
            "passed": all(r["passed"] for r in found.values()), "data": found,
            "commit": commit, "date": date}
    return out


@pytest.mark.calibration
@pytest.mark.slow
def test_certification_record(null):
    """Writes certification.json from every NC result of the session (all of them if run
    alone; mCherry only where its data is present)."""
    for case in null_cases():
        name, data = case.values
        if data == "synthetic" or os.path.isdir(MCHERRY):
            null(name, "adaptive", data)
    null(ORACLE, "insample")
    null(RANDOM, "blind")
    record = certification_record(registry.certification(), null.done, commit=git_commit(),
                                  date=dt.date.today().isoformat())
    with open(registry.CERTIFICATION, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
        fh.write("\n")
    assert registry.certification() == record


# --- Power control (PC) ------------------------------------------------------------------------

def is_kmer(kmer: str) -> Callable[[Artifact], bool]:
    return lambda artifact: artifact["kind"] == "kmer_set" and list(artifact["kmers"]) == [kmer]


def power(home: str, name: str, draft: DraftOf, seeds: Sequence[int],
          planted: Callable[[Artifact], bool],
          schedule: Sequence[float] | None = None) -> tuple[float, float]:
    """(share of runs where a candidate whose artifact is `planted` is STRONG and RECOVERABLE,
    mean consumed share) of `name` with adaptive discovery."""
    found = [calibration_run(home, module(name), "adaptive", seed, draft=draft,
                             schedule=schedule) for seed in seeds]
    hits = [any(o.status[key] == "STRONG" and o.labels.get(key) == "RECOVERABLE"
                for key, artifact in o.artifacts.items() if planted(artifact)) for o in found]
    return float(np.mean(hits)), float(np.mean([o.fraction for o in found]))


@pytest.mark.calibration
@pytest.mark.slow
def test_pc01_planted_motif_is_found(tmp_path):
    share, consumed = power(str(tmp_path), ORACLE, synthetic_draft(delta=0.5),
                            range(10_000, 10_000 + R_POWER), is_kmer(MOTIF))
    print(f"PC-01 delta 0.5: power {share:.2f}, consumed fraction {consumed:.3f}")
    assert share * R_POWER >= 16


@pytest.mark.calibration
@pytest.mark.slow
def test_pc02_adaptive_against_a_fixed_split(tmp_path):
    """Reports power and consumed share of adaptive stopping and of a fixed split at the cap."""
    cap = disc.SchemeRequest(type="adaptive", seed=0).cap
    seeds = range(20_000, 20_000 + R_POWER)
    for delta in PC_DELTAS:
        draft = synthetic_draft(delta=delta)
        adaptive = power(str(tmp_path), ORACLE, draft, seeds, is_kmer(MOTIF))
        fixed = power(str(tmp_path), ORACLE, draft, seeds, is_kmer(MOTIF), schedule=[cap])
        print(f"PC-02 delta {delta}: adaptive power {adaptive[0]:.2f} consumed "
              f"{adaptive[1]:.3f}; fixed power {fixed[0]:.2f} consumed {fixed[1]:.3f}")
        assert fixed[1] == cap and adaptive[1] <= cap


@pytest.mark.calibration
@pytest.mark.slow
def test_pc04_kmer_assoc_finds_a_planted_kmer(tmp_path):
    motif = "CTGACG"
    draft = demo_draft(lambda seed: as_files(make_dataset(
        N_PATTERN_UNITS, (50, 200), "ACGT", seed=seed, plant=[Plant(motif, 0.1)],
        effects=[Effect(lambda s: motif in s, 0.5)]).data, seed))
    share, consumed = power(str(tmp_path), kmer_assoc.NAME, draft,
                            range(40_000, 40_000 + R_POWER), is_kmer(motif))
    print(f"PC-04 delta 0.5: power {share:.2f}, consumed fraction {consumed:.3f}")
    assert share * R_POWER >= 16


@pytest.mark.calibration
@pytest.mark.slow
def test_pc05_gapped_pair_finds_a_spaced_pair(tmp_path):
    draft = demo_draft(lambda seed: as_files(
        spaced_pair(N_PATTERN_UNITS, delta=0.5, seed=seed).data, seed))
    share, consumed = power(str(tmp_path), gapped_pair.NAME, draft,
                            range(50_000, 50_000 + R_POWER),
                            lambda artifact: holds_pair(artifact, "ACG", "TTA", 7))
    print(f"PC-05 delta 0.5: power {share:.2f}, consumed fraction {consumed:.3f}")
    assert share * R_POWER >= 16


# --- Cost and the whole pipeline on mCherry ----------------------------------------------------

def adaptive_request(name: str, **kw: Any) -> disc.DiscoveryRequest:
    return disc.DiscoveryRequest(module=name, params={},
                                 scheme=disc.SchemeRequest(type="adaptive", seed=0), **kw)


@needs_mcherry
@pytest.mark.calibration
@pytest.mark.slow
@pytest.mark.parametrize("name, minutes", [(kmer_assoc.NAME, 60), (gapped_pair.NAME, 120)])
def test_cost_of_an_adaptive_run_on_mcherry(tmp_path, name, minutes):
    """One adaptive run with the defaults on every mCherry leader; a call may use the whole
    time limit."""
    drafts, draft_id = mcherry_draft(permute=False, max_units=0)(str(tmp_path), 0)
    started = time.perf_counter()
    info = disc.run_discovery(drafts.path(draft_id), module(name),
                              adaptive_request(name, max_seconds_per_call=minutes * 60.0))
    seconds = time.perf_counter() - started
    print(f"cost {name}: {seconds / 60:.1f} min, stop {info.stop}, consumed fraction "
          f"{info.consumption['fraction']}")
    assert seconds < minutes * 60


@needs_mcherry
@pytest.mark.calibration
@pytest.mark.slow
def test_e2e10_kmer_assoc_on_mcherry(tmp_path):
    """mCherry as discovery data, kmer_assoc with the defaults, every STRONG candidate applied,
    validated, published; the published adapter analyses the mCherry library (the only second
    dataset at hand): its overlap with the training units is reported and every applied feature
    gets a verdict."""
    drafts, draft_id = mcherry_draft(permute=False)(str(tmp_path / "drafts"), 0)
    root = drafts.path(draft_id)
    info = disc.run_discovery(root, module(kmer_assoc.NAME), adaptive_request(kmer_assoc.NAME))
    rows = disc.run_detail(drafts, draft_id, info.run_id)["candidates"]
    names = [r["feature_name_preview"].upper() for r in rows if r["status"] == "STRONG"]
    assert names, "no STRONG candidate to apply"
    disc.apply_run(drafts, draft_id, info.run_id, disc.AllStrong())
    result = validate.validate(root)
    assert result.ok, result
    home = str(tmp_path / "store")
    publish.publish(root, home, MPRA, MPRA_VERSION)
    adapter = SpecAdapter.from_definition(read_definition(os.path.join(home, MPRA,
                                                                       MPRA_VERSION)))
    second = tmp_path / "second"
    second.mkdir()
    for rel, payload in mcherry_files(None):
        (second / rel).write_bytes(payload)
    built = build(adapter, str(second / FIXTURE_MANIFEST))
    overlap = validate.summary_of(built, adapter).discovery_overlap
    print(f"E2E-10: {len(names)} features applied from {info.run_id}; overlap {overlap}")
    assert overlap is not None and overlap["run"] == info.run_id
    labels = verdicts(adapter, built, names, {"n_perm": N_PERM, "alpha": ALPHA, "seed": 0})
    print(f"E2E-10 verdicts: {labels}")
    assert set(labels) == set(names)


# --- The harness itself ------------------------------------------------------------------------

SMOKE = {"n_perm": 9, "n_boot": 20, "n_sim": 10}


@pytest.mark.slow
@pytest.mark.parametrize("name, scheme", [(ORACLE, "adaptive"), (ORACLE, "insample"),
                                          (RANDOM, "blind")])
def test_harness_smoke(tmp_path, name, scheme):
    """The calibration path on small data: every applied candidate is judged."""
    out = calibration_run(str(tmp_path), module(name), scheme, 3,
                          draft=synthetic_draft(1500, delta=1.0), min_subsample_units=50,
                          analysis=SMOKE)
    assert len(out.status) == TOP and set(out.labels) == set(out.status) == set(out.artifacts)
    assert set(out.labels.values()) <= {"RECOVERABLE", "UNDERPOWERED",
                                        "ABSENT_AT_ADEQUATE_POWER", "NON_IDENTIFIABLE",
                                        "NOT_EVALUATED"}
    assert out.fraction == (0.5 if scheme == "adaptive" else 1.0) or out.stop == "SATURATED"


@needs_mcherry
@pytest.mark.slow
def test_mcherry_null_keeps_profile_pairs_and_moves_leaders():
    """The mCherry null relabels both replicates by one permutation of the leaders: the leaders
    and the (R1, R2) profile pairs stay the same sets, but most leaders get another profile."""
    original, permuted = dict(mcherry_files(None)), dict(mcherry_files(7))
    assert b'structure = "none"' in original[FIXTURE_MANIFEST]

    def profiles(files: Mapping[str, bytes]) -> list[dict[str, str]]:
        return [{u: rest for _, u, rest in (line.split(",", 2) for line in gzip.decompress(
            raw).decode("ascii").splitlines()[1:])}
            for path, raw in sorted(files.items()) if path.endswith(".csv.gz")]

    def pairs(found: list[dict[str, str]]) -> collections.Counter:
        return collections.Counter((found[0][u], found[1][u]) for u in found[0] if u in found[1])

    before, after = profiles(original), profiles(permuted)
    assert set(before[0]) | set(before[1]) == set(after[0]) | set(after[1])
    assert pairs(before) == pairs(after)
    shared = set(before[0]) & set(before[1]) & set(after[0]) & set(after[1])
    assert sum(before[0][u] != after[0][u] for u in shared) > 0.5 * len(shared)


def test_certification_record_merges():
    outcomes = [Outcome("CAP", 0.5, {}, {"a": "RECOVERABLE"})] + [
        Outcome("CAP", 0.5, {}, {"a": "UNDERPOWERED"})] * 9
    leaky = [Outcome("CAP", 0.5, {}, {"a": "RECOVERABLE", "b": "RECOVERABLE"})] * 5
    record = {"other": {"1.0.0": {"adaptive": {"passed": True}}},
              ORACLE: {"0.0.1": {"blind": {"passed": False}}}}
    out = certification_record(record, {(ORACLE, "insample", "synthetic"): outcomes,
                                        (RANDOM, "blind", "synthetic"): outcomes,
                                        (RANDOM, "blind", "mcherry"): leaky},
                               commit="c", date="2026-01-01")
    entry = out[ORACLE][module(ORACLE).info.version]["insample"]
    assert (entry["passed"], entry["commit"], list(entry["data"])) == (True, "c", ["synthetic"])
    found = entry["data"]["synthetic"]
    assert (found["n_runs"], found["p_hat"], found["passed"]) == (10, 1 / 100, True)
    assert 0.0 < found["ci"][0] <= ALPHA
    blind = out[RANDOM][module(RANDOM).info.version]["blind"]
    assert blind["passed"] is False
    assert {d: r["passed"] for d, r in blind["data"].items()} == {"mcherry": False,
                                                                  "synthetic": True}
    assert out["other"] == record["other"] and out[ORACLE]["0.0.1"] == record[ORACLE]["0.0.1"]
    rate = false_rate(leaky)
    assert (rate.false, rate.p_hat, rate.fwer) == (10, 0.2, 1.0)
    assert rate.ci[0] == pytest.approx(stats.beta.ppf(0.025, 10, 41))
