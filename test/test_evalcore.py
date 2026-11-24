"""The evaluation core (src/evalcore, docs/EVAL_CORE.md): inputs, kernels, verdicts on planted
effects, determinism. Small data and few permutations, so the suite stays fast."""
from __future__ import annotations

import numpy as np
import pytest

from evalcore import stats
from evalcore.run import analyse
from evalcore.types import OVERALL, EvalData, EvalSpec, InvalidEvalData, InvalidEvalSpec

FAST = {"n_perm": 200, "n_boot": 100, "n_sim": 60, "seed": 3}


def synthetic(n: int = 400, runs: int = 3, seed: int = 0, slice_drop: float = 0.0,
              version_drop: float = 0.0) -> EvalData:
    """v1 and v2 over n cases, `runs` runs each. Case difficulty is shared by both versions.
    Slice "bad" (a third of the cases) loses slice_drop in both versions; slice "de" loses
    version_drop in v2 only; "noise" does nothing."""
    g = np.random.default_rng(seed)
    bad = np.arange(n) % 3 == 0
    de = g.random(n) < 0.4
    noise = g.random(n) < 0.3
    base = g.beta(9, 1.0, n)
    case, version, run, success = [], [], [], []
    for v in ("v1", "v2"):
        for r in range(runs):
            p = base - slice_drop * bad - (version_drop * de if v == "v2" else 0.0)
            y = g.random(n) < np.clip(p, 0, 1)
            case += list(range(n))
            version += [v] * n
            run += [f"{v}-{r}"] * n
            success += y.tolist()
    return EvalData(cases=[f"c{i:04d}" for i in range(n)],
                    slices={"bad": bad, "de": de, "noise": noise},
                    case=case, version=version, run=run, success=success,
                    stage=["" if s else "x" for s in success], versions=("v1", "v2"))


def finding(report, version, name):
    (f,) = [f for f in report.findings if f.version == version and f.slice == name]
    return f.verdict


def comparison(report, scope):
    (c,) = [c for c in report.comparisons if c.scope == scope]
    return c.verdict


# --- inputs ------------------------------------------------------------------------------------

def test_data_validation_lists_every_problem():
    with pytest.raises(InvalidEvalData) as err:
        EvalData(cases=["b", "a"], slices={"s": [True]}, case=[0, 5], version=["v1", "v9"],
                 run=["r"], success=[True, False], stage=["", "x"], versions=("v1",))
    text = str(err.value)
    for part in ("not sorted", "run has 1", "outside cases", "slice 's'", "'v9'"):
        assert part in text


def test_spec_validation():
    with pytest.raises(InvalidEvalSpec) as err:
        EvalSpec(alpha=0, delta_star=1.5, n_folds=1, multiplicity="BONF",
                 comparisons=(("a", "a"),))
    assert len(err.value.problems) == 5


def test_spec_must_match_data():
    data = synthetic(n=60, runs=1)
    with pytest.raises(InvalidEvalSpec, match="no slice or run feature 'x'.*no version 'v3'"):
        analyse(data, EvalSpec(hypotheses=("x",), comparisons=(("v1", "v3"),)))


# --- kernels -----------------------------------------------------------------------------------

def test_fit_recovers_cell_log_odds():
    _, design = stats.cells([np.array([0, 1])], 2)
    k = np.array([[800.0, 200.0]])
    n = np.array([[1000.0, 1000.0]])
    b = stats.fit(design, k, n, prior_sd=10.0)
    assert b[0, 0] == pytest.approx(np.log(4), abs=1e-3)
    assert b[0, 0] + b[0, 1] == pytest.approx(np.log(0.25), abs=1e-3)


def test_fit_stays_finite_under_separation_and_empty_cells():
    _, design = stats.cells([np.array([0, 1]), np.array([0, 1])], 2)
    k = np.array([[10.0, 0.0, 0.0, 0.0]])
    n = np.array([[10.0, 10.0, 0.0, 0.0]])
    assert np.isfinite(stats.fit(design, k, n, prior_sd=2.5)).all()


def test_holm_and_perm_p():
    assert stats.holm([0.01, 0.04, float("nan"), 0.03]) == pytest.approx(
        [0.03, 0.06, float("nan"), 0.06], nan_ok=True)
    assert stats.perm_p(np.array([0.0, 1.0, 2.0]), np.array([1.5, -1.0])).tolist() == \
        [0.5, 1.0]


def test_icc_extremes():
    n = np.full(50, 4.0)
    assert stats.icc(np.where(np.arange(50) % 2 == 0, 4.0, 0.0), n) == pytest.approx(1.0)
    g = np.random.default_rng(1)
    noise = g.binomial(4, 0.5, size=5000).astype(float)
    assert stats.icc(noise, np.full(5000, 4.0)) < 0.03
    assert stats.icc(np.array([1.0, 0.0]), np.array([1.0, 1.0])) is None


# --- verdicts ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def planted():
    data = synthetic(slice_drop=0.3, version_drop=0.25)
    return analyse(data, EvalSpec(**FAST))


def test_planted_slice_is_recoverable(planted):
    v = finding(planted, "v1", "bad")
    assert v.label == "RECOVERABLE"
    assert "FAILS_MORE" in v.modifiers
    assert v.evidence["rate_in"] < v.evidence["rate_out"]
    assert v.evidence["ci"][0] > 0


def test_null_slice_is_not_recoverable(planted):
    assert finding(planted, "v1", "noise").label != "RECOVERABLE"
    assert finding(planted, "v1", "de").label != "RECOVERABLE"


def test_version_regression_is_found_and_located(planted):
    overall = comparison(planted, OVERALL)
    assert overall.label == "RECOVERABLE"
    assert "REGRESSION" in overall.modifiers
    de = comparison(planted, "de")
    assert de.label == "RECOVERABLE"
    assert "SLICE_SPECIFIC" in de.modifiers
    assert de.evidence["excess"] < 0
    assert "SLICE_SPECIFIC" not in comparison(planted, "noise").modifiers


def test_no_change_is_ruled_out_with_enough_cases():
    report = analyse(synthetic(n=600, seed=4), EvalSpec(hypotheses=("noise",), **FAST))
    v = comparison(report, OVERALL)
    assert v.label == "ABSENT_AT_ADEQUATE_POWER"
    assert v.evidence["power"] >= 0.8
    assert v.evidence["mde"] < 0.10


def test_slice_equal_to_baseline_is_non_identifiable():
    data = synthetic(n=120, runs=1)
    data = EvalData(cases=data.cases, slices={**data.slices, "copy": data.slices["bad"]},
                    case=data.case, version=data.version, run=data.run, success=data.success,
                    stage=data.stage, versions=data.versions)
    report = analyse(data, EvalSpec(hypotheses=("copy",), baseline=("bad",), comparisons=(),
                                    **FAST))
    assert finding(report, "v1", "copy").label == "NON_IDENTIFIABLE"


def test_too_few_cases_and_single_run():
    data = synthetic(n=40, runs=1)          # bad: 14 cases, noise: 12
    report = analyse(data, EvalSpec(min_cases=13, **FAST))
    v = finding(report, "v1", "noise")
    assert (v.label, v.reason) == ("NOT_EVALUATED", "TOO_FEW_CASES")
    v = finding(report, "v1", "bad")
    assert "SINGLE_RUN" in v.modifiers


def test_summary_and_rates():
    data = synthetic(n=90, runs=2)
    report = analyse(data, EvalSpec(hypotheses=("bad",), **FAST))
    s = report.summaries[0]
    assert (s.version, s.n_cases, s.n_records, s.n_runs) == ("v1", 90, 180, 2)
    assert s.ci[0] <= s.success_rate <= s.ci[1]
    assert sum(s.stages.values()) == int((~data.success[data.version == "v1"]).sum())
    r = report.rates[0]
    assert r.n_in + r.n_out == 90


def test_report_is_deterministic():
    data = synthetic(n=90, runs=2, slice_drop=0.2)
    spec = EvalSpec(hypotheses=("bad",), **FAST)
    assert analyse(data, spec) == analyse(data, spec)


# --- run features (one value per case run) -----------------------------------------------------

def run_features(n: int = 300, runs: int = 3, seed: int = 0, effect: float = 0.4) -> EvalData:
    """One version, n cases, `runs` runs each, hard cases (a third) succeed far less often.
    - "causal": occurs in 30 % of runs at random; a run with it loses `effect`.
    - "marker": occurs in 70 % of the runs of hard cases and 10 % of the others, with no
      effect of its own (an agent that calls a tool on difficult documents).
    - "constant": occurs in every run of a random half of the cases (never varies within a
      case), no effect."""
    g = np.random.default_rng(seed)
    hard = np.arange(n) % 3 == 0
    base = np.where(hard, 0.35, 0.9)
    half = g.random(n) < 0.5
    case, run, success, causal, marker, constant = [], [], [], [], [], []
    for r in range(runs):
        c = g.random(n) < 0.3
        m = g.random(n) < np.where(hard, 0.7, 0.1)
        y = g.random(n) < np.clip(base - effect * c, 0, 1)
        case += list(range(n))
        run += [f"v1-{r}"] * n
        success += y.tolist()
        causal += c.tolist()
        marker += m.tolist()
        constant += half.tolist()
    return EvalData(cases=[f"c{i:04d}" for i in range(n)], slices={}, case=case,
                    version=["v1"] * len(case), run=run, success=success,
                    stage=["" if s else "x" for s in success], versions=("v1",),
                    features={"causal": causal, "marker": marker, "constant": constant})


def test_run_feature_with_a_within_case_effect_is_confirmed():
    report = analyse(run_features(), EvalSpec(hypotheses=("causal",), **FAST))
    v = finding(report, "v1", "causal")
    assert v.label == "RECOVERABLE"
    assert v.evidence["null"] == "WITHIN_CASE"
    assert "FAILS_MORE" in v.modifiers


def test_run_feature_that_only_marks_hard_cases_is_not_confirmed():
    """The control: 'marker' fails far more often than the other runs (it sits on hard cases),
    but within a case its runs do no worse, so the within-case null keeps it."""
    data = run_features(effect=0.0)
    v = finding(analyse(data, EvalSpec(hypotheses=("marker",), **FAST)), "v1", "marker")
    assert v.evidence["rate_in"] < v.evidence["rate_out"] - 0.25     # confounded on its face
    assert v.label != "RECOVERABLE"
    assert v.evidence["null"] == "WITHIN_CASE"


def test_run_feature_constant_within_cases_falls_back_to_the_between_case_null():
    data = run_features(effect=0.0)
    v = finding(analyse(data, EvalSpec(hypotheses=("constant",), **FAST)), "v1", "constant")
    assert v.evidence["null"] == "BETWEEN_CASES"
    assert "BETWEEN_CASES_ONLY" in v.modifiers


def test_run_features_are_validated_and_hashed():
    data = run_features(n=30, runs=1)
    with pytest.raises(InvalidEvalData, match="feature 'f' has 2 values"):
        EvalData(cases=data.cases, slices={}, case=data.case, version=data.version,
                 run=data.run, success=data.success, stage=data.stage, versions=data.versions,
                 features={"f": [True, False]})
    plain = EvalData(cases=data.cases, slices={}, case=data.case, version=data.version,
                     run=data.run, success=data.success, stage=data.stage,
                     versions=data.versions)
    assert plain.content_hash != data.content_hash


def test_permute_in_groups_keeps_each_groups_values():
    from evalcore.runfeatures import permute_in_groups
    x = np.array([1, 0, 0, 1, 1, 0, 0], dtype=bool)
    group = np.array([2, 0, 2, 1, 0, 2, 1])
    out = permute_in_groups(x, group, 50, np.random.default_rng(1))
    for g in np.unique(group):
        assert (out[:, group == g].sum(axis=1) == x[group == g].sum()).all()
    assert len({tuple(r) for r in out.tolist()}) > 1
